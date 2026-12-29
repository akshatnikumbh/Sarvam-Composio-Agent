import base64
import copy
import io
import json
import threading
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agent import checks, draft, triage
from agent.runtime import ToolError, pick_translate_model, prepare
from agent.runtime import call as strict_call
from agent.spec import Spec

SPEC = Spec()
ENDS = SPEC.by_id()
KIT = draft.build(spec=SPEC)
T = {t["slug"]: t for t in KIT["tools"]}



def call(*args, approve=lambda question: True, **kw):
    """Most tests are not about approval, so say yes by default."""
    return strict_call(*args, approve=approve, **kw)


def end(slug):
    return ENDS[T[slug]["endpoint"]]


def wav():
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(b"\0\0" * 800)
    return b.getvalue()


@pytest.fixture
def api():
    seen, reply = [], {}

    class H(BaseHTTPRequestHandler):
        def go(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append({"method": self.command, "path": self.path, "headers": dict(self.headers), "body": body})
            status, data = reply.get(self.path.split("?")[0], (200, {}))
            out = json.dumps(data).encode()
            self.send_response(status), self.send_header("Content-Length", str(len(out))), self.end_headers(), self.wfile.write(out)
        do_GET = do_POST = go

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}", seen, reply
    s.shutdown()


def test_every_endpoint_gets_a_decision():
    rows = triage.triage(SPEC.endpoints())
    assert len(rows) == len(ENDS) == 62
    assert {r["id"] for r in rows if r["decision"] == "build"} == {t["endpoint"] for t in KIT["tools"]} == triage.FIRST_RELEASE
    assert all(r["reason"] for r in rows)


def test_shipped_toolkit_is_clean():
    assert checks.totals(checks.check_toolkit(KIT, SPEC)) == {"block": 0, "warn": 0, "clean_tools": 10, "tools": 10}


@pytest.mark.parametrize("slug,change,rule", [
    ("SARVAM_TRANSLATE_TEXT", lambda t: t["params"].update(tone={"description": "x"}), "invented-input"),
    ("SARVAM_TRANSLATE_TEXT", lambda t: t["params"]["target_language_code"]["enum"].append("fr-FR"), "invented-value"),
    ("SARVAM_TRANSLATE_TEXT", lambda t: t["params"].pop("input"), "missing-input"),
    ("SARVAM_TRANSLATE_TEXT", lambda t: t["handled"].clear(), "model-conflict"),
    ("SARVAM_TRANSLATE_TEXT", lambda t: t["params"]["input"].pop("maxLength"), "hidden-limit"),
    ("SARVAM_TRANSCRIBE_AUDIO", lambda t: t["fixed"].clear(), "model-not-set"),
    ("SARVAM_TRANSCRIBE_AUDIO", lambda t: t["params"].update(with_timestamps={"description": "x"}), "old-input"),
    ("SARVAM_TRANSCRIBE_AUDIO", lambda t: t["fixed"].update(model="saarika:v1"), "invented-value"),
    ("SARVAM_GENERATE_SPEECH", lambda t: t.pop("output"), "huge-output"),
    ("SARVAM_START_DOCUMENT_READ", lambda t: t.pop("next"), "dead-end"),
    ("SARVAM_START_DOCUMENT_READ", lambda t: t["tags"].update(read_only=True), "wrong-safety-tag"),
    ("SARVAM_LIST_MODELS", lambda t: t.pop("tags"), "no-safety-tags"),
    ("SARVAM_DETECT_LANGUAGE", lambda t: t.update(fixed={"model": "sarvam-1"}), "invented-setting"),
    ("SARVAM_GENERATE_SPEECH", lambda t: t["params"].update(model={"description": "x"}), "setting-twice"),
    ("SARVAM_TRANSLATE_TEXT", lambda t: t.update(fixed={"model": "mayura:v1"}), "setting-twice"),
    ("SARVAM_GENERATE_SPEECH", lambda t: t.update(next="SARVAM_GET_DOCUMENT_TEXT"), "wrong-next"),
    ("SARVAM_GENERATE_SPEECH", lambda t: t.update(approval="auto"), "approval-rule"),
    ("SARVAM_ASK_MODEL", lambda t: t["params"].update({f"x{i}": {"description": "x"} for i in range(9)}), "too-many-inputs"),
])
def test_checks_catch_planted_mistakes(slug, change, rule):
    t = copy.deepcopy(T[slug])
    change(t)
    assert rule in [x["rule"] for x in checks.check_tool(t, end(slug), set(T))]


