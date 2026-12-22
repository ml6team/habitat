"""Step definitions for features/sessions.feature (design note 013). Offline.

Every step of a scenario runs on one event loop, because a session's condition variable
binds to the loop that first uses it.
"""

import asyncio
import logging
from collections.abc import Coroutine, Iterator
from pathlib import Path
from typing import Any

import mcp_types as types
import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import CounterpartReply, Message, ToolCall, ToolResult
from habitat_core.episodes import EpisodeRecord, chain_problems
from hypothesis import given as hypothesis_given
from hypothesis import settings
from hypothesis import strategies as st
from mcp import Client
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.api import create_app
from habitat_env.shell.config import load_runtime
from habitat_env.shell.mcp import SESSION_META, department_server
from habitat_env.shell.runtime import (
    EndedError,
    ForbiddenError,
    InvalidVariantError,
    NotFoundError,
    Runtime,
    SessionOpened,
    SessionRequest,
)

from .memory_pack import module
from .memory_workspace import make_workspace

scenarios("sessions.feature")


class Ctx:
    def __init__(self, runtime: Runtime, root: Path, loop: asyncio.AbstractEventLoop) -> None:
        self.runtime = runtime
        self.root = root
        self.loop = loop
        self.session_id = ""
        self.error: Exception | None = None
        self.mcp: types.CallToolResult | None = None
        self.tools: list[str] = []
        self.digest = ""
        self.record: EpisodeRecord | None = None
        self.status = 0
        self.body: Any = None
        self.heard: Any = None

    def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        return self.loop.run_until_complete(work)


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[Ctx]:
    root = make_workspace(tmp_path / "workspace")
    runtime = load_runtime(root, sealed_token="gate-token", importer=lambda _: module())
    assert isinstance(runtime, Runtime), runtime
    loop = asyncio.new_event_loop()
    yield Ctx(runtime, root, loop)
    loop.close()


def live_digest(ctx: Ctx) -> str:
    return ctx.runtime.live(ctx.session_id).session.digest


async def mcp_call(
    ctx: Ctx, department: str, name: str, arguments: dict[str, Any], session: str | None
) -> types.CallToolResult:
    async with Client(department_server(ctx.runtime, department)) as client:
        meta = {SESSION_META: session} if session is not None else None
        return await client.call_tool(name, arguments, meta=meta)  # type: ignore[arg-type]


async def mcp_list(ctx: Ctx, department: str) -> list[str]:
    async with Client(department_server(ctx.runtime, department)) as client:
        listed = await client.list_tools()
        return [t.name for t in listed.tools]


def open_request(
    task: str, counterpart: str = "replay", department: str = "shop"
) -> SessionRequest:
    return SessionRequest(department=department, task_id=task, counterpart=counterpart)  # type: ignore[arg-type]


@when(parsers.parse('a session is opened on the sealed task "{task}" without a token'))
def open_sealed(ctx: Ctx, task: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="habitat.env")
    try:
        ctx.run(ctx.runtime.open(open_request(task), token=None))
    except ForbiddenError as error:
        ctx.error = error


@then("it is refused as forbidden")
def forbidden(ctx: Ctx) -> None:
    assert isinstance(ctx.error, ForbiddenError)


@then("the refusal is logged")
def logged(caplog: pytest.LogCaptureFixture) -> None:
    assert any("sealed session refused" in r.getMessage() for r in caplog.records)


@when(parsers.parse('a session is opened on department "{department}"'))
def open_department(ctx: Ctx, department: str) -> None:
    ctx.error = None
    try:
        ctx.run(ctx.runtime.open(open_request("t1", department=department), token=None))
    except NotFoundError as error:
        ctx.error = error


@when(parsers.parse('a session is opened on task "{task}"'))
def open_task(ctx: Ctx, task: str) -> None:
    ctx.error = None
    try:
        ctx.run(ctx.runtime.open(open_request(task), token=None))
    except NotFoundError as error:
        ctx.error = error


