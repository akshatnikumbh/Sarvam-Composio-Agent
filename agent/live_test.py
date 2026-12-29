"""Try the tools on the real Sarvam API. Costs roughly ₹2 of credit. Never saves your key."""
import json
import re
import time
from datetime import datetime, timezone

from .draft import build
from .runtime import BASE, call
from .spec import ROOT, Spec


def run(api_key, base=BASE, document=None, out_dir="results", log=print):
    spec = Spec()
    kit, ends = build(spec=spec), spec.by_id()
    tools, rows = {t["slug"]: t for t in kit["tools"]}, []

    def go(slug, args, key=api_key, approve=lambda question: True):  # Running this test is the approval.
        return call(tools[slug], args, ends[tools[slug]["endpoint"]], key, base, out_dir, approve)

    def case(name, slug, args, passed, key=api_key, **options):
        start = time.time()
        r = go(slug, args, key, **options)
        try:
            ok = bool(passed(r))
        except (KeyError, TypeError, IndexError, AttributeError):
            ok = False
        rows.append({"test": name, "tool": slug, "passed": ok, "seconds": round(time.time() - start, 2),
                     "input": {k: str(v)[:120] for k, v in args.items()}, "result": json.dumps(r, ensure_ascii=False)[:500]})
        log(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"\n      {r.get('status') or ''} {r.get('error') or 'Unexpected result'}"))
        return r

    ok = lambda r: r["ok"]
    case("A wrong key gives a clear message", "SARVAM_DETECT_LANGUAGE", {"input": "hello"},
         lambda r: not r["ok"] and r["status"] in (401, 403) and "reconnect" in r["what_to_do"], key="wrong-key")
    case("The chat model we use is still offered", "SARVAM_LIST_MODELS", {}, lambda r: ok(r) and "sarvam-105b" in json.dumps(r))
    case("Does nothing without approval", "SARVAM_TRANSLATE_TEXT", {"input": "Hello", "source_language_code": "en-IN", "target_language_code": "hi-IN"},
         lambda r: r["status"] == "approval_needed" and "Cost" in r["question"], approve=None)
    case("Translates Hindi to English by default", "SARVAM_TRANSLATE_TEXT", {"input": "मेरा ऑर्डर कब आएगा?"},
         lambda r: "order" in r["data"]["translated_text"].lower())
    case("Asks which language if the text is already English", "SARVAM_TRANSLATE_TEXT", {"input": "Your order will arrive tomorrow."},
         lambda r: not r["ok"] and "already in English" in r["error"])
    case("Detects Hindi", "SARVAM_DETECT_LANGUAGE", {"input": "मेरा ऑर्डर कब आएगा?"}, lambda r: r["data"]["language_code"] == "hi-IN")
    case("Translates English to Hindi", "SARVAM_TRANSLATE_TEXT", {"input": "Your order will arrive tomorrow.", "source_language_code": "en-IN", "target_language_code": "hi-IN"},
         lambda r: r["data"]["model_used"] == "mayura:v1" and re.search("[\u0900-\u097f]", r["data"]["translated_text"]))
    case("Switches model for Assamese", "SARVAM_TRANSLATE_TEXT", {"input": "Your order will arrive tomorrow.", "source_language_code": "en-IN", "target_language_code": "as-IN"},
         lambda r: r["data"]["model_used"] == "sarvam-translate:v1" and r["data"]["translated_text"])
    case("Odia works with the code od-IN", "SARVAM_TRANSLATE_TEXT", {"input": "Thank you.", "source_language_code": "en-IN", "target_language_code": "od-IN"},
         lambda r: re.search("[\u0b00-\u0b7f]", r["data"]["translated_text"]))
    case("Explains a combination Sarvam cannot do", "SARVAM_TRANSLATE_TEXT", {"input": "Hello", "source_language_code": "auto", "target_language_code": "as-IN"},
         lambda r: not r["ok"] and "cannot combine" in r["error"])
    case("Writes Hindi in English letters", "SARVAM_TRANSLITERATE_TEXT", {"input": "नमस्ते", "source_language_code": "hi-IN", "target_language_code": "en-IN"},
         lambda r: re.search("[a-z]", r["data"]["transliterated_text"], re.I))
    said = "नमस्ते, आपका ऑर्डर कल आएगा।"
    spoken = case("Saves speech as a file", "SARVAM_GENERATE_SPEECH", {"text": said, "language_code": "hi-IN"}, lambda r: r["data"]["files"])
    if spoken["ok"] and spoken["data"]["files"]:
        case("Hears back what it just said", "SARVAM_TRANSCRIBE_AUDIO", {"file_path": spoken["data"]["files"][0], "language_code": "hi-IN"},
             lambda r: "नमस्ते" in r["data"]["transcript"] and "कल" in r["data"]["transcript"])
    case("Answers a question in Hindi", "SARVAM_ASK_MODEL", {"prompt": "भारत की राजधानी क्या है? एक शब्द में उत्तर दें।", "reasoning_effort": "low"},
         lambda r: "दिल्ली" in r["data"]["answer"])
    if document:
        job = case("Starts reading a document", "SARVAM_START_DOCUMENT_READ", {"file_path": document, "language": "en-IN"}, lambda r: r["data"]["job_id"])
        if job["ok"]:
            for _ in range(36):
                state = go("SARVAM_CHECK_DOCUMENT_JOB", {"job_id": job["data"]["job_id"]})
                if not state["ok"] or state["data"]["status"] in ("completed", "partially_completed", "failed", "rejected"):
                    break
                time.sleep(5)
            case("Returns the document's text", "SARVAM_GET_DOCUMENT_TEXT", {"job_id": job["data"]["job_id"]}, lambda r: r["data"]["documents"][0]["pages"][0]["text"])
    report = {"kind": "sarvam-live-results", "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "passed": sum(r["passed"] for r in rows), "total": len(rows), "tests": rows}
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "live.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"\n{report['passed']} of {report['total']} passed. Saved to results/live.json")
    return report
