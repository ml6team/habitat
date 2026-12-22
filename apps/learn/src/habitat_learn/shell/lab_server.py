"""The lab agent's moves as an MCP server of the learn service (design note 160 §5 and "How
stage C is built": B160.50, B160.51, B160.58).

`/mcp/lab` is stateless and answers JSON, behind the door the workshop has
(`shell.workshop_server.Door`): the harness's credential, and at the gateway's address
nothing but `/mcp/...` and `/healthz`. It lists a tool a move and `state`. Every tool takes
`session`, the id of an open session (`shell.lab_sessions`), then the move's arguments and
`reason`. Calling a move's tool proposes it: the answer is the check's, as structured
content, and nothing is made. A session that is not open is a tool error.
"""

import json
from typing import Any

import anyio
import mcp_types as types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings

from habitat_learn import __version__
from habitat_learn.core.lab_agent import (
    ARGUMENTS,
    DESCRIPTIONS,
    PROPOSES,
    REASON,
    STATE,
    TOOLS,
)
from habitat_learn.shell.lab_sessions import SessionRefusedError, Sessions
from habitat_learn.shell.workshop_server import MCP_PATH, log

LAB_PATH = f"{MCP_PATH}/lab"
SESSION = {
    "type": "string",
    "description": "The session of this run. The runner sets it; an agent's code never does.",
}
WHY = {"type": "string", "description": "Why this move now, in a sentence or two."}


def described(tool: str) -> str:
    """A tool's description: what its move does, and that calling it proposes."""
    return DESCRIPTIONS[tool] + ("" if tool == STATE else PROPOSES)


def properties(tool: str) -> dict[str, Any]:
    """A tool's arguments beside `session`: the move's own, then `reason`."""
    return {**ARGUMENTS[tool], **({} if tool == STATE else {REASON: WHY})}


def listed() -> list[types.Tool]:
    """The lab server's tools as it lists them: `session` first, then the tool's own."""
    return [
        types.Tool(
            name=name,
            description=described(name),
            input_schema={
                "type": "object",
                "properties": {"session": SESSION, **properties(name)},
                "required": ["session", *([] if name == STATE else [REASON])],
            },
        )
        for name in TOOLS
    ]


def lab_server(sessions: Sessions) -> Server[Any]:
    """The MCP server over the open sessions."""
    tools = listed()

    async def list_tools(
        _ctx: ServerRequestContext[Any, Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def call_tool(
        _ctx: ServerRequestContext[Any, Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        arguments: dict[str, Any] = dict(params.arguments or {})
        session = arguments.pop("session", None)

        def call() -> Any:
            return sessions.call(session, params.name, arguments)

        try:
            found = await anyio.to_thread.run_sync(call)
        except SessionRefusedError as refused:
            log.info("lab.%s refused: %s", params.name, refused)
            return types.CallToolResult(
                content=[types.TextContent(text=f"Error: {refused}")], is_error=True
            )
        return types.CallToolResult(
            content=[types.TextContent(text=json.dumps(found))], structured_content=found
        )

    return Server(
        "habitat-lab",
        version=__version__,
        instructions="The lab agent's moves: a tool a move, which proposes it and makes "
        "nothing, and the loop's state. Every tool takes the session of its run.",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def lab_manager(sessions: Sessions) -> StreamableHTTPSessionManager:
    return StreamableHTTPSessionManager(
        app=lab_server(sessions),
        json_response=True,
        stateless=True,
        # Not browser-facing: its caller is the gateway, whose Host is not localhost.
        security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
