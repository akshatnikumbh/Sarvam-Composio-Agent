"""Step 3: quality checks. Plain rules, no AI, so the same draft always gets the same result.

Levels: "block" stops a tool from shipping, "warn" needs a person to look.
"""
import re

GOOD_SLUG = re.compile(r"^[A-Z][A-Z0-9]*(_[A-Z0-9]+)+$")
MARKUP = re.compile(r"\*\*|```|</?\w+>|\]\(|^#+ ", re.M)
OLD = re.compile(r"\blegacy\b|\bdeprecated\b", re.I)
MAX_INPUTS = 8

# The reviewer's rule: anything that costs money asks first. They exempted language detection.
PAID_WITHOUT_ASKING = {"POST /text-lid"}


def _finding(level, rule, message):
    return {"level": level, "rule": rule, "message": message}


def check_tool(tool, endpoint, all_slugs, prefix="SARVAM_"):
    f = []
    add = lambda *a: f.append(_finding(*a))
    slug, desc = tool["slug"], tool["description"]
    spec, params = endpoint["params"], tool["params"]
    fixed, handled = tool.get("fixed", {}), tool.get("handled", {})

    # Can an agent find and choose this tool?
    if not GOOD_SLUG.match(slug) or not slug.startswith(prefix):
        add("block", "name", f"{slug} does not follow {prefix}ACTION naming.")
    if len(slug) > 60:
        add("block", "name", f"{slug} is longer than 60 characters.")
    if not 60 <= len(desc) <= 700:
        add("warn", "description", f"Description is {len(desc)} characters. Aim for 60 to 700.")
    if MARKUP.search(desc):
        add("warn", "description", "Description contains page formatting (bold, links or headings).")
    if "use when" not in desc.lower():
        add("warn", "when-to-use", "Description never says when to use the tool.")

    # Do the inputs match the real API?
    for name, p in params.items():
        source = spec.get(p.get("maps_to", name))
        if source is None:
            add("block", "invented-input", f"'{name}' does not exist in the API spec.")
            continue
        if not p.get("description"):
            add("warn", "input-help", f"'{name}' has no description.")
        extra = set(map(str, p.get("enum", []))) - set(map(str, source.get("enum", p.get("enum", []))))
        if extra:
            add("block", "invented-value", f"'{name}' allows values the API does not: {sorted(extra)}.")
        if OLD.search(source["description"][:900]) and re.search(rf"`?{name}`?\W+is legacy|^legacy", source["description"], re.I):
            add("block", "old-input", f"'{name}' is legacy in Sarvam's docs.")
        limit = source.get("maxLength")
        if limit and p.get("maxLength") != limit:
            add("warn", "hidden-limit", f"'{name}' has a {limit}-character limit that the tool does not show.")
    for name, source in spec.items():
        if source["required"] and name not in fixed and name not in handled:
            if not any(p.get("maps_to", n) == name and (p.get("required") or p.get("default") is not None) for n, p in params.items()):
                add("block", "missing-input", f"The API requires '{name}', but the tool does not ask for it.")

    # Traps that only show up at run time.
    if "model" in spec and "model" not in fixed and "model" not in handled:
        m = params.get("model")
        if not (m and (m.get("required") or m.get("default"))):
            add("block", "model-not-set", "Model is left to the API's default. Sarvam says to always set it.")
    for name in fixed:
        if name not in spec:
            add("block", "invented-setting", f"Sets '{name}' to '{fixed[name]}', but this endpoint has no such setting.")
        elif name in params:
            add("block", "setting-twice", f"'{name}' is set by the tool but also offered to the agent.")
        elif name in handled:
            add("block", "setting-twice", f"'{name}' is fixed, but the code already chooses it.")
    if len(params) > MAX_INPUTS:
        add("warn", "too-many-inputs", f"Offers {len(params)} inputs. Keep the {MAX_INPUTS} or fewer that agents need.")
    model = fixed.get("model")
    if model and "enum" in spec.get("model", {}) and model not in spec["model"]["enum"]:
        add("block", "invented-value", f"Model '{model}' is not in the spec.")
    model_text = " ".join(s["description"] for n, s in spec.items() if n != "model")
    if len(set(re.findall(r"\b(?:mayura|sarvam-translate):v\d", model_text))) > 1 and "model" not in handled:
        add("block", "model-conflict", "Some inputs only work with some models, and nothing stops a bad combination.")
    if "base64" in endpoint["description"].lower() and tool.get("output") != "file":
        add("block", "huge-output", "Returns base64 audio as text, which would flood the agent's context.")
    if "file" in spec and spec["file"]["required"] and "file" not in handled:
        add("block", "file-input", "Needs a raw file, which an agent cannot type into a field.")
    starts_job = "`job_id`" in endpoint["description"] and endpoint["method"] == "POST"
    nxt = tool.get("next")
    if nxt and not starts_job:
        add("block", "wrong-next", f"Tells the agent to call {nxt} next, but this tool gives its result straight away.")
    if starts_job:
        if not nxt or nxt not in all_slugs or nxt not in desc:
            add("block", "dead-end", "Starts a background job but does not name the tool that checks it.")
    if "stream" in params:
        add("warn", "stream-input", "Offers a streaming option that a tool call cannot use.")

    # Is it safe?
    tags = tool.get("tags", {})
    if not tags:
        add("block", "no-safety-tags", "Does not say whether it is read-only, destructive or paid.")
    else:
        if tags.get("read_only") and starts_job:
            add("block", "wrong-safety-tag", "Marked read-only but it creates a job.")
        if endpoint["method"] == "DELETE" and tool.get("approval") != "ask":
            add("block", "needs-approval", "Deletes data without asking a person.")
        if tags.get("paid") and tool.get("approval") != "ask" and tool["endpoint"] not in PAID_WITHOUT_ASKING:
            add("block", "approval-rule", "Costs money but does not ask first. The reviewer requires it.")
        if tool.get("approval") == "ask" and not re.search(r"ask the user first|confirm first", desc, re.I):
            add("block", "approval-not-said", "Needs approval, but the description does not tell the agent to ask.")
        if tags.get("paid") and not tool.get("cost"):
            add("warn", "cost-hidden", "Costs money but does not say how much.")
    return f


def check_toolkit(toolkit, spec):
    ends = spec.by_id()
    slugs = {t["slug"] for t in toolkit["tools"]}
    report = {}
    for t in toolkit["tools"]:
        report[t["slug"]] = check_tool(t, ends[t["endpoint"]], slugs)
    return report


def totals(report):
    flat = [x for items in report.values() for x in items]
    return {"block": sum(x["level"] == "block" for x in flat), "warn": sum(x["level"] == "warn" for x in flat),
            "clean_tools": sum(not v for v in report.values()), "tools": len(report)}


def straight_copy(spec, ids):
    """The no-thought baseline: copy each endpoint from the spec as it is."""
    ends, tools = spec.by_id(), []
    for i in ids:
        e = ends[i]
        slug = "SARVAM_" + re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", e["operation"]).upper()
        tools.append({"slug": slug, "name": e["summary"], "description": e["description"], "endpoint": i,
                      "params": {n: {k: v for k, v in p.items() if k != "in"} for n, p in e["params"].items()}})
    return {"toolkit": "SARVAM", "tools": tools}