def test_translate_picks_the_right_model():
    base = {"input": "hi", "source_language_code": "en-IN", "target_language_code": "hi-IN"}
    assert pick_translate_model(base) == "mayura:v1"
    assert pick_translate_model({**base, "target_language_code": "as-IN"}) == "sarvam-translate:v1"
    assert pick_translate_model({**base, "input": "x" * 1001}) == "sarvam-translate:v1"
    for clash in ({"source_language_code": "auto"}, {"mode": "code-mixed"}, {"output_script": "roman"}):
        assert pick_translate_model({**base, **clash}) == "mayura:v1"
        with pytest.raises(ToolError, match="cannot combine"):
            pick_translate_model({**base, "target_language_code": "ur-IN", **clash})


def test_bad_inputs_never_reach_the_api(api, tmp_path, monkeypatch):
    base, seen, _ = api
    monkeypatch.setenv("SARVAM_FILES_DIR", str(tmp_path))
    bad = [("SARVAM_TRANSLATE_TEXT", {}), ("SARVAM_TRANSLITERATE_TEXT", {"input": "x" * 1001, "source_language_code": "hi-IN", "target_language_code": "en-IN"}),
           ("SARVAM_GENERATE_SPEECH", {"text": "x", "language_code": "hi-IN", "pace": 9}), ("SARVAM_GENERATE_SPEECH", {"text": "x" * 2501, "language_code": "hi-IN"}),
           ("SARVAM_TRANSCRIBE_AUDIO", {"file_path": "/etc/passwd"}), ("SARVAM_TRANSCRIBE_AUDIO", {"file_path": "../secret"}),
           ("SARVAM_START_DOCUMENT_READ", {"language": "en-IN"}), ("SARVAM_LIST_MODELS", {"x": 1})]
    for slug, args in bad:
        r = call(T[slug], args, end(slug), "k", base)
        assert not r["ok"] and r["error"], slug
    assert seen == []


def test_wrong_odia_voice_suggests_odia_voices():
    with pytest.raises(ToolError) as e:
        prepare(T["SARVAM_GENERATE_SPEECH"], {"text": "x", "language_code": "od-IN", "speaker": "shubh"}, end("SARVAM_GENERATE_SPEECH"))
    assert "_or_" in e.value.info["what_to_do"]


def test_speech_is_saved_then_transcribed(api, tmp_path, monkeypatch):
    base, seen, reply = api
    monkeypatch.setenv("SARVAM_FILES_DIR", str(tmp_path))
    reply["/text-to-speech"] = (200, {"audios": [base64.b64encode(wav()).decode()]})
    reply["/speech-to-text"] = (200, {"transcript": "ok"})
    r = call(T["SARVAM_GENERATE_SPEECH"], {"text": "नमस्ते", "language_code": "hi-IN"}, end("SARVAM_GENERATE_SPEECH"), "k", base, tmp_path)
    assert json.loads(seen[0]["body"])["model"] == "bulbul:v4-flash"
    r = call(T["SARVAM_TRANSCRIBE_AUDIO"], {"file_path": r["data"]["files"][0]}, end("SARVAM_TRANSCRIBE_AUDIO"), "k", base)
    assert r["data"]["transcript"] == "ok"
    assert b"saaras:v4" in seen[1]["body"] and wav() in seen[1]["body"] and b'name="file"' in seen[1]["body"]


def test_job_id_cannot_change_the_url(api):
    base, seen, _ = api
    call(T["SARVAM_CHECK_DOCUMENT_JOB"], {"job_id": "../../voices/x?y"}, end("SARVAM_CHECK_DOCUMENT_JOB"), "k", base)
    assert seen[0]["path"] == "/doc-ai/v1/job/..%2F..%2Fvoices%2Fx%3Fy/status"


@pytest.mark.parametrize("status,body,word,retry", [
    (403, {"error": {"code": "invalid_api_key_error", "message": "bad key"}}, "reconnect", False),
    (401, {"detail": "Invalid API key"}, "reconnect", False),
    (402, {"error": {"message": "no credits"}}, "top up", False),
    (429, {"title": "Too many"}, "Wait", True), (503, {}, "Wait", True),
])
def test_errors_say_what_to_do(api, status, body, word, retry):
    base, _, reply = api
    reply["/text-lid"] = (status, body)
    r = call(T["SARVAM_DETECT_LANGUAGE"], {"input": "x"}, end("SARVAM_DETECT_LANGUAGE"), "secret-key", base)
    assert (r["ok"], r["status"], r["retry"]) == (False, status, retry) and word in r["what_to_do"]
    assert "secret-key" not in json.dumps(r)


