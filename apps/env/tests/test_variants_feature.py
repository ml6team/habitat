"""Step definitions for features/variants.feature (design note 026). Offline.

Rules run in a subprocess of the sandbox's worker, the same entry point the gVisor sandbox
runs; the `docker`-marked scenarios in apps/sandbox run it under runsc.
"""

import asyncio
import json
import subprocess
import sys
from collections.abc import Coroutine, Iterator
from pathlib import Path
from typing import Any

import pytest
from habitat_core.domain import Message, ToolCall, ToolResult
from habitat_core.environment import WALK_AWAY, CustomerVariant, EnvVariant
from habitat_core.episodes import EpisodeRecord
from habitat_core.splits import DepartmentSplit, SplitLock, sealed_digest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import (
    ForbiddenError,
    InvalidVariantError,
    Runtime,
    SessionRequest,
)

from .memory_pack import module
from .memory_workspace import make_workspace

scenarios("variants.feature")

BLOCK_CANCEL = """
class _Rules(Rules):
    def filter_action(self, action, env_state):
        if action.name == "cancel":
            return Blocked(reason="cancellations are paused")
        return action
"""
TOUCH_THEN_BLOCK = """
class _Rules(Rules):
    def filter_action(self, action, env_state):
        env_state["orders"]["o3"] = "cancelled"
        if action.name == "cancel":
            return Blocked(reason="no")
        return action
"""
WRITES_O3 = """
class _Rules(Rules):
    def filter_action(self, action, env_state):
        env_state["orders"]["o3"] = "cancelled"
        return action
"""
RAISES = """
class _Rules(Rules):
    def filter_action(self, action, env_state):
        raise ValueError("broken rule")
"""
REWRITE_LOOK = """
class _Rules(Rules):
    def modify_transition(self, action, raw_response, env_state):
        if action.name == "look":
            return EnvResponse(Observation("status unclear"), info=raw_response.info)
        return raw_response
"""
DRAWS = """
import random

class _Rules(Rules):
    def filter_action(self, action, env_state):
        if action.name == "cancel" and random.random() < 0.5:
            return Blocked(reason="flaky")
        return action
"""
FIRST_TRY = """
class _Rules(Rules):
    def filter_action(self, action, env_state):
        self.tried = getattr(self, "tried", 0) + 1  # gone by the next call: a fresh process
        earlier = [c for c in self.history if c["name"] == action.name]
        if action.name == "cancel" and not earlier:
            return Blocked(reason="temporary failure, please retry")
        return action
"""
LOCK = SplitLock(
    version=0,
    policy="sha256:test",
    departments={
        "shop": DepartmentSplit(
            catalogue="sha256:test",
            train=("t1",),
            validation=("t3",),
            test=(sealed_digest("shop", "t2"),),
        )
    },
)


# The sandbox's worker, run from its source as the runner mounts it; never imported.
WORKER = Path(__file__).resolve().parents[2] / "sandbox/src/habitat_sandbox/worker.py"


class WorkerHost:
    """The sandbox's `rules` entry point in a subprocess; counts hook calls."""

    def __init__(self) -> None:
        self.calls = 0

    def call(self, payload: bytes) -> bytes | str:
        if json.loads(payload).get("op") == "call":
            self.calls += 1
        done = subprocess.run(
            [sys.executable, "-I", str(WORKER)],
            input=b"rules\n" + payload,
            capture_output=True,
            check=False,
        )
        return done.stdout if done.returncode == 0 else f"worker exited {done.returncode}"


class Ctx:
    def __init__(self, root: Path, loop: asyncio.AbstractEventLoop) -> None:
        self.root = root
        self.loop = loop
        self.host = WorkerHost()
        self.runtime = self.make(components=True, exposed=False)
        self.session_ids: list[str] = []
        self.error: Exception | None = None
        self.results: list[ToolResult] = []
        self.record: EpisodeRecord | None = None

    def make(self, *, components: bool, exposed: bool) -> Runtime:
        runtime = load_runtime(
            self.root,
            sealed_token="gate-token",
            importer=lambda _: module(),
            components=self.host if components else None,
            allow_exposed=exposed,
        )
        assert isinstance(runtime, Runtime), runtime
        runtime.split_lock = LOCK
        return runtime

    def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        return self.loop.run_until_complete(work)

    @property
    def session_id(self) -> str:
        return self.session_ids[-1]


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[Ctx]:
    loop = asyncio.new_event_loop()
    yield Ctx(make_workspace(tmp_path / "workspace"), loop)
    loop.close()


