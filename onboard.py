"""Toolkit onboarding agent. Commands: plan, check, draft, test, demo, serve."""
import argparse
import asyncio
import getpass
import json
import os
import sys

from agent import checks, draft, triage
from agent.spec import ROOT, Spec


def key():
    k = os.environ.get("SARVAM_API_KEY") or getpass.getpass("Sarvam API key (hidden): ")
    return k.strip() or sys.exit("No key given.")


def save(name, data):
    path = ROOT / "results" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Saved to results/{name}")


def show(report):
    for slug, items in report.items():
        print(f"{'ok ' if not items else '!! '} {slug}")
        for x in items:
            print(f"      {x['level']}: {x['message']}")
    t = checks.totals(report)
    print(f"\n{t['clean_tools']} of {t['tools']} tools clean, {t['block']} blocking, {t['warn']} to look at")
    return t


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["plan", "check", "draft", "test", "demo", "serve"])
    p.add_argument("--document", help="With test: also read this PDF or image (₹0.50 per page)")
    p.add_argument("--only", help="With draft: write just this tool, such as SARVAM_TRANSCRIBE_AUDIO")
    p.add_argument("--request", help="With demo: your own request, in quotes")
    a = p.parse_args()
    spec = Spec()
    if a.command == "plan":
        rows = triage.triage(spec.endpoints())
        for r in rows:
            print(f"{r['decision']:6} {r['id']:62} {r['reason']}")
        save("plan.json", rows)
    elif a.command == "check":
        kit = draft.build(spec=spec)
        report = checks.check_toolkit(kit, spec)
        save("toolkit.json", kit)
        sys.exit(1 if show(report)["block"] else 0)
    elif a.command == "draft":
        k = key()
        kit = draft.run_agent(lambda q: draft.ask_sarvam(q, k), spec, only=a.only)
        if a.only:
            save("agent_draft_one.json", kit)
        else:
            show(checks.check_toolkit(kit, spec))
            save("agent_draft.json", kit)
    elif a.command == "test":
        from agent.live_test import run
        report = run(key(), document=a.document)
        sys.exit(0 if report["passed"] == report["total"] else 1)
    elif a.command == "demo":
        from agent.demo import REQUEST, run
        run(key(), a.request or REQUEST)
    else:
        from agent.serve_mcp import main as serve
        asyncio.run(serve())


if __name__ == "__main__":
    main()