@then("it is refused as not found")
def not_found(ctx: Ctx) -> None:
    assert isinstance(ctx.error, NotFoundError)


@given(parsers.parse('an open session on "{task}" with a scripted customer'))
def scripted_session(ctx: Ctx, task: str) -> None:
    opened = ctx.run(ctx.runtime.open(open_request(task), token=None))
    ctx.session_id = opened.session_id
    ctx.digest = live_digest(ctx)


@given(parsers.parse('an open session on "{task}" with a human customer'))
def human_session(ctx: Ctx, task: str) -> None:
    opened = ctx.run(ctx.runtime.open(open_request(task, counterpart="human"), token=None))
    ctx.session_id = opened.session_id


@when(parsers.parse('the agent calls "{name}" over MCP without naming a session'))
def call_without_session(ctx: Ctx, name: str) -> None:
    ctx.mcp = ctx.run(mcp_call(ctx, "shop", name, {"order": "o1"}, None))


@when(parsers.parse('the agent calls "{name}" over MCP naming an unknown session'))
def call_unknown_session(ctx: Ctx, name: str) -> None:
    ctx.mcp = ctx.run(mcp_call(ctx, "shop", name, {"order": "o1"}, "no-such-session"))


@when(parsers.parse('the agent calls "{name}" over the depot\'s MCP endpoint for that session'))
def call_other_department(ctx: Ctx, name: str) -> None:
    ctx.mcp = ctx.run(mcp_call(ctx, "depot", name, {"order": "o1"}, ctx.session_id))


@when(parsers.parse('the agent calls "{name}" over MCP for that session'))
def call_in_session(ctx: Ctx, name: str) -> None:
    ctx.mcp = ctx.run(mcp_call(ctx, "shop", name, {}, ctx.session_id))


@when(parsers.parse('the agent calls "{name}" with order "{order}" over MCP for that session'))
def call_with_order(ctx: Ctx, name: str, order: str) -> None:
    ctx.mcp = ctx.run(mcp_call(ctx, "shop", name, {"order": order}, ctx.session_id))
    assert ctx.mcp.is_error is False


@then("the MCP result is an error")
def mcp_error(ctx: Ctx) -> None:
    assert ctx.mcp is not None
    assert ctx.mcp.is_error


@then("the session's state is unchanged")
def unchanged(ctx: Ctx) -> None:
    assert live_digest(ctx) == ctx.digest


@when("the agent lists its tools over MCP")
def list_tools(ctx: Ctx) -> None:
    ctx.tools = ctx.run(mcp_list(ctx, "shop"))


@then(parsers.parse('"{name}" is not among them'))
def not_listed(ctx: Ctx, name: str) -> None:
    assert ctx.tools
    assert name not in ctx.tools


@when("the session is closed")
def close(ctx: Ctx) -> None:
    ctx.record = ctx.run(ctx.runtime.close(ctx.session_id, "agent_closed"))


class Insistent:
    """A customer that calls a tool it does not hold until its last turn is that call's
    refusal, then answers in words."""

    def __init__(self) -> None:
        self.asked = 0

    def respond(self, transcript: tuple[Any, ...]) -> CounterpartReply:
        self.asked += 1
        last = transcript[-1] if transcript else None
        if isinstance(last, ToolResult) and last.error:
            return CounterpartReply(message="I cannot do that myself; please do it for me.")
        return CounterpartReply(
            calls=(ToolCall(id=f"c{self.asked}", name="not_mine", arguments={}, side="customer"),)
        )


@given("a customer that calls a tool it does not hold until it is shown a refusal")
def insistent(ctx: Ctx) -> None:
    ctx.body = Insistent()
    ctx.runtime.live(ctx.session_id).customer = ctx.body  # type: ignore[assignment]


@when("the agent says something to it")
def say_to_it(ctx: Ctx) -> None:
    ctx.heard = ctx.run(ctx.runtime.say(ctx.session_id, "How can I help?"))


