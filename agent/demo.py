"""Watch an AI use the toolkit.

The AI gets a plain request and the tool descriptions, nothing else. It decides which
tools to call and in what order. Every paid step stops and asks you first.
"""
import json
import os
import time
import urllib.error

from .draft import build
from .runtime import BASE, ERRORS, _message, _send, call
from .serve_mcp_schema import input_schema
from .spec import ROOT, Spec

REQUEST = ("A customer sent this message: 'என் ஆர்டர் எப்போது வரும்?' Tell me in English what they want. "
           "Then write a short reply in their language saying the order will arrive tomorrow, and read that reply aloud.")
RULES = ("You help a shop owner. Use the tools for every translation, transcription and audio step; do not do them yourself. "
         "The app asks the user for approval, so call a tool when you need it. If a tool fails, read what_to_do. Finish with a short summary in English.")
MAX_STEPS = 10


def ask_person(question):
    print("\n   NEEDS YOUR APPROVAL")
    for line in question.split("\n"):
        print("   | " + line)
    return input("   Type y to allow, anything else to refuse: ").strip().lower() in ("y", "yes")


def run(api_key, request=REQUEST, approve=ask_person, base=BASE, out_dir="results", log=print):
    spec = Spec()
    kit, ends = build(spec=spec), spec.by_id()
    tools = {t["slug"]: t for t in kit["tools"] if t["slug"] != "SARVAM_ASK_MODEL"}  # The AI is already this model.
    offered = [{"type": "function", "function": {"name": t["slug"], "description": t["description"], "parameters": input_schema(t)}} for t in tools.values()]
    messages = [{"role": "system", "content": RULES}, {"role": "user", "content": request}]
    steps, answer = [], None
    log(f"REQUEST\n   {request}\n\nThe AI can see {len(offered)} tools. It decides what to do.")
    for _ in range(MAX_STEPS):
        body = {"model": "sarvam-105b", "messages": messages, "tools": offered, "max_tokens": 6000, "reasoning_effort": "low", "temperature": 0.2}
        try:
            reply = _send("POST", base + "/v2/chat/completions", json.dumps(body).encode(), "application/json", api_key)["choices"][0]["message"]
        except urllib.error.HTTPError as e:
            answer = f"Stopped: {_message(e.read())} {ERRORS.get(e.code, ('Try again.',))[0]}"
            break
        calls = reply.get("tool_calls") or []
        if not calls:
            answer = (reply.get("content") or "").strip() or "Stopped: the AI gave no answer."
            break
        messages.append({"role": "assistant", "content": reply.get("content") or "", "tool_calls": calls})
        for c in calls:
            name, step = c["function"]["name"], {"approval": "not needed"}
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                args = None
            log(f"\nSTEP {len(steps) + 1}: the AI chose {name}\n   inputs: {json.dumps(args, ensure_ascii=False)}")

            def approval(question):
                yes = approve(question) is True
                step["approval"] = "allowed" if yes else "refused"
                return yes
            start = time.time()
            if name not in tools:
                result = {"ok": False, "error": f"No tool called {name}."}
            elif not isinstance(args, dict):
                result = {"ok": False, "error": "The inputs were not valid JSON.", "what_to_do": "Send them again."}
            else:
                result = call(tools[name], args, ends[tools[name]["endpoint"]], api_key, base, out_dir, approval)
            log(f"   result: {json.dumps(result, ensure_ascii=False)[:400]}")
            steps.append({"tool": name, "inputs": args, **step, "result": result, "seconds": round(time.time() - start, 1)})
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(result, ensure_ascii=False)[:8000]})
    answer = answer or f"Stopped after {MAX_STEPS} rounds without finishing."
    log(f"\nFINAL ANSWER\n   {answer}")
    report = {"model": "sarvam-105b", "request": request, "steps": steps, "answer": answer}
    _save(report)
    log("\nSaved to results/demo.md and results/demo.json")
    return report


def _save(r):
    folder = ROOT / "results"
    folder.mkdir(exist_ok=True)
    (folder / "demo.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    out = [f"# One real run\n\nThe AI ({r['model']}) was given the request and the tool descriptions. It chose the tools itself.\n\n**Request:** {r['request']}\n"]
    for i, s in enumerate(r["steps"], 1):
        data = s["result"].get("data")
        shown = {k: v for k, v in data.items() if k != "request_id"} if isinstance(data, dict) else s["result"]
        out.append(f"## Step {i}: {s['tool']}\n\n- **Approval:** {s['approval']}\n- **Inputs:** `{json.dumps(s['inputs'], ensure_ascii=False)}`\n- **Result:** `{json.dumps(shown, ensure_ascii=False)[:600]}`\n")
    out.append(f"## Final answer\n\n{r['answer']}\n")
    (folder / "demo.md").write_text("\n".join(out), encoding="utf-8")
