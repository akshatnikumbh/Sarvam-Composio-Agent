"""Run a drafted tool against the real API, with the traps handled."""
import base64
import json
import mimetypes
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

BASE = "https://api.sarvam.ai"
MAYURA = {"bn-IN", "en-IN", "gu-IN", "hi-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN"}

# What the code does so the agent does not have to.
HELPERS = {
    "POST /translate": {"handled": {"model": "Picked from the languages, tone and length."},
                        "defaults": {"source_language_code": "auto", "target_language_code": "en-IN"}},
    "POST /speech-to-text": {"handled": {"file": "Uploaded from file_path."}, "maps_to": {"file_path": "file"},
                             "required": ["file_path"], "docs": {"file_path": "Path to an audio file of up to 30 seconds."}},
    "POST /text-to-speech": {"output": "file"},
    "POST /v2/chat/completions": {"handled": {"messages": "Built from system and prompt."},
                                  "maps_to": {"prompt": "messages", "system": "messages"}, "required": ["prompt"],
                                  "docs": {"prompt": "The question or instruction.", "system": "Optional role or rules for the model."}},
    "POST /doc-ai/v1/job/parse": {"handled": {"file": "Uploaded from file_path."}, "maps_to": {"file_path": "file"},
                                  "required": [], "docs": {"file_path": "Path to a document. Use this or source_url, not both."}},
}

ERRORS = {
    400: ("One of the inputs is not allowed. Read the message, fix that input and try again.", False),
    401: ("The Sarvam API key is missing or wrong. Ask the user to reconnect.", False),
    402: ("The Sarvam account is out of credits. Ask the user to top up. Retrying will not help.", False),
    403: ("The Sarvam API key is missing or wrong, or the account lacks access. Ask the user to reconnect.", False),
    404: ("Nothing was found with that ID.", False),
    409: ("The job is still running, or this result is not available yet. Check its status first.", True),
    413: ("The file is too large.", False),
    422: ("The API could not process these inputs. Read the message and fix them.", False),
    429: ("Too many requests. Wait a few seconds and try again.", True),
}


class ToolError(Exception):
    def __init__(self, message, fix="", retry=False, status=None):
        super().__init__(message)
        self.info = {"ok": False, "status": status, "error": message, "what_to_do": fix, "retry": retry}


def pick_translate_model(a):
    """mayura has tones and auto-detect. sarvam-translate has 11 more languages and longer text."""
    langs = {a["source_language_code"], a["target_language_code"]} - {"auto"}
    needs_wide = []
    if langs - MAYURA:
        needs_wide.append("language " + ", ".join(sorted(langs - MAYURA)))
    if len(a["input"]) > 1000:
        needs_wide.append("text over 1,000 characters")
    needs_mayura = []
    if a["source_language_code"] == "auto":
        needs_mayura.append("automatic language detection")
    if a.get("mode", "formal") != "formal":
        needs_mayura.append(f"{a['mode']} tone")
    if a.get("output_script"):
        needs_mayura.append("output_script")
    if needs_wide and needs_mayura:
        raise ToolError(f"Sarvam cannot combine {' and '.join(needs_wide)} with {' and '.join(needs_mayura)}.",
                        "Set source_language_code, use formal tone and leave out output_script, or split the text into parts of up to 1,000 characters.")
    return "sarvam-translate:v1" if needs_wide else "mayura:v1"


