"""The workshop as an MCP server of the learn service, and who may reach it (design note 160
§4 and "How stage B is built", decisions 3 and 4: B160.31 to B160.34).

`/mcp/workshop` is stateless and answers JSON. Every tool takes `bench`, the id of an open
bench (`shell.benches`), and the rest of its arguments as the function takes them; its answer
is the function's value as structured content, and a refusal is a tool error with its reason.

Two locks, both in `Door`:

- The credential. Started with the harness's credential, the service answers a request under
  `/mcp` only when it carries that credential in the gateway's header, and any other with 403
  before it reaches the server. Started with none, it answers every caller and says so once:
  a service run alone, never the stack's.
- The address. Told its address on the network it shares with the gateway
  (`HABITAT_HARNESS_HOST`), the service answers a request that arrived there for `/mcp/...`
  and `/healthz` and with 404 for every other path: the gateway cannot start an agent or a
  round. The address is the connection's own, read from the socket, never from a header.
"""

import hmac
import json
import logging
from typing import Any

import anyio
import mcp_types as types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from habitat_learn import __version__
from habitat_learn.shell.benches import ARGUMENTS, TOOLS, Benches, BenchRefusedError, descriptions

log = logging.getLogger("habitat.learn")
MCP_PATH = "/mcp"
WORKSHOP_PATH = f"{MCP_PATH}/workshop"
HEALTH_PATH = "/healthz"
# The header the gateway's credential arrives in (notes 076 and 160), as the dataset servers'.
GATEWAY_HEADER = "habitat-gateway"
TOKEN_FILE_ENV = "HABITAT_GATEWAY_TOKEN_FILE"
HARNESS_HOST_ENV = "HABITAT_HARNESS_HOST"
NOT_LOCKED = (
    "habitat-learn's MCP servers (the workshop, the lab server) are not locked: no gateway "
    "credential was given, so each answers every caller (the stack's service is started "
    "with one)"
)
BENCH = {
    "type": "string",
    "description": "The bench of this run. The runner sets it; an agent's code never does.",
}


def listed() -> list[types.Tool]:
    """The workshop's tools as the server lists them: `bench` first, then the tool's own."""
    said = descriptions()
    return [
        types.Tool(
            name=name,
            description=said[name],
            input_schema={
                "type": "object",
                "properties": {"bench": BENCH, **ARGUMENTS[name]},
                "required": ["bench", *ARGUMENTS[name]],
            },
        )
        for name in TOOLS
    ]


def workshop_server(benches: Benches) -> Server[Any]:
    """The MCP server over the open benches."""
    tools = listed()

    async def list_tools(
        _ctx: ServerRequestContext[Any, Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools)

    async def call_tool(
        _ctx: ServerRequestContext[Any, Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        arguments: dict[str, Any] = dict(params.arguments or {})
        bench = arguments.pop("bench", None)

        def call() -> Any:
            return benches.call(bench, params.name, arguments)

        try:
            # A learner runs for minutes inside one call: in a worker thread, off the loop.
            found = await anyio.to_thread.run_sync(call)
        except BenchRefusedError as refused:
            log.info("workshop.%s refused: %s", params.name, refused)
            return types.CallToolResult(
                content=[types.TextContent(text=f"Error: {refused}")], is_error=True
            )
        return types.CallToolResult(
            content=[types.TextContent(text=json.dumps(found))], structured_content=found
        )

    return Server(
        "habitat-workshop",
        version=__version__,
        instructions="The performance agent's bench: an agent's configuration, the layers' "
        "learners and the checks of a change set. Every tool takes the bench of its run.",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def workshop_manager(benches: Benches) -> StreamableHTTPSessionManager:
    return StreamableHTTPSessionManager(
        app=workshop_server(benches),
        json_response=True,
        stateless=True,
        # Not browser-facing: its caller is the gateway, whose Host is not localhost.
        security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


def _under_mcp(path: str) -> bool:
    return path == MCP_PATH or path.startswith(f"{MCP_PATH}/")


class Door:
    """B160.33 and B160.34: who is answered what. `token` is the harness's credential (none:
    the workshop answers every caller); `harness_host` the service's address on the network
    it shares with the gateway (none: every address serves every path)."""

    def __init__(self, app: ASGIApp, token: str | None, harness_host: str | None) -> None:
        self.app = app
        self.token = token.encode("utf-8") if token else None
        self.harness_host = harness_host or None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path", ""))
        if _under_mcp(path):
            if self.token is not None and not self._trusted(scope):
                refused = JSONResponse(
                    {"error": "this server answers the gateway alone"}, status_code=403
                )
                await refused(scope, receive, send)
                return
        elif self._at_the_gateways(scope) and path != HEALTH_PATH:
            await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _trusted(self, scope: Scope) -> bool:
        assert self.token is not None
        headers: list[tuple[bytes, bytes]] = list(scope.get("headers") or ())
        wanted = GATEWAY_HEADER.encode("ascii")
        given = next((value for name, value in headers if name.lower() == wanted), b"")
        return hmac.compare_digest(given, self.token)

    def _at_the_gateways(self, scope: Scope) -> bool:
        """Whether the request arrived at the address the gateway reaches."""
        server = scope.get("server")
        return self.harness_host is not None and bool(server) and server[0] == self.harness_host
