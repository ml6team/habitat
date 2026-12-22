"""The servers over the protocol (design note 159 §4): each lists its own tools over HTTP,
with no database behind it, and a refusal is a tool error. Offline."""

from typing import Any

import pytest
from starlette.testclient import TestClient

from habitat_dataset.__main__ import main
from habitat_dataset.core.tools import SERVERS
from habitat_dataset.shell.db import Database
from habitat_dataset.shell.server import create_app

HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
    "mcp-protocol-version": "2025-06-18",
}
NOWHERE = Database("postgresql://nobody@127.0.0.1:1/none")


def _rpc(client: TestClient, method: str, params: dict[str, Any]) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = client.post("/mcp", json=body, headers=HEADERS)
    assert response.status_code == 200, response.text
    return response.json()["result"]


@pytest.mark.parametrize("name", sorted(SERVERS))
def test_a_server_lists_its_tools_and_none_takes_a_scope(name: str) -> None:
    with TestClient(create_app(name, NOWHERE)) as client:
        assert client.get("/healthz").json()["name"] == f"habitat-{name}"
        tools = _rpc(client, "tools/list", {})["tools"]
    assert [t["name"] for t in tools] == [t.name for t in SERVERS[name]]
    for tool in tools:
        assert not {"workspace", "environment"} & set(tool["inputSchema"]["properties"])


def test_a_refusal_is_a_tool_error() -> None:
    with TestClient(create_app("traces", NOWHERE)) as client:
        refused = _rpc(
            client, "tools/call", {"name": "query", "arguments": {"sql": "DELETE FROM cases"}}
        )
        scoped = _rpc(
            client,
            "tools/call",
            {"name": "list", "arguments": {"where": {}, "environment": "another"}},
        )
    assert refused["isError"] is True
    assert "one SELECT" in refused["content"][0]["text"]
    assert scoped["isError"] is True
    assert "takes no argument 'environment'" in scoped["content"][0]["text"]


def test_a_server_needs_its_one_address(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["serve", "traces"], environ={}) == 2
    assert "HABITAT_DATABASE_URL is not set" in capsys.readouterr().err
