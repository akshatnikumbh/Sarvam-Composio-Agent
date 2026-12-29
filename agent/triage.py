"""Step 1: decide which endpoints deserve to be tools.

Rules run top to bottom and the first match wins. Every endpoint gets a
decision and a reason, so a reviewer can disagree with it.
"""
import re

# The shortlist for a first release is a product decision, not something the
# spec can tell us. Everything else is decided by the rules below.
FIRST_RELEASE = {
    "POST /text-lid", "POST /translate", "POST /transliterate", "POST /speech-to-text",
    "POST /text-to-speech", "POST /v2/chat/completions", "GET /v2/models",
    "POST /doc-ai/v1/job/parse", "GET /doc-ai/v1/job/{job_id}/status", "GET /doc-ai/v1/job/{job_id}/results",
}

RULES = [
    ("skip", r"deprecated", "summary", "Sarvam marks this endpoint as deprecated."),
    ("skip", r"^/speech-to-text-translate", "path", "Legacy. Sarvam says to use /speech-to-text with mode=translate."),
    ("skip", r"^/v1/chat/", "path", "Older version. /v2/chat/completions covers it."),
    ("skip", r"stream", "path", "Streams data. A tool call returns one result, so the plain version fits better."),
    ("ask", r"^/voices/(create|clone)", "path", "Copies a person's voice. Needs a consent policy before any agent can use it."),
    ("ask", r"^/jobs", "path", "Dubbing costs ₹40 per minute per language. Needs a spending limit first."),
    ("ask", r"^DELETE ", "id", "Deletes data. Needs an approval step and a clear use case."),
    ("later", r"upload|download", "path", "File plumbing. Should be hidden inside another tool, not shown to the agent."),
]


def triage(endpoints):
    out = []
    for e in endpoints:
        if e["id"] in FIRST_RELEASE:
            out.append({**_slim(e), "decision": "build", "reason": "Common job, one clear result, and testable with a new account."})
            continue
        for decision, pattern, field, reason in RULES:
            if re.search(pattern, e[field], re.I):
                out.append({**_slim(e), "decision": decision, "reason": reason})
                break
        else:
            out.append({**_slim(e), "decision": "later", "reason": "Useful, but not needed for a first release."})
    return out


def _slim(e):
    return {"id": e["id"], "summary": e["summary"]}