def test_empty_answer_is_explained(api):
    base, _, reply = api
    reply["/v2/chat/completions"] = (200, {"choices": [{"message": {"content": None}, "finish_reason": "length"}]})
    r = call(T["SARVAM_ASK_MODEL"], {"prompt": "x"}, end("SARVAM_ASK_MODEL"), "k", base)
    assert not r["ok"] and "max_tokens" in r["what_to_do"]


def test_document_text_drops_positions(api):
    base, _, reply = api
    reply["/doc-ai/v1/job/j/results"] = (200, {"type": "digitise", "status": "completed", "documents": [{"filename": "a.pdf", "pages": [
        {"page_num": 1, "blocks": [{"text": "second", "reading_order": 2, "bbox_norm": [0]}, {"text": "first", "reading_order": 1}]}]}]})
    r = call(T["SARVAM_GET_DOCUMENT_TEXT"], {"job_id": "j"}, end("SARVAM_GET_DOCUMENT_TEXT"), "k", base)
    assert r["data"]["documents"][0]["pages"] == [{"page": 1, "text": "first\nsecond"}] and "bbox" not in json.dumps(r)


def test_agent_fixes_its_own_mistakes():
    words = {t["slug"]: t for t in json.loads(draft.WORDS.read_text(encoding="utf-8"))["tools"]}
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        slug = prompt.split("keep exactly ")[1].split(")")[0]
        w = copy.deepcopy(words[slug])
        if slug == "SARVAM_TRANSCRIBE_AUDIO" and "FAILED" not in prompt:
            w["fixed"] = {}
            w["params"]["with_timestamps"] = "x"
        return w

    kit = draft.run_agent(ask, SPEC, log=lambda *_: None)
    assert kit["rounds"]["SARVAM_TRANSCRIBE_AUDIO"] == [["old-input", "model-not-set"], []]
    assert "Model is left" in [p for p in prompts if "FAILED" in p][0]
    assert checks.totals(checks.check_toolkit(kit, SPEC))["block"] == 0


def test_agent_survives_a_bad_reply():
    kit = draft.run_agent(lambda p: {}["x"], SPEC, log=lambda *_: None)
    assert kit["tools"] == [] and all(len(r) == 3 for r in kit["rounds"].values())


def test_live_test_runner(api, tmp_path, monkeypatch):
    from agent import live_test
    base, seen, reply = api
    monkeypatch.setenv("SARVAM_FILES_DIR", str(tmp_path))
    monkeypatch.setattr(live_test, "ROOT", tmp_path)
    reply["/text-to-speech"] = (200, {"audios": [base64.b64encode(wav()).decode()]})
    r = live_test.run("my-private-key", base, out_dir=tmp_path, log=lambda *_: None)
    assert r["total"] == 14 and "my-private-key" not in (tmp_path / "results" / "live.json").read_text(encoding="utf-8")


def test_composio_accepts_the_toolkit(api):
    composio = pytest.importorskip("composio")
    from agent.composio_toolkit import make_toolkit
    base, seen, reply = api
    reply["/text-lid"] = (200, {"language_code": "hi-IN"})
    kit = make_toolkit(composio.Composio(api_key="test"), "k", base=base)
    assert len(kit.tools) == 10
    tool = next(t for t in kit.tools if t.slug == "DETECT_LANGUAGE")
    assert tool.execute(tool.input_params(input="नमस्ते"), None)["data"]["language_code"] == "hi-IN"


def test_mcp_app_can_list_and_call(api):
    pytest.importorskip("mcp")
    import asyncio
    from mcp import Client
    from agent.serve_mcp import make_server
    base, seen, reply = api
    reply["/text-lid"] = (200, {"language_code": "hi-IN"})

    async def go():
        async with Client(make_server("k", base)) as c:
            tools = (await c.list_tools()).tools
            good = await c.call_tool("SARVAM_DETECT_LANGUAGE", {"input": "नमस्ते"})
            bad = await c.call_tool("SARVAM_TRANSLATE_TEXT", {"input": "x", "source_language_code": "auto", "target_language_code": "as-IN"})
            return tools, good, bad
    tools, good, bad = asyncio.run(go())
    assert len(tools) == 10 and "hi-IN" in good.content[0].text and not good.is_error
    assert bad.is_error and "cannot combine" in bad.content[0].text


def test_agent_survives_a_lost_connection():
    def ask(prompt):
        raise TimeoutError("timed out")
    kit = draft.run_agent(ask, SPEC, log=lambda *_: None)
    assert kit["tools"] == [] and kit["rounds"]["SARVAM_ASK_MODEL"] == [["bad-reply"]] * 3


