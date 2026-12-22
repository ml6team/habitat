"""Step definitions for features/lab_server.feature (design note 160, stage C: B160.50 to
B160.61).

Offline. The `lab` server is the service's own, reached by an MCP client in the process or
over the service's application with no network. The gateway in front of it is the `docker`
feature's.
"""

import ast
import asyncio
import inspect
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.harness_asks import LabAnswer, LabAsk
from habitat_core.harness_loop import move_problem
from habitat_core.harness_records import LAB_MOVES
from mcp import Client
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.api import create_app
from habitat_learn.core import lab_agent as core
from habitat_learn.core.lab_agent import ACCEPTED, TOOLS, Proposal
from habitat_learn.shell import lab_sessions
from habitat_learn.shell.lab_server import lab_server
from habitat_learn.shell.lab_sessions import Sessions
from habitat_learn.shell.rounds import Rounds
from habitat_learn.shell.workshop_server import GATEWAY_HEADER

from .harness_agents import (
    CHANGE_SET,
    DIAGNOSE_FRAME,
    LAB_STATE,
    OTHER,
    PLAN_RECORD,
    RECORD,
    lab_ask,
)

scenarios("lab_server.feature")

TOKEN = "the-harness-credential-of-this-test"
HARNESS_HOST = "10.231.9.30"
HEADERS = {
    "content-type": "application/json",
    "accept": "application/json, text/event-stream",
    "mcp-protocol-version": "2025-06-18",
}
REASON = "The diagnosis selects the most failed cases and no precedent answers it."
UNKNOWN = "sha256:" + "f" * 64
ARGUMENTS: dict[str, dict[str, JsonValue]] = {
    "the change set of this loop": {"change_set": CHANGE_SET},
    "the diagnosis that has a plan": {"diagnoses": [OTHER]},
    "the diagnosis that can be planned for": {"diagnoses": [RECORD]},
    "a record the experiment has not": {"record": UNKNOWN},
    "one play": {"plays": 1},
    "a new strategy": {"text": "## lab\nDiagnose first.\n"},
    "a plan the experiment has not": {"plan": UNKNOWN},
    "a scope and a question": {"scope": "the agent ava", "question": "Why do refunds fail?"},
    "a reason alone": {},
}


@dataclass
class Ctx:
    sessions: Sessions = field(default_factory=Sessions)
    ask: LabAsk | None = None
    session: str = ""
    result: Any = None
    proposed: tuple[str, dict[str, JsonValue]] = ("", {})
    answers: list[Any] = field(default_factory=lambda: list[Any]())
    states: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())
    client: TestClient | None = None
    started: list[str] = field(default_factory=lambda: list[str]())


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    found = Ctx()
    yield found
    if found.client is not None:
        found.client.__exit__(None, None, None)


def tool(ctx: Ctx, name: str, arguments: dict[str, Any]) -> Any:
    """One call of the lab server's tool by an MCP client in the process."""

    async def call() -> Any:
        async with Client(lab_server(ctx.sessions)) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def said(result: Any) -> str:
    return "\n".join(block.text for block in result.content)


def answer(ctx: Ctx) -> str:
    assert not ctx.result.is_error, said(ctx.result)
    found = ctx.result.structured_content
    assert set(found) == {"answer"}
    return str(found["answer"])


def held(ctx: Ctx) -> Any:
    """What the open session's run proposed so far."""
    return ctx.sessions._open[ctx.session].held  # pyright: ignore[reportPrivateUsage]


# --- B160.50 -------------------------------------------------------------------------------------


@given("the lab server")
def the_server(ctx: Ctx) -> None:
    assert ctx.sessions.open_ids() == ()


@when(parsers.parse('"{name}" is called with a session that was never opened'))
def never_opened(ctx: Ctx, name: str) -> None:
    # Another session is open, so the refusal is this id's and not an empty server's.
    ctx.session = ctx.sessions.open(lab_ask(state=LAB_STATE))
    ctx.result = tool(ctx, name, {"session": "0" * 32, "diagnoses": [RECORD], "reason": REASON})


@when(parsers.parse('a session is opened and closed, and "{name}" is called with its id'))
def closed_session(ctx: Ctx, name: str) -> None:
    session = ctx.sessions.open(lab_ask(state=LAB_STATE))
    assert not tool(ctx, "state", {"session": session}).is_error
    ctx.sessions.close(session)
    ctx.result = tool(ctx, name, {"session": session})
    assert session not in said(ctx.result)


@when(parsers.parse('"{name}" is called with no session'))
def no_session(ctx: Ctx, name: str) -> None:
    ctx.result = tool(ctx, name, {"reason": REASON})


@when(parsers.parse('a session is opened and "{name}" is called with its id'))
def unknown_tool(ctx: Ctx, name: str) -> None:
    session = ctx.sessions.open(lab_ask(state=LAB_STATE))
    ctx.result = tool(ctx, name, {"session": session, "reason": REASON})


@then(parsers.parse('the call is a tool error that says "{text}"'))
def tool_error(ctx: Ctx, text: str) -> None:
    assert ctx.result.is_error
    assert text in said(ctx.result)
    assert ctx.result.structured_content is None


@then("the call is a tool error")
def a_tool_error(ctx: Ctx) -> None:
    assert ctx.result.is_error


@then("nothing was proposed in any session")
def nothing_proposed(ctx: Ctx) -> None:
    for session in ctx.sessions.open_ids():
        assert ctx.sessions.close(session) == core.Proposals()


# --- B160.51 -------------------------------------------------------------------------------------


def start(ctx: Ctx, tmp_path: Path, token: str | None, host: str | None = None) -> None:
    def lab(_ask: LabAsk) -> LabAnswer:
        ctx.started.append("lab")
        return LabAnswer(error="a stand-in")

    app = create_app(
        rounds=Rounds(root=tmp_path / "rounds"),
        lab=lab,
        sessions=ctx.sessions,
        token=token,
        harness_host=host,
    )
    ctx.client = TestClient(app, base_url=f"http://{host or 'learn'}:8080")
    ctx.client.__enter__()


@given("the learn service started with the harness's credential")
def started_locked(ctx: Ctx, tmp_path: Path) -> None:
    start(ctx, tmp_path, TOKEN)


@given(
    "the learn service started with the harness's credential and told its address on the "
    "gateway's network"
)
def started_at(ctx: Ctx, tmp_path: Path) -> None:
    start(ctx, tmp_path, TOKEN, HARNESS_HOST)


def rpc(ctx: Ctx, path: str, extra: dict[str, str]) -> Any:
    assert ctx.client is not None
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    return ctx.client.post(path, json=body, headers={**HEADERS, **extra})


@when(
    parsers.parse(
        '"{path}" is asked for its tools with no credential, with another value and with a '
        "key as its bearer"
    )
)
def strangers(ctx: Ctx, path: str) -> None:
    ctx.answers = [
        rpc(ctx, path, {}),
        rpc(ctx, path, {GATEWAY_HEADER: TOKEN[:-1]}),
        rpc(ctx, path, {GATEWAY_HEADER: "another"}),
        rpc(ctx, path, {"authorization": f"Bearer {TOKEN}"}),
    ]


@then("each is answered 403 and no tool is listed")
def each_403(ctx: Ctx) -> None:
    assert [found.status_code for found in ctx.answers] == [403, 403, 403, 403]
    for found in ctx.answers:
        assert "result" not in found.json()
        assert not any(name in found.text for name in TOOLS)


@when(parsers.parse('"{path}" is asked for its tools with the credential in the gateway\'s header'))
def with_credential(ctx: Ctx, path: str) -> None:
    ctx.answers = [rpc(ctx, path, {GATEWAY_HEADER: TOKEN})]


def eighteen(found: Any, first: str = "session") -> None:
    assert found.status_code == 200, found.text
    tools = found.json()["result"]["tools"]
    assert [one["name"] for one in tools] == list(TOOLS)
    assert len(tools) == 18
    by_name = {one["name"]: one["inputSchema"] for one in tools}
    for one in tools:
        schema = one["inputSchema"]
        assert next(iter(schema["properties"])) == first
        assert schema["required"][0] == first
        assert one["description"]
        if one["name"] != "state":
            assert schema["required"] == [first, "reason"]
            assert "Proposes the move" in one["description"]
    assert list(by_name["diagnose"]["properties"]) == ["session", "scope", "question", "reason"]
    assert list(by_name["trial"]["properties"]) == ["session", "change_set", "plays", "reason"]
    assert list(by_name["stop"]["properties"]) == ["session", "reason"]
    assert list(by_name["state"]["properties"]) == ["session"]


@then(parsers.parse('the eighteen tools of the lab server are listed, each taking "{first}" first'))
def eighteen_listed(ctx: Ctx, first: str) -> None:
    eighteen(ctx.answers[0], first)


@when(
    parsers.parse(
        '"{path}" is asked for its tools at that address with the credential, and without it'
    )
)
def at_the_address(ctx: Ctx, path: str) -> None:
    ctx.answers = [rpc(ctx, path, {GATEWAY_HEADER: TOKEN}), rpc(ctx, path, {})]