@then("the customer was asked twice and answered in words")
def asked_twice(ctx: Ctx) -> None:
    assert ctx.body.asked == 2
    assert ctx.heard.turns[-1].content == "I cannot do that myself; please do it for me."
    assert not ctx.heard.ended


@then("the session's transcript and calls hold no refused call")
def no_refused(ctx: Ctx) -> None:
    session = ctx.runtime.live(ctx.session_id).session
    assert not any(isinstance(t, ToolCall | ToolResult) for t in session.transcript)
    assert not any(c.call.name == "not_mine" for c in session.calls)


@then("the runtime holds no session")
def holds_none(ctx: Ctx) -> None:
    assert ctx.runtime.sessions == {}


@then("closing it again is refused as ended, and its turns are not found")
def late_close(ctx: Ctx) -> None:
    with pytest.raises(EndedError):
        ctx.run(ctx.runtime.close(ctx.session_id, "aborted"))
    with pytest.raises(NotFoundError):
        ctx.run(ctx.runtime.turns(ctx.session_id, 0, 0))


@then("saying something is refused")
def say_refused(ctx: Ctx) -> None:
    with pytest.raises(EndedError):
        ctx.run(ctx.runtime.say(ctx.session_id, "hello"))


@then("a tool call returns an error")
def call_refused(ctx: Ctx) -> None:
    assert ctx.run(mcp_call(ctx, "shop", "look", {"order": "o1"}, ctx.session_id)).is_error


@when(parsers.parse('the {split}-split task list of "{department}" is asked for over HTTP'))
def http_tasks(ctx: Ctx, split: str, department: str) -> None:
    with TestClient(create_app(ctx.runtime)) as client:
        response = client.get(f"/departments/{department}/tasks", params={"split": split})
    ctx.status, ctx.body = response.status_code, response.json()


@then(parsers.parse("the answer is {status:d}"))
def answer(ctx: Ctx, status: int) -> None:
    assert ctx.status == status


@then(parsers.parse('it lists "{ids}"'))
def lists(ctx: Ctx, ids: str) -> None:
    assert [t["id"] for t in ctx.body["tasks"]] == ids.split(", ")


@when(parsers.parse("the agent makes {count:d} failing calls"))
def failing_calls(ctx: Ctx, count: int) -> None:
    for _ in range(count):
        ctx.run(mcp_call(ctx, "shop", "look", {"order": "nope"}, ctx.session_id))


@then(parsers.parse('the session has ended with "{reason}"'))
def ended_with(ctx: Ctx, reason: str) -> None:
    session = ctx.runtime.live(ctx.session_id).session
    assert session.status == "ended"
    assert session.termination == reason


@then("the transcript starts with the greeting and the customer's first message")
def opening(ctx: Ctx) -> None:
    first, second = ctx.runtime.live(ctx.session_id).session.transcript[:2]
    assert isinstance(first, Message)
    assert first.role == "agent"
    assert isinstance(second, Message)
    assert second.role == "customer"


@when(parsers.parse('the agent says "{text}"'))
def agent_says(ctx: Ctx, text: str) -> None:
    ctx.run(ctx.runtime.say(ctx.session_id, text))


@then(parsers.parse('the customer\'s "{name}" call is logged with side "{side}"'))
def customer_call_logged(ctx: Ctx, name: str, side: str) -> None:
    calls = ctx.runtime.live(ctx.session_id).session.calls
    assert [(c.call.name, c.call.side) for c in calls] == [(name, side)]


@then("the customer's state change is in the log")
def customer_change(ctx: Ctx) -> None:
    session = ctx.runtime.live(ctx.session_id).session
    assert session.calls[0].before != session.calls[0].after
    assert [c.path for c in session.deltas[0]] == ["/confirmed"]


@then("the record's call log chains from its initial state")
def chains(ctx: Ctx) -> None:
    assert ctx.record is not None
    assert len(ctx.record.calls) == 2
    assert chain_problems(ctx.record.calls, ctx.record.initial) == ()


@then("folding the log from reset reaches the record's final state")
def folds(ctx: Ctx) -> None:
    assert ctx.record is not None
    env = ctx.runtime.departments["shop"].environment
    state = env.reset(ctx.record.task.id, ctx.record.seed)
    for entry in ctx.record.calls:
        state = env.step(state, entry.call).state
    assert state.digest == ctx.record.final


@when(
    parsers.parse(
        'the agent says "{text}" and the human does not answer within {seconds:f} seconds'
    )
)
def unanswered(ctx: Ctx, text: str, seconds: float) -> None:
    ctx.run(ctx.runtime.say(ctx.session_id, text, wait=seconds))


@when(parsers.parse('the human customer says "{text}" before the agent listens'))
def human_first(ctx: Ctx, text: str) -> None:
    from habitat_env.shell.runtime import CustomerInput

    ctx.run(ctx.runtime.customer(ctx.session_id, CustomerInput(content=text)))


@when("the agent listens after the opening")
def listens(ctx: Ctx) -> None:
    ctx.heard = ctx.run(ctx.runtime.listen(ctx.session_id, after=1, wait=1))


@then(parsers.parse('the agent hears "{text}"'))
def hears(ctx: Ctx, text: str) -> None:
    assert [t.content for t in ctx.heard.turns if isinstance(t, Message)] == [text]


# --- Retrieval variants (design note 041) ---------------------------------------------------


def open_with_retrieval(ctx: Ctx, task: str, department: str, retrieval: str) -> None:
    ctx.error = None
    request = SessionRequest(
        department=department, task_id=task, counterpart="replay", retrieval=retrieval
    )
    try:
        opened: SessionOpened = ctx.run(ctx.runtime.open(request, token=None))
    except InvalidVariantError as error:
        ctx.error = error
        return
    ctx.session_id = opened.session_id
    ctx.tools = [t.name for t in opened.tools]


@when(parsers.parse('a session is opened on "{task}" with the retrieval variant "{retrieval}"'))
def open_on_retrieval(ctx: Ctx, task: str, retrieval: str) -> None:
    open_with_retrieval(ctx, task, "shop", retrieval)


@when(
    parsers.parse(
        'a session is opened on "{task}" in the depot with the retrieval variant "{retrieval}"'
    )
)
def open_depot_on_retrieval(ctx: Ctx, task: str, retrieval: str) -> None:
    open_with_retrieval(ctx, task, "depot", retrieval)


@then("it is refused as an invalid variant")
def invalid_variant(ctx: Ctx) -> None:
    assert isinstance(ctx.error, InvalidVariantError)
    assert "bm25" in str(ctx.error)


@then("no session is open")
def none_open(ctx: Ctx) -> None:
    assert ctx.runtime.sessions == {}


@then(parsers.parse('the session\'s tools include "{name}"'))
def tools_include(ctx: Ctx, name: str) -> None:
    assert name in ctx.tools


@then("the record names no retrieval variant")
def no_retrieval(ctx: Ctx) -> None:
    assert ctx.record is not None
    assert ctx.record.retrieval is None


@then(parsers.parse('the record names the retrieval variant "{name}"'))
def names_retrieval(ctx: Ctx, name: str) -> None:
    assert ctx.record is not None
    assert ctx.record.retrieval == name
    assert ctx.record.calls


# -- design note 090 ------------------------------------------------------------------------


@then("the pack folds the record's calls when it is checked")
def pack_folds(ctx: Ctx) -> None:
    assert ctx.record is not None
    env: Any = ctx.runtime.departments["shop"].environment
    folded = env.folded
    assert folded[-1] == (
        ctx.record.task.id,
        ctx.record.seed,
        tuple(e.call for e in ctx.record.calls if e.effect != "blocked"),
    )


