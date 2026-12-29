"""Builds the review page from the real plan, toolkit and check results."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import checks, draft, triage
from agent.spec import Spec

spec = Spec()
kit = draft.build(spec=spec)
raw = checks.straight_copy(spec, [t["endpoint"] for t in kit["tools"]])
before, after = checks.check_toolkit(raw, spec), checks.check_toolkit(kit, spec)
by_end = {t["endpoint"]: before[t["slug"]] for t in raw["tools"]}
tools = [{**{k: t.get(k) for k in ("slug", "name", "description", "endpoint", "fixed", "handled", "tags", "approval", "cost", "next")},
          "params": [{"name": n, "required": bool(p.get("required")), "description": p["description"], "limit": p.get("maxLength")} for n, p in t["params"].items()],
          "copy_problems": by_end[t["endpoint"]], "problems": after[t["slug"]]} for t in kit["tools"]]
live = ROOT / "evidence" / "live_results.json"
decisions = {d["slug"]: d for d in json.loads((ROOT / "toolkit" / "decisions.json").read_text(encoding="utf-8"))}
for t in tools:
    t["review"] = decisions.get(t["slug"])
second = checks.totals(checks.check_toolkit(json.loads((ROOT / "evidence" / "sarvam_second_draft.json").read_text(encoding="utf-8")), spec))
data = {"sarvam2": second, "tools": tools, "plan": triage.triage(spec.endpoints()), "before": checks.totals(before), "after": checks.totals(after), "sarvam": checks.totals(checks.check_toolkit(json.loads((ROOT / "evidence" / "sarvam_first_draft.json").read_text(encoding="utf-8")), spec)),
        "live": json.loads(live.read_text(encoding="utf-8")) if live.exists() else None}
html = (ROOT / "page" / "template.html").read_text(encoding="utf-8")
(ROOT / "page" / "index.html").write_text(html.replace("/*DATA*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/")), encoding="utf-8")
print(data["before"], data["after"], len(data["plan"]))