@then("the first is answered with the eighteen tools and the second 403")
def first_and_second(ctx: Ctx) -> None:
    eighteen(ctx.answers[0])
    assert ctx.answers[1].status_code == 403


@when("a lab ask is posted to that address")
def post_lab(ctx: Ctx) -> None:
    assert ctx.client is not None
    ctx.answers = [ctx.client.post("/lab", json=lab_ask().model_dump(mode="json"))]


@then("it is answered 404 and no agent was started")
def not_found(ctx: Ctx) -> None:
    assert ctx.answers[0].status_code == 404
    assert ctx.started == []


# --- B160.53 to B160.61 --------------------------------------------------------------------------


@given("a session whose ask holds a loop's state")
def with_state(ctx: Ctx) -> None:
    ctx.ask = lab_ask(state=LAB_STATE)
    ctx.session = ctx.sessions.open(ctx.ask)


@given("a session whose ask holds a loop's state with no survey")
def no_survey(ctx: Ctx) -> None:
    ctx.ask = lab_ask(state=LAB_STATE.model_copy(update={"surveyed": False}))
    ctx.session = ctx.sessions.open(ctx.ask)


@given("a session whose ask holds a loop's state and what control posts with a diagnosis")
def with_frame(ctx: Ctx) -> None:
    ctx.ask = lab_ask(state=LAB_STATE, asks={"diagnose": DIAGNOSE_FRAME})
    ctx.session = ctx.sessions.open(ctx.ask)


@given(
    "a session whose ask holds a loop's state and what control posts with a diagnosis, one "
    "server holding a field the request does not know"
)
def with_unknown_field(ctx: Ctx) -> None:
    servers: list[Any] = [dict(server) for server in DIAGNOSE_FRAME["servers"]]  # type: ignore[union-attr]
    servers[1]["narrowed"] = ["read"]
    frame: dict[str, JsonValue] = {**DIAGNOSE_FRAME, "servers": servers}
    ctx.ask = lab_ask(state=LAB_STATE, asks={"diagnose": frame})
    ctx.session = ctx.sessions.open(ctx.ask)


@given(
    parsers.parse('a session whose ask holds the legal moves "{moves}" and no state'),
)
def without_state(ctx: Ctx, moves: str) -> None:
    ctx.ask = lab_ask()
    assert [legal.move for legal in ctx.ask.legal] == moves.split(", ")
    assert ctx.ask.state is None
    ctx.session = ctx.sessions.open(ctx.ask)


def propose(ctx: Ctx, move: str, arguments: dict[str, Any]) -> None:
    ctx.proposed = (move, arguments)
    ctx.result = tool(ctx, move, {"session": ctx.session, **arguments})
    ctx.answers.append(answer(ctx))


def _without_reason(ctx: Ctx, move: str) -> None:
    # The schema requires `reason`, so a client that validates never sends this; the check
    # refuses what it is given all the same.
    given_: dict[str, JsonValue] = {"diagnoses": [RECORD]}
    ctx.proposed = (move, given_)
    ctx.result = tool(ctx, move, {"session": ctx.session, **given_})
    if ctx.result.is_error:
        # The server's own validation of the schema answered first: ask the check itself.
        assert "reason" in said(ctx.result)
        sessions = ctx.sessions
        ctx.answers.append(str(sessions.call(ctx.session, move, given_)["answer"]))
    else:
        ctx.answers.append(answer(ctx))


@when(parsers.parse('"{move}" is proposed with {what}'))
def proposed_with(ctx: Ctx, move: str, what: str) -> None:
    if what == "no reason":
        _without_reason(ctx, move)
    elif what == "a reason of spaces":
        propose(ctx, move, {"diagnoses": [RECORD], "reason": "   "})
    elif what.startswith("an argument "):
        propose(ctx, move, {what.split('"')[1]: RECORD, "reason": REASON})
    else:
        propose(ctx, move, {**ARGUMENTS[what], "reason": REASON})


@when(
    parsers.parse('a second session is opened and "{move}" is proposed there with a reason alone')
)
def second_session(ctx: Ctx, move: str) -> None:
    assert ctx.ask is not None
    ctx.session = ctx.sessions.open(ctx.ask)
    propose(ctx, move, {"reason": REASON})


@then('the answer is "refused: " and the reason control\'s check gives for it')
def controls_reason(ctx: Ctx) -> None:
    move, arguments = ctx.proposed
    given_ = {name: value for name, value in arguments.items() if name != "reason"}
    problem = move_problem(move, given_, LAB_STATE)
    assert problem is not None
    assert ctx.answers[-1] == f"refused: {problem}"


