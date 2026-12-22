"""One MCP server per department, over the runtime's sessions (design note 013).

Sessions are explicit ids, not MCP sessions (MCP 2026-07-28): a call names its session
in `_meta["habitat/session"]`, or in a `Habitat-Session` header. Since note 076 the caller
comes from the gateway's headers on the HTTP request, and the runtime checks the session's
binding against it.
"""

import logging
from collections.abc import Mapping
from typing import Any

import mcp_types as types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from pydantic import JsonValue

from habitat_env.core.binding import Caller, caller_of
from habitat_env.shell.runtime import EndedError, ForbiddenError, NotFoundError, Runtime

SESSION_META = "habitat/session"
SESSION_HEADER = "habitat-session"
log = logging.getLogger("habitat.env")


def headers_of(ctx: ServerRequestContext[Any, Any]) -> dict[str, str]:
    """The HTTP request's headers; none when the call did not arrive over HTTP."""
    found = getattr(ctx.request, "headers", None)
    return {str(k): str(v) for k, v in found.items()} if found is not None else {}


def session_id(ctx: ServerRequestContext[Any, Any], meta: Mapping[str, Any] | None) -> str | None:
    if meta and isinstance(meta.get(SESSION_META), str):
        return str(meta[SESSION_META])
    for name, value in headers_of(ctx).items():
        if name.lower() == SESSION_HEADER:
            return value
    return None


def _error(text: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(text=f"Error: {text}")], is_error=True)


def department_server(runtime: Runtime, department: str) -> Server[Any]:
    async def list_tools(
        ctx: ServerRequestContext[Any, Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        specs = runtime.agent_tool_specs(
            department, session_id(ctx, params.meta if params else None)
        )
        return types.ListToolsResult(
            tools=[
                types.Tool(name=s.name, description=s.description, input_schema=dict(s.parameters))
                for s in specs
            ]
        )

    async def call_tool(
        ctx: ServerRequestContext[Any, Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        found = session_id(ctx, params.meta)
        if found is None:
            return _error(f"no session: pass _meta[{SESSION_META!r}]")
        caller = caller_of(headers_of(ctx), runtime.gateway_token)
        if not isinstance(caller, Caller):
            log.warning("tool call refused: session=%s reason=%s", found, caller.reason)
            return _error(caller.reason)
        arguments: dict[str, JsonValue] = dict(params.arguments or {})
        try:
            result = await runtime.call_tool(found, department, params.name, arguments, caller)
        except (NotFoundError, ForbiddenError, EndedError) as error:
            # D14: a call on a closed session is refused as a call on an ended one is.
            return _error(str(error))
        return types.CallToolResult(
            content=[types.TextContent(text=result.content)], is_error=result.error
        )

    return Server(
        f"habitat-{department}",
        instructions=f"Tools of the {department} department. Name your session in _meta.",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )
