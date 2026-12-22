"""Step definitions for features/gateway_alone.feature (design note 160 §3, B160.4): the
servers over HTTP with no database behind them. A call that reached a tool would fail on the
database; a refused one never gets that far, which the recorded calls show."""

import logging
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when
from starlette.testclient import TestClient

from habitat_dataset import __main__ as cli
from habitat_dataset.core.memory import LAB_READING, READING, WRITING
from habitat_dataset.core.tools import SERVERS
from habitat_dataset.shell import server as served
from habitat_dataset.shell.db import Database, Refusal
from habitat_dataset.shell.memory import Memory
from habitat_dataset.shell.server import GATEWAY_HEADER, create_app, create_memory_app

scenarios("gateway_alone.feature")

HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
    "mcp-protocol-version": "2025-06-18",
}
NOWHERE = Database("postgresql://nobody@127.0.0.1:1/none")
TOKEN = "the-gateways-credential-for-this-test"
OTHER = "another-credential-of-the-same-length"
MEMORY_TOOLS = {"/mcp": READING, "/mcp/tracker": WRITING, "/mcp/lab": LAB_READING}


class Ctx:
    def __init__(self) -> None:
        self.server = ""
        self.client: TestClient | None = None
        self.answers: list[Any] = []
        self.path = ""
        # Every tool call and listing that reached a server of the application.
        self.reached: list[str] = []
        self.token_file: Path | None = None


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Ctx:
    found = Ctx()
    real = served.tool_server

    def recording(name: str, tools: Any, answer: Any, instructions: str) -> Any:
        def noted(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
            found.reached.append(f"call {name}.{tool}")
            raise Refusal("no database is behind this test's server")

        return real(name, tools, noted, instructions)

    monkeypatch.setattr(served, "tool_server", recording)
    return found


def start(ctx: Ctx, name: str, token: str | None) -> None:
    ctx.server = name
    app = (
        create_memory_app(Memory(NOWHERE, lambda: None, "tracker"), token)  # type: ignore[arg-type,return-value]
        if name == "memory"
        else create_app(name, NOWHERE, token)
    )
    ctx.client = TestClient(app)
    ctx.client.__enter__()


@pytest.fixture(autouse=True)
def _closed(ctx: Ctx) -> Any:
    yield
    if ctx.client is not None:
        ctx.client.__exit__(None, None, None)


def credential(named: str) -> dict[str, str]:
    return {
        "no credential": {},
        "another credential": {GATEWAY_HEADER: OTHER},
        "the credential in another header": {"authorization": f"Bearer {TOKEN}"},
        "a prefix of the credential": {GATEWAY_HEADER: TOKEN[:-1]},
        "the gateway's credential": {GATEWAY_HEADER: TOKEN},
    }[named]


def rpc(ctx: Ctx, path: str, method: str, params: dict[str, Any], extra: dict[str, str]) -> Any:
    assert ctx.client is not None
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return ctx.client.post(path, json=body, headers={**HEADERS, **extra})


@given(parsers.parse('the "{name}" server started with the gateway\'s credential'))
def started_locked(ctx: Ctx, name: str) -> None:
    start(ctx, name, TOKEN)


@given(parsers.parse('the "{name}" server started with no credential'))
def started_open(ctx: Ctx, name: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="habitat.dataset")
    start(ctx, name, None)


@when(
    parsers.parse(
        'a caller lists the tools and calls "{tool}" at "{path}" with {named}',
    )
)
def refused_caller(ctx: Ctx, tool: str, path: str, named: str) -> None:
    extra = credential(named)
    ctx.answers = [
        rpc(ctx, path, "tools/list", {}, extra),
        rpc(ctx, path, "tools/call", {"name": tool, "arguments": {}}, extra),
    ]


@then("both are answered 403")
def both_403(ctx: Ctx) -> None:
    assert [a.status_code for a in ctx.answers] == [403, 403]


@then("no tool is listed and none is called")
def nothing_reached(ctx: Ctx) -> None:
    every = {t.name for tools in SERVERS.values() for t in tools} | {t.name for t in WRITING}
    for answer in ctx.answers:
        assert "result" not in answer.json()
        assert "tools" not in answer.text
        assert not any(f'"{name}"' in answer.text for name in every)
    assert ctx.reached == []


@when(parsers.parse('a caller lists the tools at "{path}" with the gateway\'s credential'))
def allowed_caller(ctx: Ctx, path: str) -> None:
    ctx.path = path
    ctx.answers = [rpc(ctx, path, "tools/list", {}, credential("the gateway's credential"))]


@then("the listing is answered 200 with the tools of that address")
def listed(ctx: Ctx) -> None:
    (answer,) = ctx.answers
    assert answer.status_code == 200, answer.text
    wanted = MEMORY_TOOLS[ctx.path] if ctx.server == "memory" else SERVERS[ctx.server]
    assert [t["name"] for t in answer.json()["result"]["tools"]] == [t.name for t in wanted]


@when(parsers.parse('a caller asks for "/healthz" with no credential'))
def health(ctx: Ctx) -> None:
    assert ctx.client is not None
    ctx.answers = [ctx.client.get("/healthz")]


@then("it is answered 200 with the server's name")
def healthy(ctx: Ctx) -> None:
    (answer,) = ctx.answers
    assert answer.status_code == 200
    assert answer.json()["name"] == f"habitat-{ctx.server}"


@when('a caller lists the tools at "/mcp" with no credential, twice')
def twice(ctx: Ctx) -> None:
    ctx.answers = [rpc(ctx, "/mcp", "tools/list", {}, {}) for _ in range(2)]


@then("both listings are answered 200")
def both_200(ctx: Ctx) -> None:
    assert [a.status_code for a in ctx.answers] == [200, 200]
    assert all(a.json()["result"]["tools"] for a in ctx.answers)


@then("its log says once that it is not locked")
def said_once(ctx: Ctx, caplog: pytest.LogCaptureFixture) -> None:
    said = [r.getMessage() for r in caplog.records if "not locked" in r.getMessage()]
    assert said == [
        f"habitat-{ctx.server} is not locked: no gateway credential was given, so it answers "
        "every caller (a server of the stack is started with one)"
    ]


@given("a file holding the gateway's credential")
def token_file(ctx: Ctx, tmp_path: Path) -> None:
    ctx.token_file = tmp_path / "gateway-token"
    ctx.token_file.write_text(f"{TOKEN}\n", encoding="utf-8")


@then(
    parsers.parse('the serve command reads the credential from the file "{variable}" names'),
)
def reads_file(ctx: Ctx, variable: str) -> None:
    assert variable == cli.GATEWAY_TOKEN_FILE_ENV
    assert cli._gateway_token({variable: str(ctx.token_file)}) == TOKEN  # pyright: ignore[reportPrivateUsage]


@then("with no such variable it reads none")
def reads_none() -> None:
    assert cli._gateway_token({}) is None  # pyright: ignore[reportPrivateUsage]
    assert cli._gateway_token({cli.GATEWAY_TOKEN_FILE_ENV: " "}) is None  # pyright: ignore[reportPrivateUsage]


@then("a file that is missing or empty is refused before the server starts")
def refused_file(
    ctx: Ctx, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import uvicorn

    def never(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the server was started")

    monkeypatch.setattr(uvicorn, "run", never)
    empty = tmp_path / "empty"
    empty.write_text("\n", encoding="utf-8")
    for path, said in ((tmp_path / "missing", "cannot be read"), (empty, "an empty file")):
        environ = {
            "HABITAT_DATABASE_URL": NOWHERE.url,
            cli.GATEWAY_TOKEN_FILE_ENV: str(path),
        }
        assert cli.main(["serve", "traces"], environ=environ) == 2
        assert said in capsys.readouterr().err
