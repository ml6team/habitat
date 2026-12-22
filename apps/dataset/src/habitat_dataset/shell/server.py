"""The servers over MCP (design note 159 §4), each one process on one database address.

- The three reading servers, `interactions`, `traces` and `metrics`: the tools are
  `core.tools`' and their answers `shell.reading`'s.
- The `memory` server (B159.57, B159.71, B159.86), at the tracker's address: `read` alone at
  the reading address `/mcp`, which does not serve the `lab_agent` bank; all five tools at
  the writing address `/mcp/<writer>` (`/mcp/tracker`), which only the tracker is given; and
  `read` alone for every bank at `/mcp/lab`, which only the lab agent is given.

A refusal is a tool error with its reason.

Behind the gateway (design note 160 §3, B160.4): an application given the gateway's credential
answers an MCP request only when it carries that credential in the gateway's header, and any
other with 403 before the request reaches a server. `/healthz` stays open. Given none, it
answers every caller and says so once in its log: a server run alone, never the stack's.
"""

import contextlib
import hmac
import logging
from collections.abc import AsyncGenerator, Callable, Sequence
from typing import Any

import anyio
import mcp_types as types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp, StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from habitat_dataset import __version__
from habitat_dataset.core.memory import (
    BANKS,
    LAB,
    LAB_READING,
    READING,
    SHARED_BANKS,
    WRITING,
)
from habitat_dataset.core.tools import SERVERS, Tool
from habitat_dataset.shell.db import Database, Refusal, plain, text
from habitat_dataset.shell.memory import Memory, answer
from habitat_dataset.shell.reading import HANDLERS

log = logging.getLogger("habitat.dataset")
Answer = Callable[[str, dict[str, Any]], dict[str, Any]]
READING_PATH = "/mcp"
# The third address's path: the lab agent's (B159.86).
LAB_PATH = f"{READING_PATH}/{LAB}"
# The header the gateway's credential arrives in (notes 076 and 160), as the env runtime's.
GATEWAY_HEADER = "habitat-gateway"
NOT_LOCKED = (
    "habitat-%s is not locked: no gateway credential was given, so it answers every caller "
    "(a server of the stack is started with one)"
)


class GatewayAlone:
    """B160.4: every request under `/mcp` must carry the gateway's credential in the
    gateway's header; without it, or with another value, the answer is 403 and the request
    reaches no server, so no tool is listed and none is called."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.token = token.encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = str(scope.get("path", ""))
        guarded = scope["type"] == "http" and (
            path == READING_PATH or path.startswith(f"{READING_PATH}/")
        )
        if not guarded:
            await self.app(scope, receive, send)
            return
        headers: list[tuple[bytes, bytes]] = list(scope.get("headers") or ())
        wanted = GATEWAY_HEADER.encode("ascii")
        given = next((value for name, value in headers if name.lower() == wanted), b"")
        if hmac.compare_digest(given, self.token):
            await self.app(scope, receive, send)
            return
        refused = JSONResponse({"error": "this server answers the gateway alone"}, status_code=403)
        await refused(scope, receive, send)


def locked(app: Starlette, name: str, gateway_token: str | None) -> Starlette:
    """The application behind the gateway's credential; with none, as it is, said once."""
    if gateway_token:
        app.add_middleware(GatewayAlone, token=gateway_token)
    else:
        log.warning(NOT_LOCKED, name)
    return app