@then(parsers.parse('the reason says "{text}"'))
def reason_says(ctx: Ctx, text: str) -> None:
    assert text in ctx.answers[-1]


@then(parsers.parse('the answer is "{text}"'))
def answer_is(ctx: Ctx, text: str) -> None:
    assert ctx.answers[-1] == text


@then(parsers.parse('the answer starts "{text}"'))
def answer_starts(ctx: Ctx, text: str) -> None:
    assert ctx.answers[-1].startswith(text)


@then(parsers.parse('the answer says "{text}"'))
def answer_says(ctx: Ctx, text: str) -> None:
    assert text in ctx.answers[-1]


@then("nothing is accepted")
def nothing_accepted(ctx: Ctx) -> None:
    assert held(ctx).accepted is None
    assert len(held(ctx).refused) == 1


@then("the session's accepted proposal is the plan for that diagnosis, with its reason")
def accepted_plan(ctx: Ctx) -> None:
    assert held(ctx).accepted == Proposal(
        move="plan", arguments={"diagnoses": [RECORD]}, reason=REASON
    )


@then("the session's refused proposals are the two, in order")
def two_refused(ctx: Ctx) -> None:
    why = "a move is already accepted (plan): end your run"
    assert held(ctx).refused == (f"plan: {why}", f"stop: {why}")


@then(parsers.parse('the session\'s accepted proposal is "{move}" with the reason as its argument'))
def accepted_with_reason(ctx: Ctx, move: str) -> None:
    assert ctx.answers[-1] == ACCEPTED
    assert held(ctx).accepted == Proposal(move=move, arguments={"reason": REASON}, reason=REASON)


@then('its tools are the moves the lab agent may choose and "state", and no other')
def the_tools(ctx: Ctx) -> None:
    async def listing() -> Any:
        async with Client(lab_server(ctx.sessions)) as client:
            return await client.list_tools()

    names = [found.name for found in asyncio.run(listing()).tools]
    assert names == [*LAB_MOVES, "state"]
    assert len(names) == 18


@then("no tool is named for the gate, the partitions, the caps, the log or a verified gain")
def no_writing_tool() -> None:
    # Design note 166, part 4: `adopt` and `revert` are the lab agent's moves; what stays
    # control's has no tool.
    for word in ("gate", "partition", "cap", "log", "index", "track", "verif", "budget"):
        assert not [name for name in TOOLS if word in name], word


@then("the modules that answer a call import nothing that reaches a service, a store or a log")
def imports_nothing() -> None:
    allowed = {
        "secrets", "threading", "collections.abc", "dataclasses", "typing", "pydantic",
        "habitat_core.domain", "habitat_core.harness_asks", "habitat_core.harness_loop",
        "habitat_core.harness_records", "habitat_learn.core.lab_agent",
        "habitat_learn.core.diagnose",
    }  # fmt: skip
    for module in (lab_sessions, core):
        tree = ast.parse(inspect.getsource(module))
        found = {
            node.module if isinstance(node, ast.ImportFrom) else alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import | ast.ImportFrom)
            for alias in node.names
        }
        assert found <= allowed, (module.__name__, found - allowed)


@when('"state" is called')
def state_called(ctx: Ctx) -> None:
    ctx.result = tool(ctx, "state", {"session": ctx.session})
    assert not ctx.result.is_error
    ctx.states.append(ctx.result.structured_content)


@then("it answers the ask's position and its legal moves, nothing refused and nothing accepted")
def first_state(ctx: Ctx) -> None:
    assert ctx.ask is not None
    found = ctx.states[0]
    assert found["position"] == list(ctx.ask.position)
    assert [legal["move"] for legal in found["legal"]] == [m.move for m in ctx.ask.legal]
    assert all(legal["arguments"] or legal["move"] for legal in found["legal"])
    assert (found["refused"], found["accepted"]) == ([], None)


@then("it answers the refused proposal with its reason and the accepted plan")
def second_state(ctx: Ctx) -> None:
    found = ctx.states[-1]
    assert found["refused"] == ["run_loop: the trial did not favour the change set cccccccccccc"]
    assert found["accepted"] == {
        "move": "plan", "arguments": {"diagnoses": [RECORD]}, "reason": REASON
    }  # fmt: skip
    assert PLAN_RECORD not in str(found["accepted"])


@then("the position and the legal moves are unchanged")
def unchanged(ctx: Ctx) -> None:
    first, last = ctx.states[0], ctx.states[-1]
    assert (first["position"], first["legal"]) == (last["position"], last["legal"])