def test_schema_link_is_removed(api):
    base, _, reply = api
    reply["/text-lid"] = (200, {"$schema": "https://x", "language_code": "hi-IN"})
    r = call(T["SARVAM_DETECT_LANGUAGE"], {"input": "x"}, end("SARVAM_DETECT_LANGUAGE"), "k", base)
    assert r["data"] == {"language_code": "hi-IN"}


ASK = {"SARVAM_TRANSLATE_TEXT", "SARVAM_TRANSLITERATE_TEXT", "SARVAM_GENERATE_SPEECH", "SARVAM_ASK_MODEL", "SARVAM_START_DOCUMENT_READ", "SARVAM_TRANSCRIBE_AUDIO"}
SAMPLE = {"SARVAM_TRANSLATE_TEXT": {"input": "x", "source_language_code": "en-IN", "target_language_code": "hi-IN"},
          "SARVAM_TRANSLITERATE_TEXT": {"input": "x", "source_language_code": "hi-IN", "target_language_code": "en-IN"},
          "SARVAM_GENERATE_SPEECH": {"text": "x", "language_code": "hi-IN"}, "SARVAM_ASK_MODEL": {"prompt": "x"}, "SARVAM_TRANSCRIBE_AUDIO": {"file_path": "a.wav"},
          "SARVAM_START_DOCUMENT_READ": {"source_url": "https://example.com/a.pdf"}}


def test_reviewer_decisions_are_applied():
    assert {s for s, t in T.items() if t["approval"] == "ask"} == ASK == set(SAMPLE)


@pytest.mark.parametrize("slug", sorted(ASK))
def test_nothing_is_sent_without_a_clear_yes(api, slug, tmp_path, monkeypatch):
    base, seen, _ = api
    monkeypatch.setenv("SARVAM_FILES_DIR", str(tmp_path))
    (tmp_path / "a.wav").write_bytes(wav())
    assert strict_call(T[slug], SAMPLE[slug], end(slug), "k", base)["status"] == "approval_needed"
    for answer in (False, None, "yes"):
        assert strict_call(T[slug], SAMPLE[slug], end(slug), "k", base, approve=lambda q: answer)["status"] == "declined"
    assert seen == []


def test_translate_goes_to_english_by_default(api):
    base, seen, reply = api
    reply["/text-lid"] = (200, {"language_code": "ta-IN"})
    reply["/translate"] = (200, {"translated_text": "ok"})
    asked = []
    r = strict_call(T["SARVAM_TRANSLATE_TEXT"], {"input": "x" * 1500}, end("SARVAM_TRANSLATE_TEXT"), "k", base, approve=lambda q: asked.append(q) or True)
    sent = json.loads(seen[1]["body"])
    assert r["ok"] and (sent["source_language_code"], sent["target_language_code"], sent["model"]) == ("ta-IN", "en-IN", "sarvam-translate:v1")
    assert "1,500 characters" in asked[0] and "\u20b92" in asked[0]


def test_english_text_is_not_translated_to_english(api):
    base, seen, reply = api
    reply["/text-lid"] = (200, {"language_code": "en-IN"})
    r = call(T["SARVAM_TRANSLATE_TEXT"], {"input": "hello"}, end("SARVAM_TRANSLATE_TEXT"), "k", base)
    assert "already in English" in r["error"] and "which one" in r["what_to_do"]
    assert [x["path"] for x in seen] == ["/text-lid"]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("answer,runs", [("yes", 1), ("no", 0), ("cancel", 0), (None, 0)])
def test_mcp_app_asks_the_user(api, mode, answer, runs):
    pytest.importorskip("mcp")
    import asyncio
    from mcp import Client, types
    from agent.serve_mcp import make_server
    base, seen, reply = api
    asked = []

    async def on_ask(ctx, params):
        asked.append(params.message)
        return types.ElicitResult(action="cancel") if answer == "cancel" else types.ElicitResult(action="accept", content={"approve": answer == "yes"})

    async def go():
        async with Client(make_server("k", base), mode=mode, elicitation_callback=on_ask if answer else None) as c:
            return await c.call_tool("SARVAM_TRANSLITERATE_TEXT", SAMPLE["SARVAM_TRANSLITERATE_TEXT"])
    try:
        r = asyncio.run(go())
        assert r.is_error == (answer != "yes")
    except Exception:
        assert answer is None  # An app that cannot ask must not run the tool.
    assert len(seen) == runs and len(asked) == bool(answer)