def call(database: Database, server: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """One tool's answer, as JSON holds it; `Refusal` when the tool is unknown or the request
    is refused."""
    handler = HANDLERS[server].get(tool)
    if handler is None:
        raise Refusal(f"{server} has no tool {tool!r}: its tools are {', '.join(HANDLERS[server])}")
    return plain(handler(database, arguments))


def tool_server(name: str, tools: Sequence[Tool], answer: Answer, instructions: str) -> Server[Any]:
    """An MCP server offering the tools, each answered by `answer`; a refusal is a tool
    error with its reason."""

    async def list_tools(
        _ctx: ServerRequestContext[Any, Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(name=t.name, description=t.description, input_schema=dict(t.arguments))
                for t in tools
            ]
        )

    async def call_tool(
        _ctx: ServerRequestContext[Any, Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        arguments: dict[str, Any] = dict(params.arguments or {})
        try:
            found = plain(await anyio.to_thread.run_sync(answer, params.name, arguments))
        except Refusal as refusal:
            log.info("%s.%s refused: %s", name, params.name, refusal)
            return types.CallToolResult(
                content=[types.TextContent(text=f"Error: {refusal}")], is_error=True
            )
        return types.CallToolResult(content=[types.TextContent(text=text(found))])

    return Server(
        f"habitat-{name}",
        version=__version__,
        instructions=instructions,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def reading_server(name: str, database: Database) -> Server[Any]:
    """The MCP server of one of the three names, over one address."""
    return tool_server(
        name,
        SERVERS[name],
        lambda tool, arguments: call(database, name, tool, arguments),
        f"The {name} of one environment's record, read-only. The environment is the "
        "server's: no tool takes one.",
    )


def create_app(name: str, database: Database, gateway_token: str | None = None) -> Starlette:
    """The server's HTTP application: `/mcp` and `/healthz`. `gateway_token` is the gateway's
    credential, without which `/mcp` answers no one (B160.4); none: every caller."""

    async def healthz(_request: Request) -> JSONResponse:
        return JSONResponse({"name": f"habitat-{name}", "version": __version__})

    # Not browser-facing: its callers are the gateway and the learner, so DNS-rebinding
    # protection would only block the gateway's Host (as in the env runtime).
    app = reading_server(name, database).streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        custom_starlette_routes=[Route("/healthz", healthz)],
    )
    return locked(app, name, gateway_token)


def writing_path(writer: str) -> str:
    """The writing address's path: the reading path, then who it is given to."""
    return f"{READING_PATH}/{writer}"


def create_memory_app(memory: Memory, gateway_token: str | None = None) -> Starlette:
    """The `memory` server's HTTP application: `/mcp` (read alone, of the banks every agent
    reads), `/mcp/<writer>` (all five tools), `/mcp/lab` (read alone, of every bank) and
    `/healthz`. Each address is an MCP server of its own, so a tool an address does not offer
    is neither listed nor callable there (B159.57), and a bank it does not serve is not read
    there (B159.86). `gateway_token` locks the three addresses as `create_app`'s does."""

    def served(
        address: str, tools: Sequence[Tool], does: str, banks: Sequence[str] = BANKS
    ) -> StreamableHTTPSessionManager:
        server = tool_server(
            "memory",
            tools,
            lambda tool, arguments: answer(memory, tools, address, tool, arguments, banks),
            f"The memory banks of one environment, {does}. The environment is the server's: "
            "no tool takes one.",
        )
        return StreamableHTTPSessionManager(
            app=server,
            json_response=True,
            stateless=True,
            # Not browser-facing, as the reading servers are not.
            security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )

    reading = served("reading", READING, "read-only", SHARED_BANKS)
    writing = served("writing", WRITING, f"read and written by the {memory.writer}")
    lab = served(LAB, LAB_READING, "read-only, with the lab agent's own bank")

    async def healthz(_request: Request) -> JSONResponse:
        return JSONResponse({"name": "habitat-memory", "version": __version__})

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncGenerator[None]:
        async with reading.run(), writing.run(), lab.run():
            yield

    app = Starlette(
        routes=[
            Route(READING_PATH, endpoint=StreamableHTTPASGIApp(reading)),
            Route(writing_path(memory.writer), endpoint=StreamableHTTPASGIApp(writing)),
            Route(LAB_PATH, endpoint=StreamableHTTPASGIApp(lab)),
            Route("/healthz", healthz),
        ],
        lifespan=lifespan,
    )
    return locked(app, "memory", gateway_token)
