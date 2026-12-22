"""The episode's two edges: the env runtime's session API and the department's MCP tools.

`Desk` and `Tools` are ports; `HttpDesk` and `McpTools` are the adapters the worker uses,
and tests pass in-memory fakes.
"""

from typing import Protocol

import httpx
import mcp_types as types
from habitat_core.domain import ToolResult, Turn, Value
from habitat_core.episodes import Termination
from mcp import Client
from pydantic import JsonValue

SESSION_META = "habitat/session"


class Exchange(Value):
    """The env runtime's answer to the agent: new turns, and whether the session ended."""

    turns: tuple[Turn, ...]
    ended: bool
    termination: Termination | None = None


class Desk(Protocol):
    async def say(self, content: str) -> Exchange: ...
    async def listen(self, after: int) -> Exchange: ...


class Tools(Protocol):
    async def call(
        self, call_id: str, name: str, arguments: dict[str, JsonValue]
    ) -> ToolResult: ...


class HttpDesk:
    def __init__(self, client: httpx.AsyncClient, env_url: str, session_id: str) -> None:
        self._client = client
        self._base = f"{env_url.rstrip('/')}/sessions/{session_id}"

    async def say(self, content: str) -> Exchange:
        response = await self._client.post(f"{self._base}/say", json={"content": content})
        response.raise_for_status()
        return Exchange.model_validate(response.json())

    async def listen(self, after: int) -> Exchange:
        response = await self._client.post(f"{self._base}/listen", params={"after": after})
        response.raise_for_status()
        return Exchange.model_validate(response.json())


def _text(result: types.CallToolResult) -> str:
    return "\n".join(block.text for block in result.content if isinstance(block, types.TextContent))


class McpTools:
    """Calls one department's tools over MCP, naming the session in `_meta`.

    Through agentgateway, tools are federated under the department's target name
    (`retail_get_order_details`); `prefix` maps the names the agent sees to those.
    """

    def __init__(self, client: Client, session_id: str, prefix: str = "") -> None:
        self._client = client
        self._session = session_id
        self._prefix = prefix

    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        result = await self._client.call_tool(
            f"{self._prefix}{name}",
            dict(arguments),
            meta={SESSION_META: self._session},  # type: ignore[typeddict-item]
        )
        return ToolResult(call_id=call_id, content=_text(result), error=result.is_error)