def test_first_sarvam_draft_no_longer_slips_through():
    old = json.loads((draft.ROOT / "evidence" / "sarvam_first_draft.json").read_text(encoding="utf-8"))
    passed_then = [k for k, r in old["rounds"].items() if r[-1] == []]
    report = checks.check_toolkit(old, SPEC)
    assert len(passed_then) == 3
    assert all("invented-setting" in [x["rule"] for x in report[k]] for k in passed_then)


def test_agent_keeps_its_best_round():
    words = {t["slug"]: t for t in json.loads(draft.WORDS.read_text(encoding="utf-8"))["tools"]}
    seen = {}

    def ask(prompt):
        slug = prompt.split("keep exactly ")[1].split(")")[0]
        seen[slug] = seen.get(slug, 0) + 1
        w = copy.deepcopy(words[slug])
        w["fixed"] = {"made_up": 1}
        if seen[slug] == 3:
            w["fixed"]["also_made_up"] = 2
        return w
    kit = draft.run_agent(ask, SPEC, log=lambda *_: None)
    assert all(set(t["fixed"]) == {"made_up"} for t in kit["tools"])


def test_prompt_gives_the_ai_what_the_checks_demand():
    p = draft.make_prompt(end("SARVAM_GENERATE_SPEECH"), "SARVAM_GENERATE_SPEECH", [], [])
    assert "\u20b92 per 1,000 characters" in p and 'must be "ask"' in p and "must be null" in p
    assert "Allowed names: []" in draft.make_prompt(end("SARVAM_DETECT_LANGUAGE"), "SARVAM_DETECT_LANGUAGE", [], [])


def _tool_call(i, name, args):
    return {"choices": [{"message": {"content": None, "tool_calls": [{"id": str(i), "type": "function", "function": {"name": name, "arguments": args}}]}}]}


@pytest.mark.parametrize("allow,sent", [(True, 1), (False, 0)])
def test_demo_lets_the_ai_choose_and_the_person_decide(api, tmp_path, monkeypatch, allow, sent):
    from agent import demo
    base, seen, reply = api
    monkeypatch.setattr(demo, "ROOT", tmp_path)
    script = iter([_tool_call(1, "SARVAM_MADE_UP", "{}"), _tool_call(2, "SARVAM_TRANSLITERATE_TEXT", "not json"),
                   _tool_call(3, "SARVAM_TRANSLITERATE_TEXT", json.dumps(SAMPLE["SARVAM_TRANSLITERATE_TEXT"])),
                   {"choices": [{"message": {"content": "Done."}}]}])
    bodies = []

    def fake(method, url, body, kind, key):
        bodies.append(json.loads(body))
        return next(script)
    monkeypatch.setattr(demo, "_send", fake)
    reply["/transliterate"] = (200, {"transliterated_text": "x", "request_id": "abc"})
    r = demo.run("private-key", "Hi", approve=lambda q: allow, base=base, out_dir=tmp_path, log=lambda *_: None)
    assert r["answer"] == "Done." and [s["result"]["ok"] for s in r["steps"]] == [False, False, allow]
    assert r["steps"][2]["approval"] == ("allowed" if allow else "refused")
    assert [x["path"] for x in seen] == ["/transliterate"] * sent
    assert len(bodies[0]["tools"]) == 9 and bodies[-1]["messages"][-1]["tool_call_id"] == "3"
    saved = (tmp_path / "results" / "demo.md").read_text(encoding="utf-8")
    assert "private-key" not in saved and "abc" not in saved


def test_demo_explains_an_empty_account(api, tmp_path, monkeypatch):
    from agent import demo
    base, _, reply = api
    monkeypatch.setattr(demo, "ROOT", tmp_path)
    reply["/v2/chat/completions"] = (402, {"error": {"message": "No credits available."}})
    assert "top up" in demo.run("k", base=base, log=lambda *_: None)["answer"]


def test_can_draft_just_one_tool():
    words = {t["slug"]: t for t in json.loads(draft.WORDS.read_text(encoding="utf-8"))["tools"]}
    kit = draft.run_agent(lambda p: copy.deepcopy(words["SARVAM_TRANSCRIBE_AUDIO"]), SPEC, log=lambda *_: None, only="SARVAM_TRANSCRIBE_AUDIO")
    assert [t["slug"] for t in kit["tools"]] == ["SARVAM_TRANSCRIBE_AUDIO"] and kit["rounds"] == {"SARVAM_TRANSCRIBE_AUDIO": [[]]}