def prepare(tool, args, endpoint):
    """Check inputs and turn them into the request the API expects. Makes no network call."""
    args = {k: v for k, v in args.items() if v is not None}
    args = {**HELPERS.get(endpoint["id"], {}).get("defaults", {}), **args}
    unknown = set(args) - set(tool["params"])
    if unknown:
        raise ToolError(f"Unknown input: {', '.join(sorted(unknown))}.", f"Allowed inputs: {', '.join(tool['params'])}.")
    for name, p in tool["params"].items():
        if p.get("required") and args.get(name) in (None, ""):
            raise ToolError(f"'{name}' is required.", p["description"])
        if name not in args:
            continue
        v = args[name]
        if p.get("enum") and str(v) not in map(str, p["enum"]):
            raise ToolError(f"'{v}' is not allowed for {name}.", "Allowed: " + ", ".join(map(str, p["enum"])) + ".")
        if p.get("maxLength") and len(str(v)) > p["maxLength"]:
            raise ToolError(f"{name} is {len(str(v))} characters. The limit is {p['maxLength']}.", "Split the text and call the tool once per part.")
        for key, bad in (("minimum", lambda x, y: x < y), ("maximum", lambda x, y: x > y)):
            if key in p and isinstance(v, (int, float)) and bad(v, p[key]):
                raise ToolError(f"{name} must be between {p.get('minimum', 'any')} and {p.get('maximum', 'any')}.")
    out = {**args, **tool.get("fixed", {})}
    path = endpoint["path"]
    if path == "/translate":
        # With 'auto' into English, the language is detected first, so the model is picked in check_already_done.
        if (out["source_language_code"], out["target_language_code"]) != ("auto", "en-IN"):
            out["model"] = pick_translate_model(out)
    if path == "/text-to-speech":
        if len(out["text"]) > 2500:
            raise ToolError(f"text is {len(out['text'])} characters. The limit is 2,500.", "Split the text and call the tool once per part.")
        voices = [v for v in endpoint["params"]["speaker"]["enum"] if "_" in v]
        if out.get("speaker") and out["speaker"] not in voices:
            lang = out["language_code"][:2]
            code = f"_{'or' if lang == 'od' else lang}_"  # Odia is od-IN as a language but "or" in voice names.
            raise ToolError(f"No voice called '{out['speaker']}' in {out['model']}.", "Try: " + ", ".join([v for v in voices if code in v][:8]) + ".")
    if path == "/v2/chat/completions":
        out["messages"] = ([{"role": "system", "content": out.pop("system")}] if out.get("system") else []) + [{"role": "user", "content": out.pop("prompt")}]
    if path == "/doc-ai/v1/job/parse" and bool(out.get("file_path")) == bool(out.get("source_url")):
        raise ToolError("Send exactly one of file_path and source_url.")
    if out.get("file_path"):
        # An agent must not be able to upload any file it likes, such as saved passwords.
        allowed = Path(os.environ.get("SARVAM_FILES_DIR") or ".").resolve()
        f = (allowed / out["file_path"]).resolve()
        if not f.is_relative_to(allowed):
            raise ToolError("That file is outside the allowed folder.", f"Move it into {allowed}.")
        if not f.is_file():
            raise ToolError(f"No file at {out['file_path']}.", "Check the path.")
        out["file_path"] = str(f)
    return out


def check_already_done(ready, api_key, base):
    """Translation only: never charge someone for text that is already in the target language."""
    source, target = ready["source_language_code"], ready["target_language_code"]
    if source == "auto" and target == "en-IN":
        found = _send("POST", base + "/text-lid", json.dumps({"input": ready["input"][:1000]}).encode(), "application/json", api_key)
        source = found.get("language_code") or "auto"
        if source in MAYURA:
            ready["source_language_code"] = source
        ready["model"] = pick_translate_model(ready)
    if source == target:
        name = "English" if target == "en-IN" else target
        raise ToolError(f"This text is already in {name}. Nothing was translated.",
                        "Ask the user whether they want it in another language, and which one.")


def approval_question(tool, ready):
    """One plain question that shows what would be sent and what it costs."""
    lines = [f"Allow '{tool['name']}' to run?", f"Cost: {tool['cost']}."]
    for key, label in (("input", "Text"), ("text", "Text"), ("file_path", "File"), ("source_url", "Link")):
        if ready.get(key):
            value = str(ready[key])
            size = f" ({len(value):,} characters)" if label == "Text" else ""
            lines.append(f"{label}{size}: {value[:200]}{'...' if len(value) > 200 else ''}")
    if ready.get("messages"):
        lines.append(f"Question: {ready['messages'][-1]['content'][:200]}")
    if ready.get("target_language_code"):
        lines.append(f"Into: {ready['target_language_code']}")
    return "\n".join(lines)