@then("a copy of the record that reports another final state is refused by the check")
def forged_refused(ctx: Ctx) -> None:
    assert ctx.record is not None
    department = ctx.runtime.departments["shop"]
    forged = ctx.record.model_copy(update={"final": ctx.record.initial})
    assert forged.final != ctx.record.final
    with pytest.raises(RuntimeError, match="does not reproduce"):
        Runtime._self_check(department, forged)  # pyright: ignore[reportPrivateUsage]


MEMORY_CALLS = st.lists(
    st.builds(
        lambda name, order, side, index: ToolCall(
            id=f"c{index}", name=name, arguments={"order": order}, side=side
        ),
        st.sampled_from(["look", "cancel", "confirm", "launch"]),
        st.sampled_from(["o1", "o3", "o9"]),
        st.sampled_from(["agent", "customer"]),
        st.integers(min_value=0, max_value=99),
    ),
    max_size=8,
).map(tuple)


@then("for any calls, the in-memory pack's fold equals stepping them from reset")
def fold_law(ctx: Ctx) -> None:
    env: Any = ctx.runtime.departments["shop"].environment

    @settings(max_examples=200, deadline=None)
    @hypothesis_given(calls=MEMORY_CALLS, seed=st.integers(min_value=0, max_value=3))
    def law(calls: tuple[ToolCall, ...], seed: int) -> None:
        state = env.reset("t1", seed)
        for call in calls:
            state = env.step(state, call).state
        assert env.fold("t1", seed, calls) == state.digest

    law()


# --- A conversation that repeats itself (note 013, amendment of 21 Oct 2026) ----------------


@then("the session is open")
def is_open(ctx: Ctx) -> None:
    session = ctx.runtime.live(ctx.session_id).session
    assert session.status == "open", session.termination


@when(parsers.parse('the human answers "{reply}" to the agent\'s "{text}"'))
def human_answers(ctx: Ctx, reply: str, text: str) -> None:
    from habitat_env.shell.runtime import CustomerInput

    async def answer() -> None:
        await asyncio.sleep(0.05)
        await ctx.runtime.customer(ctx.session_id, CustomerInput(content=reply))

    async def both() -> None:
        await asyncio.gather(ctx.runtime.say(ctx.session_id, text, wait=2), answer())

    ctx.run(both())


# --- A successful handoff (note 013, amendment of 21 Oct 2026) -------------------------------


@given(parsers.parse('the workspace\'s handoff tool is "{tool}"'))
def handoff_tool(ctx: Ctx, tool: str) -> None:
    reward = ctx.root / "constitution" / "reward.yaml"
    reward.parent.mkdir(parents=True, exist_ok=True)
    reward.write_text(f"version: 0\nhandoff_tools: [{tool}]\n")
    runtime = load_runtime(ctx.root, sealed_token="gate-token", importer=lambda _: module())
    assert isinstance(runtime, Runtime), runtime
    ctx.runtime = runtime


@then(parsers.parse('the transcript ends with the agent\'s "{text}"'))
def ends_with_agent(ctx: Ctx, text: str) -> None:
    last = ctx.runtime.live(ctx.session_id).session.transcript[-1]
    assert isinstance(last, Message)
    assert (last.role, last.content) == ("agent", text)


@when(
    parsers.parse('the agent\'s "{name}" call with order "{order}" fails over MCP for that session')
)
def failing_call_with_order(ctx: Ctx, name: str, order: str) -> None:
    ctx.mcp = ctx.run(mcp_call(ctx, "shop", name, {"order": order}, ctx.session_id))
    assert ctx.mcp.is_error is True


@then("the episode's record says a marker was deferred")
def record_deferred(ctx: Ctx) -> None:
    from habitat_env.core.session import to_record

    record = to_record(ctx.runtime.live(ctx.session_id).session)
    assert record.deferred
    assert record.model_dump(mode="json")["deferred"] is True
