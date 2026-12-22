"""The pack's MCP server, called in process.

Each call builds the server over a private in-memory copy of the state and talks to it
through an in-process MCP client, on a private event loop in a short-lived worker thread.
That works whether or not the caller's thread already runs an event loop, and keeps the
SQLite connection on the one thread that opened it.
"""

import asyncio
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent, Tool
from pydantic import JsonValue

from habitat_pack_library import store
from habitat_pack_library.core.schema import encode
from habitat_pack_library.server import build_server


@dataclass(frozen=True, slots=True)
class Outcome:
    """A tool's text and error flag, and the state's content after the call."""

    text: str
    error: bool
    content: str


def isolated[T](work: Callable[[], T]) -> T:
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="habitat-library") as pool:
        return pool.submit(work).result()


def text_of(result: CallToolResult) -> str:
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


async def _call(server: MCPServer, name: str, arguments: dict[str, JsonValue]) -> CallToolResult:
    async with Client(server) as client:
        return await client.call_tool(name, arguments)


async def _list(server: MCPServer) -> tuple[Tool, ...]:
    async with Client(server) as client:
        return tuple((await client.list_tools()).tools)


def call_tool(content: str, name: str, arguments: Mapping[str, JsonValue]) -> Outcome:
    def work() -> Outcome:
        connection = store.memory(content)
        try:
            result = asyncio.run(_call(build_server(connection), name, dict(arguments)))
            return Outcome(text_of(result), bool(result.is_error), store.dump(connection))
        finally:
            connection.close()

    return isolated(work)


def list_tools() -> tuple[Tool, ...]:
    def work() -> tuple[Tool, ...]:
        connection = store.memory(encode({}))
        try:
            return asyncio.run(_list(build_server(connection)))
        finally:
            connection.close()

    return isolated(work)
