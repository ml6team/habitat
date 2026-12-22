"""Step definitions for features/session_binding.feature (design note 076). Offline.

Every step of a scenario runs on one event loop, because a session's condition variable
binds to the loop that first uses it. The HTTP scenario drives the app through its own
test client, on the client's loop.
"""

import asyncio
import json
from collections.abc import Coroutine, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import ToolResult
from hypothesis import given as hypothesis_given
from hypothesis import settings
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.api import create_app
from habitat_env.core.binding import Caller, admit_caller, caller_of
from habitat_env.shell.config import load_runtime
from habitat_env.shell.mcp import SESSION_META
from habitat_env.shell.runtime import ForbiddenError, Runtime, SessionRequest

from .memory_pack import module
from .memory_workspace import make_workspace

scenarios("session_binding.feature")

TOKEN = "gateway-credential-for-tests"
AGENT_HEADER = "habitat-agent"
GATEWAY_HEADER = "habitat-gateway"


class Ctx:
    def __init__(self, root: Path, loop: asyncio.AbstractEventLoop) -> None:
        self.root = root
        self.loop = loop
        self.runtime = runtime_of(root, TOKEN)
        self.session_id = ""
        self.other_session = ""
        self.before: tuple[str, int] = ("", 0)
        self.result: ToolResult | None = None
        self.error: Exception | None = None
        self.answers: list[dict[str, Any]] = []

    def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        return self.loop.run_until_complete(work)


def runtime_of(root: Path, token: str | None) -> Runtime:
    runtime = load_runtime(
        root, sealed_token=None, importer=lambda _: module(), gateway_token=token
    )
    assert isinstance(runtime, Runtime), runtime
    return runtime


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[Ctx]:
    root = make_workspace(tmp_path / "workspace")
    loop = asyncio.new_event_loop()
    yield Ctx(root, loop)
    loop.close()


def opened(ctx: Ctx, task: str, agent: str | None) -> str:
    request = SessionRequest(department="shop", task_id=task, counterpart="none", agent=agent)
    return ctx.run(ctx.runtime.open(request, token=None)).session_id


def state(ctx: Ctx) -> tuple[str, int]:
    live = ctx.runtime.live(ctx.session_id)
    return live.session.digest, len(live.session.calls)


def call(ctx: Ctx, session: str, tool: str, caller: Caller) -> None:
    ctx.before = state(ctx)
    ctx.result = None
    ctx.error = None
    try:
        ctx.result = ctx.run(
            ctx.runtime.call_tool(session, "shop", tool, {"order": "o1"}, caller=caller)
        )
    except ForbiddenError as error:
        ctx.error = error


def attested(agent: str) -> Caller:
    found = caller_of({AGENT_HEADER: f"agent.{agent}", GATEWAY_HEADER: TOKEN}, TOKEN)
    assert isinstance(found, Caller), found
    return found


@given("a runtime that holds the gateway's credential")
def holds_credential(ctx: Ctx) -> None:
    assert ctx.runtime.gateway_token == TOKEN


@given(parsers.parse('a session on "shop" task "{task}" opened for agent "{agent}"'))
def session_for(ctx: Ctx, task: str, agent: str) -> None:
    ctx.session_id = opened(ctx, task, agent)


@given(parsers.parse('a session on "shop" task "{task}" opened for nobody'))
def session_for_nobody(ctx: Ctx, task: str) -> None:
    ctx.other_session = opened(ctx, task, None)


@given("a runtime without the gateway's credential")
def no_credential(ctx: Ctx) -> None:
    ctx.runtime = runtime_of(ctx.root, None)


@when(
    parsers.parse(
        'a call to "{tool}" naming the session arrives through the gateway as agent "{agent}"'
    )
)
def through_gateway(ctx: Ctx, tool: str, agent: str) -> None:
    call(ctx, ctx.session_id, tool, attested(agent))


@when(
    parsers.parse('a call to "{tool}" naming the session arrives without the gateway\'s credential')
)
def straight(ctx: Ctx, tool: str) -> None:
    found = caller_of({AGENT_HEADER: "agent.ana"}, TOKEN)
    assert isinstance(found, Caller)
    call(ctx, ctx.session_id, tool, found)