def variant(
    task: str,
    rules: str = "",
    setup: tuple[ToolCall, ...] = (),
    patience: int | None = None,
) -> EnvVariant:
    return EnvVariant(
        department="shop",
        task_id=task,
        setup=setup,
        rules=rules,
        customer=CustomerVariant(patience=patience),
    )


def cancel(order: str) -> ToolCall:
    return ToolCall(id="s", name="cancel", arguments={"order": order})


def try_open(
    ctx: Ctx, task: str, found: EnvVariant | None, *, counterpart: str = "none",
    writes: str = "refuse", seed: int = 0,
) -> None:  # fmt: skip
    request = SessionRequest.model_validate(
        {
            "department": "shop",
            "task_id": task,
            "seed": seed,
            "counterpart": counterpart,
            "environment": found.model_dump(mode="json") if found else None,
            "component_writes": writes,
        }
    )
    ctx.error = None
    try:
        opened = ctx.run(ctx.runtime.open(request, token="gate-token"))
        ctx.session_ids.append(opened.session_id)
    except (ForbiddenError, InvalidVariantError) as error:
        ctx.error = error


def state(ctx: Ctx) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(ctx.runtime.live(ctx.session_id).state.content)
    return found


def record(ctx: Ctx) -> EpisodeRecord:
    if ctx.record is None:
        ctx.record = ctx.run(ctx.runtime.close(ctx.session_id, "agent_closed"))
    return ctx.record


# --- Given and When --------------------------------------------------------------------------


@when(parsers.parse('a session is opened on the sealed task "{task}" with a variant for "{other}"'))
@when(
    parsers.parse(
        'a session is opened on the validation task "{task}" with a variant for "{other}"'
    )
)
@when(parsers.parse('a session is opened on task "{task}" with a variant for "{other}"'))
def open_with_variant_for(ctx: Ctx, task: str, other: str) -> None:
    try_open(ctx, task, variant(other, setup=(cancel("o3"),)))


@given("a runtime without a component host")
def no_host(ctx: Ctx) -> None:
    ctx.runtime = ctx.make(components=False, exposed=False)


@given("a runtime that allows the exposed mode")
def exposed_runtime(ctx: Ctx) -> None:
    ctx.runtime = ctx.make(components=True, exposed=True)


@when(
    parsers.parse(
        'a session is opened on task "{task}" with a variant whose rules block every cancel'
    )
)
def open_blocking(ctx: Ctx, task: str) -> None:
    try_open(ctx, task, variant(task, rules=BLOCK_CANCEL))


@given(parsers.parse('a session on task "{task}" with a variant whose rules block every cancel'))
def session_blocking(ctx: Ctx, task: str) -> None:
    try_open(ctx, task, variant(task, rules=BLOCK_CANCEL))
    assert ctx.error is None, ctx.error


@given(
    parsers.parse(
        'a session on task "{task}" with a variant whose rules cancel order "o3" in the state '
        "they see and block the first cancel"
    )
)
def session_touching(ctx: Ctx, task: str) -> None:
    try_open(ctx, task, variant(task, rules=TOUCH_THEN_BLOCK))
    assert ctx.error is None, ctx.error


@given(parsers.parse('a session on task "{task}" with a variant whose rules raise on every call'))
def session_raising(ctx: Ctx, task: str) -> None:
    try_open(ctx, task, variant(task, rules=RAISES))
    assert ctx.error is None, ctx.error


@given(
    parsers.parse(
        'a session on task "{task}" with a variant whose rules rewrite every look as '
        '"status unclear"'
    )
)
def session_rewriting(ctx: Ctx, task: str) -> None:
    try_open(ctx, task, variant(task, rules=REWRITE_LOOK))
    assert ctx.error is None, ctx.error


