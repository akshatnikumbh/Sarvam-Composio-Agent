"""Register the same tools as a local toolkit in Composio's own SDK."""
from typing import Literal, Optional

from pydantic import ConfigDict, Field, create_model

from .draft import build
from .runtime import call
from .spec import Spec

TYPES = {"string": str, "integer": int, "number": float, "boolean": bool, "array": list, "object": dict}


def input_model(tool):
    fields = {}
    for name, p in tool["params"].items():
        kind = Literal[tuple(p["enum"])] if p.get("enum") else TYPES[p["type"]]
        limits = {to: p[k] for k, to in (("minimum", "ge"), ("maximum", "le"), ("maxLength", "max_length")) if k in p}
        if p.get("required"):
            fields[name] = (kind, Field(description=p["description"], **limits))
        else:
            fields[name] = (Optional[kind], Field(default=None, description=p["description"], **limits))
    return create_model(tool["slug"].title().replace("_", ""), __config__=ConfigDict(extra="forbid"), **fields)


def make_toolkit(composio, api_key=None, **options):
    """Pass approve=function(question) -> bool. Without it, tools that need approval will not run.

    Usage: composio.create(user_id="me", experimental={"local_toolkits": [make_toolkit(composio)]})"""
    spec = Spec()
    kit, ends = build(spec=spec), spec.by_id()
    local = composio.experimental.Toolkit(slug=kit["toolkit"], name=kit["name"], description=kit["description"])
    for tool in kit["tools"]:
        def run(input, ctx, tool=tool):
            return call(tool, input.model_dump(exclude_none=True), ends[tool["endpoint"]], api_key, **options)

        execute = _two_inputs(run, input_model(tool))
        local.tool(slug=tool["slug"].removeprefix("SARVAM_"), name=tool["name"], description=tool["description"])(execute)
    return local


def _two_inputs(run, model):
    def execute(input, ctx):
        return run(input, ctx)
    execute.__annotations__["input"] = model
    return execute
