"""How a tool describes its inputs to an AI."""

FACTS = ("type", "description", "enum", "default", "minimum", "maximum", "maxLength")


def input_schema(tool):
    props = {n: {k: p[k] for k in FACTS if k in p} for n, p in tool["params"].items()}
    return {"type": "object", "properties": props, "additionalProperties": False,
            "required": [n for n, p in tool["params"].items() if p.get("required")]}