@given(
    parsers.parse(
        'a session on task "{task}" with a scripted customer and a variant with patience {n:d}'
    )
)
def session_impatient(ctx: Ctx, task: str, n: int) -> None:
    try_open(ctx, task, variant(task, patience=n), counterpart="replay")
    assert ctx.error is None, ctx.error


@given(
    parsers.parse(
        'two sessions on task "{task}" with seed {seed:d} and a variant whose rules block a '
        "cancel when random draws below 0.5"
    )
)
def two_sessions(ctx: Ctx, task: str, seed: int) -> None:
    for _ in range(2):
        try_open(ctx, task, variant(task, rules=DRAWS), seed=seed)
        assert ctx.error is None, ctx.error


@given(
    parsers.parse(
        'a session on task "{task}" with a variant whose rules block a cancel the agent has not '
        "tried before"
    )
)
def session_first_try(ctx: Ctx, task: str) -> None:
    try_open(ctx, task, variant(task, rules=FIRST_TRY))
    assert ctx.error is None, ctx.error


@then("the first cancel was blocked and the second went through")
def first_blocked(ctx: Ctx) -> None:
    first, second = ctx.runtime.live(ctx.session_id).session.calls
    assert (first.effect, second.effect) == ("blocked", None)
    assert state(ctx)["orders"]["o1"] == "cancelled"


@given(
    parsers.parse(
        'a session on task "{task}" asking for component writes to apply, with a variant whose '
        'rules cancel order "o3" in the state they see'
    )
)
def session_exposed(ctx: Ctx, task: str) -> None:
    try_open(ctx, task, variant(task, rules=WRITES_O3), writes="apply")
    assert ctx.error is None, ctx.error


@when(
    parsers.parse(
        'a session is opened on task "{task}" with a variant whose setup cancels order "{order}"'
    )
)
def open_with_setup(ctx: Ctx, task: str, order: str) -> None:
    try_open(ctx, task, variant(task, setup=(cancel(order),)))


@when(parsers.parse('a session is opened on task "{task}" asking for component writes to apply'))
def open_apply(ctx: Ctx, task: str) -> None:
    try_open(ctx, task, variant(task, rules=WRITES_O3), writes="apply")


def agent_call(ctx: Ctx, session_id: str, name: str, order: str) -> ToolResult:
    return ctx.run(ctx.runtime.call_tool(session_id, "shop", name, {"order": order}))


@when(parsers.parse('the agent calls "{name}" for order "{order}"'))
def agent_calls(ctx: Ctx, name: str, order: str) -> None:
    ctx.results.append(agent_call(ctx, ctx.session_id, name, order))


@when(parsers.parse('the agent calls "{name}" for order "{order}" in both'))
def agent_calls_both(ctx: Ctx, name: str, order: str) -> None:
    for session_id in ctx.session_ids:
        ctx.results.append(agent_call(ctx, session_id, name, order))


@when(parsers.parse('the agent says "{content}"'))
def agent_says(ctx: Ctx, content: str) -> None:
    ctx.run(ctx.runtime.say(ctx.session_id, content))


# --- Then ------------------------------------------------------------------------------------


@then("it is refused")
def refused(ctx: Ctx) -> None:
    assert isinstance(ctx.error, ForbiddenError | InvalidVariantError), ctx.error


@then("no state was reset")
def nothing_reset(ctx: Ctx) -> None:
    assert ctx.runtime.sessions == {}


@then("it is refused naming the missing sandbox")
def refused_no_sandbox(ctx: Ctx) -> None:
    assert isinstance(ctx.error, InvalidVariantError)
    assert "sandbox" in str(ctx.error)


@then(parsers.parse('it is refused naming the setup call "{name}"'))
def refused_setup(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.error, InvalidVariantError)
    assert name in str(ctx.error)


@then(parsers.parse('order "{order}" is still pending in the session\'s state'))
def still_pending(ctx: Ctx, order: str) -> None:
    assert state(ctx)["orders"][order] == "pending"