@when(
    parsers.parse(
        'a call to "{tool}" naming the session arrives with a wrong credential as agent "{agent}"'
    )
)
def forged(ctx: Ctx, tool: str, agent: str) -> None:
    found = caller_of({AGENT_HEADER: f"agent.{agent}", GATEWAY_HEADER: "guessed"}, TOKEN)
    ctx.before = state(ctx)
    assert not isinstance(found, Caller)
    ctx.error = ForbiddenError(found.reason)


@when(
    parsers.parse(
        'a call to "{tool}" naming that session arrives through the gateway as agent "{agent}"'
    )
)
def into_unbound(ctx: Ctx, tool: str, agent: str) -> None:
    ctx.error = None
    try:
        ctx.run(
            ctx.runtime.call_tool(
                ctx.other_session, "shop", tool, {"order": "o1"}, caller=attested(agent)
            )
        )
    except ForbiddenError as error:
        ctx.error = error


@when(parsers.parse('a session on "shop" task "{task}" is opened for agent "{agent}" on it'))
def open_unbindable(ctx: Ctx, task: str, agent: str) -> None:
    try:
        opened(ctx, task, agent)
    except ForbiddenError as error:
        ctx.error = error


def mcp_post(client: TestClient, session: str, headers: dict[str, str]) -> dict[str, Any]:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "look", "arguments": {"order": "o1"}, "_meta": {SESSION_META: session}},
    }
    response = client.post(
        "/mcp/shop",
        json=body,
        headers={
            "accept": "application/json, text/event-stream",
            "mcp-protocol-version": "2025-06-18",
            **headers,
        },
    )
    assert response.status_code == 200, response.text
    return json.loads(response.text)["result"]


@when("the bound agent's call arrives over HTTP with the gateway's headers")
def over_http(ctx: Ctx) -> None:
    runtime = runtime_of(ctx.root, TOKEN)
    with TestClient(create_app(runtime)) as client:
        opened_ = client.post(
            "/sessions",
            json={"department": "shop", "task_id": "t1", "counterpart": "none", "agent": "ana"},
        )
        assert opened_.status_code == 201, opened_.text
        session = opened_.json()["session_id"]
        for agent in ("ana", "bo"):
            headers = {AGENT_HEADER: f"agent.{agent}", GATEWAY_HEADER: TOKEN}
            ctx.answers.append(mcp_post(client, session, headers))


@when("another agent's call arrives over HTTP with the gateway's headers")
def second_over_http(ctx: Ctx) -> None:
    assert len(ctx.answers) == 2


@then(parsers.parse('the call is refused: "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert isinstance(ctx.error, ForbiddenError), ctx.result
    assert text in str(ctx.error)


@then("the session's state and log are unchanged")
def unchanged(ctx: Ctx) -> None:
    assert state(ctx) == ctx.before


@then("opening is refused as forbidden")
def open_refused(ctx: Ctx) -> None:
    assert isinstance(ctx.error, ForbiddenError)
    assert "credential" in str(ctx.error)


@then("the call reaches the tools and is logged")
def reached(ctx: Ctx) -> None:
    assert ctx.error is None
    assert ctx.result is not None
    assert ctx.result.content == "cancelled"
    assert state(ctx)[1] == ctx.before[1] + 1


@then("the first reaches the tools and the second is refused")
def first_only(ctx: Ctx) -> None:
    first, second = ctx.answers
    assert not first.get("isError", False)
    assert first["content"][0]["text"] == "pending"
    assert second["isError"] is True
    assert "belongs to another agent" in second["content"][0]["text"]


AGENTS = st.sampled_from((None, "ana", "bo"))


@then(
    "for any binding and caller, a call is admitted only when both are unbound and "
    "unattested, or both name the same agent"
)
def law() -> None:
    @settings(max_examples=50, deadline=None)
    @hypothesis_given(bound=AGENTS, agent=AGENTS, with_token=st.booleans())
    def check(bound: str | None, agent: str | None, with_token: bool) -> None:
        headers = {AGENT_HEADER: f"agent.{agent}"} if agent is not None else {}
        if with_token:
            headers[GATEWAY_HEADER] = TOKEN
        caller = caller_of(headers, TOKEN)
        assert isinstance(caller, Caller)
        admitted = admit_caller(bound, caller) is None
        same = caller.attested and bound is not None and caller.agent == f"agent.{bound}"
        assert admitted == ((bound is None and not caller.attested) or same)

    check()
