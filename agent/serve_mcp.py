"""Offer the toolkit to Claude, Cursor or any other MCP app on this computer."""
import asyncio
import hashlib
import json
import os

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from .draft import build
from .runtime import call
from .spec import Spec

FACTS = ("type", "description", "enum", "default", "minimum", "maximum", "maxLength")

YES_NO = {"type": "object", "required": ["approve"], "properties": {"approve": {"type": "boolean", "title": "Allow this"}}}


def _reply(result):
    return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))], is_error=not result["ok"])


def input_schema(tool):
    props = {n: {k: p[k] for k in FACTS if k in p} for n, p in tool["params"].items()}
    return {"type": "object", "properties": props, "additionalProperties": False,
            "required": [n for n, p in tool["params"].items() if p.get("required")]}


def make_server(api_key=None, base=None):
    spec = Spec()
    kit, ends = build(spec=spec), spec.by_id()
    tools = {t["slug"]: t for t in kit["tools"]}

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=[types.Tool(
            name=t["slug"], title=t["name"], description=t["description"], input_schema=input_schema(t),
            annotations=types.ToolAnnotations(read_only_hint=t["tags"]["read_only"], destructive_hint=t["tags"]["destructive"], open_world_hint=True),
        ) for t in tools.values()])

    async def ask_user(ctx, question):
        """For apps on the older MCP version: ask in the middle of the call."""
        reply = await ctx.session.elicit_form(question, YES_NO, ctx.request_id)
        return reply.action == "accept" and (reply.content or {}).get("approve") is True

    async def call_tool(ctx, params):
        t, args = tools.get(params.name), params.arguments or {}
        if not t:
            return _reply({"ok": False, "error": f"No tool called {params.name}."})
        extra = {"base": base} if base else {}

        def run(approve=None):
            return asyncio.to_thread(call, t, args, ends[t["endpoint"]], api_key,
                                     out_dir=os.environ.get("SARVAM_FILES_DIR") or ".", approve=approve, **extra)

        if os.environ.get("SARVAM_APPROVAL") == "app":  # The person has chosen to rely on their app's own prompt.
            return _reply(await run(lambda q: True))
        ticket = hashlib.sha256(json.dumps([t["slug"], args], sort_keys=True).encode()).hexdigest()
        answer = (params.input_responses or {}).get("approve")
        if answer is not None:
            # The ticket ties the answer to these exact inputs.
            yes = params.request_state == ticket and answer.action == "accept" and (answer.content or {}).get("approve") is True
            return _reply(await run(lambda q: yes))
        result = await run()
        if result.get("status") != "approval_needed":
            return _reply(result)
        if ctx.protocol_version >= "2026-07-28":
            form = types.ElicitRequest(params=types.ElicitRequestFormParams(message=result["question"], requested_schema=YES_NO))
            return types.InputRequiredResult(input_requests={"approve": form}, request_state=ticket)
        if ctx.session.check_client_capability(types.ClientCapabilities(elicitation=types.ElicitationCapability())):
            yes = await ask_user(ctx, result["question"])
            return _reply(await run(lambda q: yes))
        return _reply(result)

    return Server("sarvam-toolkit", version="0.1.0", on_list_tools=list_tools, on_call_tool=call_tool)


async def main():
    server = make_server()
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())
