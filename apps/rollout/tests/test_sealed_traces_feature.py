"""Step definitions for features/sealed_traces.feature (design notes 067 and 095). Offline: a
model server on 127.0.0.1 that answers one chat completion and records the request's headers,
and a department's MCP server on 127.0.0.1 that records every request's headers."""

import asyncio
import json
import threading
import time
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import mcp_types as types
import pytest
import uvicorn
from fastapi.testclient import TestClient
from habitat_core.domain import ModelEndpoint
from habitat_core.traces import SEALED_HEADER, sealed_endpoint
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server as ToolServer
from mcp.server.transport_security import TransportSecuritySettings
from pytest_bdd import given, parsers, scenarios, then, when
from starlette.types import Receive, Scope, Send

from habitat_rollout.api import EpisodeRequest, create_app, open_session
from habitat_rollout.shell.modules import language_model
from habitat_rollout.shell.ports import Desk, Tools

scenarios("sealed_traces.feature")

COMPLETION = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "created": 1,
    "model": "agent.ava.resolve",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "Hello."},
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
}


class Server:
    def __init__(self) -> None:
        self.headers: list[dict[str, str]] = []
        seen = self.headers

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                seen.append({k.lower(): v for k, v in self.headers.items()})
                length = int(self.headers.get("content-length", "0"))
                self.rfile.read(length)
                body = json.dumps(COMPLETION).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return None

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class Ctx:
    def __init__(self, server: Server) -> None:
        self.server = server
        self.endpoint: ModelEndpoint | None = None


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    server = Server()
    yield Ctx(server)
    server.close()


@given("a local model server that records request headers")
def local_server(ctx: Ctx) -> None:
    assert ctx.server.headers == []


def resolve_endpoint(ctx: Ctx) -> ModelEndpoint:
    return ModelEndpoint(
        role="agent.ava.resolve",
        model="openai/agent.ava.resolve",
        base_url=ctx.server.url,
        api_key="hab-test",
        params={"temperature": 0},
        governed=True,
    )


@given("a resolve endpoint on it that carries the sealed header")
def sealed(ctx: Ctx) -> None:
    ctx.endpoint = sealed_endpoint(resolve_endpoint(ctx))


@given("a resolve endpoint on it without the sealed header")
def plain(ctx: Ctx) -> None:
    ctx.endpoint = resolve_endpoint(ctx)


@when("the rollout's language model for that endpoint is called once")
def called(ctx: Ctx) -> None:
    assert ctx.endpoint is not None
    answers = language_model(ctx.endpoint)("Hi")
    assert answers


@then("the model server received the sealed header")
def received(ctx: Ctx) -> None:
    assert len(ctx.server.headers) == 1
    assert ctx.server.headers[0].get(SEALED_HEADER) == "true"


@then("the model server received no sealed header")
def received_none(ctx: Ctx) -> None:
    assert len(ctx.server.headers) == 1
    assert SEALED_HEADER not in ctx.server.headers[0]


# --- Design note 095: a sealed episode's tool calls carry the mark ----------------------------

TOOL_PATH = "/mcp/desk"
SCHEMA: dict[str, Any] = {"type": "object", "properties": {"query": {"type": "string"}}}


