"""Step 2: write the tools, check them, fix what failed, repeat.

One rule keeps this safe: the AI only writes words and choices. Types, allowed
values, limits and prices are always copied from the source, so it cannot make them up.
"""
import json
import urllib.request

from . import checks
from .runtime import HELPERS
from .spec import ROOT, Spec

WORDS = ROOT / "toolkit" / "words.json"
PRICES = json.loads((ROOT / "toolkit" / "prices.json").read_text(encoding="utf-8"))
MAX_ROUNDS = 3


def assemble(words, endpoint):
    """Join the AI's wording with facts from the spec."""
    helper = HELPERS.get(endpoint["id"], {})
    params = {}
    for name, w in words.get("params", {}).items():
        w = {"description": w} if isinstance(w, str) else dict(w)
        source_name = helper.get("maps_to", {}).get(name, name)
        source = endpoint["params"].get(source_name)
        p = {"description": w.get("description", "")}
        if source_name != name:
            p.update(maps_to=source_name, type="string", required=name in helper.get("required", []))
        elif source:
            for key in ("type", "required", "enum", "default", "minimum", "maximum", "maxLength"):
                if key in source:
                    p[key] = source[key]
            if len(p.get("enum", [])) > 60:
                p.pop("enum"), p.pop("default", None)  # Checked at run time instead of filling the agent's context.
        if name in helper.get("defaults", {}):
            p.update(required=False, default=helper["defaults"][name])
        params[name] = p
    tool = {k: words[k] for k in ("slug", "name", "description", "approval", "fixed", "next") if words.get(k) is not None}
    tool.update(endpoint=endpoint["id"], params=params, handled=helper.get("handled", {}))
    if words.get("tags") is not None:
        tool["tags"] = {**words["tags"], "paid": PRICES[endpoint["id"]] != "Free"}
    tool["cost"] = PRICES[endpoint["id"]]
    if helper.get("output"):
        tool["output"] = helper["output"]
    return tool


def build(words=None, spec=None):
    spec = spec or Spec()
    words = words or json.loads(WORDS.read_text(encoding="utf-8"))
    ends = spec.by_id()
    return {**{k: v for k, v in words.items() if k != "tools"},
            "tools": [assemble(w, ends[w["endpoint"]]) for w in words["tools"]]}


PROMPT = """You write tools that AI agents use to call an API. Reply with one JSON object and nothing else.

Keys: slug (keep exactly {slug}), name, description, params, fixed, tags, approval, next.
- description: 60 to 700 characters, plain text. Say what it does, then "Use when ...", then what it is NOT for.
- params: object of input name to a one-sentence description. Only use names from ALLOWED INPUTS. Include every required one. At most 8. Leave out inputs most agents never need, streaming, and anything the docs call legacy.
- fixed: inputs you set yourself. Allowed names: {can_fix}. If that list is empty, use {{}}. Never put the same name in params. Use the newest non-legacy model named in the docs.
- tags: {{"read_only": bool, "destructive": bool}}
- approval: must be "{approval}". If "ask", the description must say "Ask the user first".
- next: {next_rule}

PRICE: {price}
OTHER TOOLS IN THIS TOOLKIT: {siblings}
HANDLED FOR YOU (do not include): {handled}
ALLOWED INPUTS: {allowed}
API DOCS: {docs}
{feedback}"""


def make_prompt(endpoint, slug, siblings, failures):
    helper = HELPERS.get(endpoint["id"], {})
    hidden = set(helper.get("handled", {})) | set(helper.get("maps_to", {}).values())
    allowed = {n: {"required": p["required"], "docs": p["description"][:500], **({"values": p["enum"][:40]} if "enum" in p else {})}
               for n, p in endpoint["params"].items() if n not in hidden}
    allowed.update({n: {"required": n in helper.get("required", []), "docs": helper["docs"][n]} for n in helper.get("maps_to", {})})
    feedback = ""
    if failures:
        feedback = "YOUR LAST DRAFT FAILED THESE CHECKS. Fix all of them:\n" + "\n".join(f"- {x['message']}" for x in failures)
    price = PRICES[endpoint["id"]]
    ask = price != "Free" and endpoint["id"] not in checks.PAID_WITHOUT_ASKING
    starts_job = "`job_id`" in endpoint["description"] and endpoint["method"] == "POST"
    return PROMPT.format(slug=slug, price=price, approval="ask" if ask else "auto",
                         can_fix=[n for n in allowed if n in ("model",)],
                         next_rule="slug of the tool that checks the job. Name it in the description." if starts_job else "must be null. The result comes straight back.", siblings=", ".join(siblings), handled=json.dumps(helper.get("handled", {})),
                         allowed=json.dumps(allowed, ensure_ascii=False), docs=endpoint["description"][:2500], feedback=feedback)


def ask_sarvam(prompt, api_key, base="https://api.sarvam.ai"):
    body = json.dumps({"model": "sarvam-105b", "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.2, "max_tokens": 6000, "reasoning_effort": "low",
                       "response_format": {"type": "json_object"}}).encode()
    req = urllib.request.Request(base + "/v2/chat/completions", body,
                                 {"api-subscription-key": api_key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        text = json.loads(r.read())["choices"][0]["message"]["content"] or ""
    return json.loads(text[text.index("{"): text.rindex("}") + 1])


def run_agent(ask, spec=None, plan=None, log=print, only=None):
    """Draft every shortlisted tool from scratch. `ask` takes a prompt and returns a dict."""
    spec = spec or Spec()
    plan = plan or json.loads(WORDS.read_text(encoding="utf-8"))
    ends, slugs = spec.by_id(), [t["slug"] for t in plan["tools"]]
    out, history = [], {}
    for item in plan["tools"]:
        if only and item["slug"] != only:
            continue
        endpoint, slug, failures, rounds, best = ends[item["endpoint"]], item["slug"], [], [], None
        for n in range(1, MAX_ROUNDS + 1):
            try:
                words = ask(make_prompt(endpoint, slug, [s for s in slugs if s != slug], failures))
                words.update(slug=slug, endpoint=endpoint["id"])
                tool = assemble(words, endpoint)
                failures = checks.check_tool(tool, endpoint, set(slugs))
            except (ValueError, KeyError, TypeError, AttributeError, OSError) as err:
                tool, failures = None, [{"level": "block", "rule": "bad-reply", "message": f"Reply was not a valid tool: {err}"}]
            score = (sum(x["level"] == "block" for x in failures), len(failures))
            if tool and (best is None or score < best[0]):  # A later round can be worse, so keep the best one.
                best = (score, tool)
            rounds.append([x["rule"] for x in failures])
            log(f"\n{slug}: attempt {n}")
            if tool:
                log(f"   wrote: {tool['description']}")
                log(f"   sets: {tool.get('fixed') or 'nothing'}  asks first: {tool.get('approval') == 'ask'}")
            for x in failures:
                log(f"   CHECK FAILED: {x['message']}")
            log("   All checks passed." if not failures else "   Sending these back to the AI." if n < MAX_ROUNDS else "   Out of attempts. Keeping the best one for a person to fix.")
            if not failures:
                break
        history[slug] = rounds
        if best:
            out.append(best[1])
    return {**{k: v for k, v in plan.items() if k != "tools"}, "drafted_by": "sarvam-105b", "tools": out, "rounds": history}