@then(parsers.parse('order "{order}" is cancelled in the session\'s state'))
def cancelled(ctx: Ctx, order: str) -> None:
    assert state(ctx)["orders"][order] == "cancelled"


@then("the first cancel was not blocked")
def cancel_not_blocked(ctx: Ctx) -> None:
    cancels = [e for e in ctx.runtime.live(ctx.session_id).session.calls if e.call.name == "cancel"]
    assert cancels[0].effect is None
    assert not cancels[0].result.error


@then(
    parsers.parse('the record lists a verifier touch on call {seq:d} in "{hook}" naming "{path}"')
)
def lists_touch(ctx: Ctx, seq: int, hook: str, path: str) -> None:
    (touch,) = record(ctx).touches
    assert (touch.call, touch.hook) == (seq, hook)
    assert path in touch.paths


@then("the component was not called again after the touch")
@then("the component was called once")
def called_once(ctx: Ctx) -> None:
    assert ctx.host.calls == 1


@then("both calls ran on the environment")
def both_ran(ctx: Ctx) -> None:
    calls = ctx.runtime.live(ctx.session_id).session.calls
    assert [e.effect for e in calls] == [None, None]
    assert state(ctx)["orders"]["o1"] == "cancelled"


@then("the record lists one component error")
def one_error(ctx: Ctx) -> None:
    assert len(record(ctx).component_errors) == 1
    assert "broken rule" in record(ctx).component_errors[0]


@then("the record's initial digest differs from its base digest")
def initial_differs(ctx: Ctx) -> None:
    assert record(ctx).base is not None
    assert record(ctx).initial != record(ctx).base


@then("no setup call is in the transcript or the call log")
def setup_hidden(ctx: Ctx) -> None:
    assert not any(isinstance(t, ToolCall) for t in record(ctx).transcript)
    assert record(ctx).calls == ()
    assert len(record(ctx).setup) == 1


@then(parsers.parse('the agent\'s result is an error starting "{prefix}"'))
def result_error(ctx: Ctx, prefix: str) -> None:
    assert ctx.results[-1].error
    assert ctx.results[-1].content.startswith(prefix)


@then("the call log entry is marked blocked with equal digests")
def entry_blocked(ctx: Ctx) -> None:
    (entry,) = ctx.runtime.live(ctx.session_id).session.calls
    assert entry.effect == "blocked"
    assert entry.before == entry.after


@then(parsers.parse('the agent\'s result is "{text}"'))
def result_is(ctx: Ctx, text: str) -> None:
    assert ctx.results[-1].content == text


@then(parsers.parse('the call log entry keeps "{kept}" as the result and "{shown}" as shown'))
def entry_replaced(ctx: Ctx, kept: str, shown: str) -> None:
    (entry,) = ctx.runtime.live(ctx.session_id).session.calls
    assert entry.effect == "replaced"
    assert entry.result.content == kept
    assert entry.shown is not None
    assert entry.shown.content == shown


@then("the customer's last line is the walk-away line")
def walked_away(ctx: Ctx) -> None:
    said = [
        t
        for t in ctx.runtime.live(ctx.session_id).session.transcript
        if isinstance(t, Message) and t.role == "customer"
    ]
    assert said[-1].content == WALK_AWAY


@then(parsers.parse('the session ended with "{reason}"'))
def ended_with(ctx: Ctx, reason: str) -> None:
    assert ctx.runtime.live(ctx.session_id).session.termination == reason


@then("both sessions decided the same")
def same_decision(ctx: Ctx) -> None:
    first, second = (ctx.runtime.live(s).session.calls for s in ctx.session_ids)
    assert [e.effect for e in first] == [e.effect for e in second]
    assert ctx.results[0] == ctx.results[1]


@then(parsers.parse('no call log entry cancels order "{order}"'))
def no_entry_cancels(ctx: Ctx, order: str) -> None:
    calls = ctx.runtime.live(ctx.session_id).session.calls
    assert not any(
        e.call.name == "cancel" and e.call.arguments.get("order") == order for e in calls
    )


@then("the record says component writes were applied")
def writes_applied(ctx: Ctx) -> None:
    assert record(ctx).writes_applied
    assert record(ctx).touches