class McpServer:
    """A department's MCP server on 127.0.0.1 with one tool, keeping every HTTP request's
    headers."""

    def __init__(self) -> None:
        self.headers: list[dict[str, str]] = []
        seen = self.headers

        async def list_tools(
            ctx: ServerRequestContext[Any, Any], params: types.PaginatedRequestParams | None
        ) -> types.ListToolsResult:
            return types.ListToolsResult(
                tools=[types.Tool(name="find_member", description="Find.", input_schema=SCHEMA)]
            )

        async def call_tool(
            ctx: ServerRequestContext[Any, Any], params: types.CallToolRequestParams
        ) -> types.CallToolResult:
            return types.CallToolResult(content=[types.TextContent(text="M1005")])

        server: ToolServer[Any] = ToolServer(
            "test-desk", on_list_tools=list_tools, on_call_tool=call_tool
        )
        inner = server.streamable_http_app(
            streamable_http_path=TOOL_PATH,
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )

        async def recording(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http":
                seen.append({k.decode().lower(): v.decode() for k, v in scope["headers"]})
            await inner(scope, receive, send)

        self.server = uvicorn.Server(
            uvicorn.Config(recording, host="127.0.0.1", port=0, log_level="warning")
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert self.server.started, "the MCP server did not start"

    @property
    def url(self) -> str:
        port = self.server.servers[0].sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}{TOOL_PATH}"

    def close(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


class ToolCtx:
    def __init__(self) -> None:
        self.mcp: McpServer | None = None
        self.request: EpisodeRequest | None = None
        self.opened: list[EpisodeRequest] = []
        self.response: Any = None


@pytest.fixture
def tool_ctx() -> Iterator[ToolCtx]:
    found = ToolCtx()
    yield found
    if found.mcp is not None:
        found.mcp.close()


def episode_body(mcp_url: str, key: str | None) -> dict[str, Any]:
    return {
        "session_id": "s1",
        "env_url": "http://env.invalid",
        "mcp_url": mcp_url,
        "mcp_key": key,
        "agent": {"id": "ava", "name": "Ava", "role_card": "An agent.", "modules": ["resolve"]},
        "opening": {"policy": "Be kind.", "tools": [], "transcript": []},
        "models": {
            "resolve": {
                "role": "agent.ava.resolve",
                "model": "openai/agent.ava.resolve",
                "base_url": "http://gateway.invalid/v1",
                "governed": True,
            }
        },
    }


@given("the rollout's API with tools that record every episode they open")
def recording_api(tool_ctx: ToolCtx) -> None:
    assert tool_ctx.opened == []


@when(parsers.parse('an episode request arrives with the field "{field}"'))
def unknown_field(tool_ctx: ToolCtx, field: str) -> None:
    @asynccontextmanager
    async def opener(request: EpisodeRequest) -> AsyncGenerator[tuple[Desk, Tools]]:
        tool_ctx.opened.append(request)
        raise AssertionError("no episode may open")
        yield  # pragma: no cover

    body = {
        **episode_body("http://env.invalid/mcp/desk", "hab-tools"),
        "sealed": True,
        field: {SEALED_HEADER: "true"},
    }
    tool_ctx.response = TestClient(create_app(opener=opener)).post("/episodes", json=body)


@then("it is refused with 422")
def refused_422(tool_ctx: ToolCtx) -> None:
    assert tool_ctx.response.status_code == 422, tool_ctx.response.text


@then("no episode's tools were opened")
def none_opened(tool_ctx: ToolCtx) -> None:
    assert tool_ctx.opened == []


@given("a local MCP server that records request headers")
def mcp_server(tool_ctx: ToolCtx) -> None:
    tool_ctx.mcp = McpServer()


@given(parsers.parse('an episode request on it marked sealed, with the tool key "{key}"'))
def sealed_request(tool_ctx: ToolCtx, key: str) -> None:
    assert tool_ctx.mcp is not None
    tool_ctx.request = EpisodeRequest.model_validate(
        {**episode_body(tool_ctx.mcp.url, key), "sealed": True}
    )


@given(parsers.parse('an episode request on it not marked sealed, with the tool key "{key}"'))
def open_request(tool_ctx: ToolCtx, key: str) -> None:
    assert tool_ctx.mcp is not None
    tool_ctx.request = EpisodeRequest.model_validate(episode_body(tool_ctx.mcp.url, key))


@when("the rollout opens the episode's tools and calls one")
def calls_tool(tool_ctx: ToolCtx) -> None:
    request = tool_ctx.request
    assert request is not None

    async def call() -> str:
        async with open_session(request) as (_, tools):
            result = await tools.call("c0", "find_member", {"query": "M1005"})
            return result.content

    assert asyncio.run(call()) == "M1005"


def mcp_headers(tool_ctx: ToolCtx) -> list[dict[str, str]]:
    assert tool_ctx.mcp is not None
    found = [h for h in tool_ctx.mcp.headers if "content-type" in h or "accept" in h]
    assert found, "the rollout sent the MCP server nothing"
    return found


@then(parsers.parse('every MCP request carried the sealed header and the tool key "{key}"'))
def every_marked(tool_ctx: ToolCtx, key: str) -> None:
    for headers in mcp_headers(tool_ctx):
        assert headers.get(SEALED_HEADER) == "true", headers
        assert headers.get("authorization") == f"Bearer {key}", headers


@then("no MCP request carried the sealed header")
def none_marked(tool_ctx: ToolCtx) -> None:
    for headers in mcp_headers(tool_ctx):
        assert SEALED_HEADER not in headers, headers


@then(parsers.parse('every MCP request carried the tool key "{key}"'))
def every_keyed(tool_ctx: ToolCtx, key: str) -> None:
    for headers in mcp_headers(tool_ctx):
        assert headers.get("authorization") == f"Bearer {key}", headers