def _multipart(fields):
    edge, parts = uuid.uuid4().hex, []
    for name, v in fields.items():
        head = f'--{edge}\r\nContent-Disposition: form-data; name="{name}"'
        if name == "file_path":
            f = Path(v)
            safe = f.name.replace('"', "").replace("\r", "").replace("\n", "")
            kind = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            parts.append(f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="{safe}"\r\nContent-Type: {kind}\r\n\r\n'.encode() + f.read_bytes() + b"\r\n")
            continue
        for item in v if isinstance(v, list) else [v]:
            item = str(item).lower() if isinstance(item, bool) else str(item)
            parts.append(f"{head}\r\n\r\n{item}\r\n".encode())
    return b"".join(parts) + f"--{edge}--\r\n".encode(), f"multipart/form-data; boundary={edge}"


def _send(method, url, body, content_type, key):
    headers = {"Accept": "application/json"}
    if key:
        headers["api-subscription-key"] = key
    if content_type:
        headers["Content-Type"] = content_type
    with urllib.request.urlopen(urllib.request.Request(url, body, headers, method=method), timeout=120) as r:
        return json.loads(r.read())


def call(tool, args, endpoint, api_key=None, base=BASE, out_dir="results", approve=None):
    """Returns {"ok": True, "data": ...} or a plain explanation of what went wrong.

    Tools marked "ask" only run if approve(question) returns True. With no way to ask, they do not run.
    """
    try:
        ready = prepare(tool, args, endpoint)
        key = api_key if api_key is not None else os.environ.get("SARVAM_API_KEY", "")
        if endpoint["path"] == "/translate":
            check_already_done(ready, key, base)
        if tool.get("approval") == "ask":
            question = approval_question(tool, ready)
            if approve is None:
                return {**ToolError("This needs the user's approval, so it did not run.", "Ask the user first.", False, "approval_needed").info, "question": question}
            if approve(question) is not True:
                return ToolError("The user said no, so it did not run.", "Do not try again unless the user asks.", False, "declined").info
        path, query = endpoint["path"], {}
        for name, spec in endpoint["params"].items():
            if spec["in"] == "path":
                path = path.replace("{" + name + "}", urllib.parse.quote(str(ready.pop(name)), safe=""))
            elif spec["in"] == "query" and name in ready:
                query[name] = ready.pop(name)
        url = base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        body, content_type = None, None
        if endpoint["method"] != "GET":
            if endpoint["content_type"] == "multipart/form-data":
                body, content_type = _multipart(ready)
            else:
                body, content_type = json.dumps(ready).encode(), "application/json"
        data = _send(endpoint["method"], url, body, content_type, key)
        return {"ok": True, "data": _tidy(tool, ready, data, out_dir)}
    except ToolError as e:
        return e.info
    except urllib.error.HTTPError as e:
        fix, retry = ERRORS.get(e.code, ("Sarvam had a problem. Wait and try again.", True))
        return ToolError(_message(e.read()), fix, retry, e.code).info
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return ToolError(f"Could not reach Sarvam: {e}", "Check the internet connection and try again.", True).info


def _message(raw):
    """Sarvam's services use three different error shapes."""
    try:
        d = json.loads(raw)
    except ValueError:
        return raw.decode(errors="replace")[:300] or "No details given."
    if not isinstance(d, dict):
        return str(d)[:300]
    err = d.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or err.get("code"))
    return str(d.get("detail") or d.get("message") or err or d.get("title") or d)[:300]


def _tidy(tool, sent, data, out_dir):
    if isinstance(data, dict):
        data.pop("$schema", None)  # A link for developers, no use to an agent.
    if tool.get("output") == "file":
        folder = Path(out_dir)
        folder.mkdir(parents=True, exist_ok=True)
        ext = {"linear16": "pcm", "mulaw": "ulaw"}.get(sent.get("output_audio_codec"), sent.get("output_audio_codec") or "wav")
        files = []
        for audio in data.get("audios", []):
            f = folder / f"speech_{int(time.time())}_{uuid.uuid4().hex[:6]}.{ext}"
            f.write_bytes(base64.b64decode(audio))
            files.append(str(f))
        return {"files": files, "request_id": data.get("request_id")}
    if "messages" in sent and data.get("choices"):
        c = data["choices"][0]
        text = c["message"].get("content")
        if not text and c.get("finish_reason") == "length":
            raise ToolError("The model used all its tokens thinking and gave no answer.", "Raise max_tokens and try again.", True)
        return {"answer": text, "finish_reason": c.get("finish_reason"), "usage": data.get("usage")}
    if data.get("type") == "digitise":  # Keep the words, drop the pixel positions.
        docs = [{"filename": d.get("filename"), "language": d.get("language"), "warnings": d.get("warnings"), "pages": [
            {"page": p.get("page_num"), "text": "\n".join(b.get("text") or "" for b in sorted(p.get("blocks") or [], key=lambda b: b.get("reading_order") or 0))}
            for p in d.get("pages") or []]} for d in data.get("documents") or []]
        return {"status": data.get("status"), "documents": docs}
    if tool["endpoint"] == "POST /translate":
        return {**data, "model_used": sent["model"]}
    return data
