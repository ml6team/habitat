"""Step definitions for features/episodes.feature (design notes 013, 016)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import Check, ToolCall, ToolResult
from habitat_core.episodes import CallLogEntry, append_call, chain_problems
from habitat_core.events import (
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    Log,
    RunStarted,
    TaskQueued,
)
from habitat_core.problems import Problems
from habitat_core.state import check

from .factories import AGENTS, DEPARTMENTS, add, layout

scenarios("episodes.feature")

INITIAL = "s0"


def three_calls() -> tuple[CallLogEntry, ...]:
    log: tuple[CallLogEntry, ...] = ()
    for i in range(3):
        call = ToolCall(id=f"c{i}", name="get_order", arguments={"id": str(i)})
        result = ToolResult(call_id=f"c{i}", content=f"order {i}")
        log = append_call(log, call, result, before=f"s{i}", after=f"s{i + 1}")
    return log


def graded(outcome: str = "pass") -> EpisodeGraded:
    return EpisodeGraded(
        episode_id="e-1",
        agent="ava",
        department="retail",
        task_id="r-1",
        outcome="pass",
        basis=("DB",),
        checks=(Check(name="DB", passed=True),),
        reported=(),
        termination="customer_stop",
        governed=False,
        trajectory="sha256:" + "0" * 64,
    )


class Ctx:
    def __init__(self) -> None:
        self.calls: tuple[CallLogEntry, ...] = ()
        self.problems: Problems = ()
        self.log: Log = ()
        self.reloaded: Log = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a call log of three calls")
def call_log(ctx: Ctx) -> None:
    ctx.calls = three_calls()
    assert chain_problems(ctx.calls, INITIAL) == ()


@when(parsers.parse("the result of call {seq:d} is edited"))
def edit_result(ctx: Ctx, seq: int) -> None:
    entry = ctx.calls[seq]
    edited = entry.model_copy(update={"result": entry.result.model_copy(update={"content": "x"})})
    ctx.calls = (*ctx.calls[:seq], edited, *ctx.calls[seq + 1 :])
    ctx.problems = chain_problems(ctx.calls, INITIAL)


@when(parsers.parse("call {seq:d} claims a different state before it"))
def state_gap(ctx: Ctx, seq: int) -> None:
    rebuilt: tuple[CallLogEntry, ...] = ()
    for entry in ctx.calls:
        before = "forged" if entry.seq == seq else entry.before
        rebuilt = append_call(rebuilt, entry.call, entry.result, before=before, after=entry.after)
    ctx.problems = chain_problems(rebuilt, INITIAL)


@then(parsers.parse("the chain check names call {seq:d}"))
def names_call(ctx: Ctx, seq: int) -> None:
    assert ctx.problems
    assert ctx.problems[0].seq == seq


def opened() -> Log:
    log: Log = add(
        (),
        RunStarted(
            run_id="run-test",
            workspace="commerce-demo",
            profile="local",
            seed=0,
            departments=DEPARTMENTS,
            agents=AGENTS,
            layout=layout(),
        ),
    )
    return add(log, TaskQueued(department="retail", task_id="r-1"))


def started(log: Log) -> Log:
    return add(
        log, EpisodeStarted(agent="ava", department="retail", task_id="r-1", split="train", seed=0)
    )


@given("a run with an open task and no episode started")
def open_task(ctx: Ctx) -> None:
    ctx.log = opened()


@given("a run with an episode that is already graded")
def graded_run(ctx: Ctx) -> None:
    ctx.log = add(started(opened()), graded())


@when("a verdict is recorded for it")
@when("a second verdict is recorded for it")
def record_verdict(ctx: Ctx) -> None:
    ctx.log = add(ctx.log, graded())
    ctx.problems = check(ctx.log)


@when("the episode is started, graded and completed")
def full_episode(ctx: Ctx) -> None:
    log = add(started(ctx.log), graded())
    ctx.log = add(
        log,
        EpisodeCompleted(
            agent="ava", department="retail", task_id="r-1", passed=True, reward_basis=("DB",)
        ),
    )
    ctx.problems = check(ctx.log)


@then(parsers.parse('the log check reports "{code}"'))
def reports(ctx: Ctx, code: str) -> None:
    assert [p.code for p in ctx.problems] == [code]


@then("the log check reports nothing")
def clean(ctx: Ctx) -> None:
    assert ctx.problems == ()


# --- Design note 069: episodes of one task at once, matched by id ----------------------------


def graded_as(episode_id: str) -> EpisodeGraded:
    return graded().model_copy(update={"episode_id": episode_id})


@when(parsers.parse('two episodes of it start with ids "{first}" and "{second}"'))
def two_started(ctx: Ctx, first: str, second: str) -> None:
    for episode_id in (first, second):
        ctx.log = add(
            ctx.log,
            EpisodeStarted(
                agent="ava", department="retail", task_id="r-1", split="validation", seed=0,
                episode_id=episode_id, profile="stub",
            ),
        )  # fmt: skip
    assert check(ctx.log) == ()


@when(parsers.parse('"{episode_id}" is graded and completed before "{other}"'))
def graded_in_turn(ctx: Ctx, episode_id: str, other: str) -> None:
    for name in (episode_id, other):
        ctx.log = add(ctx.log, graded_as(name))
        ctx.log = add(
            ctx.log,
            EpisodeCompleted(
                agent="ava", department="retail", task_id="r-1", passed=True,
                reward_basis=("DB",), episode_id=name,
            ),
        )  # fmt: skip
    ctx.problems = check(ctx.log)


@when(parsers.parse('"{episode_id}" is graded twice'))
def graded_twice(ctx: Ctx, episode_id: str) -> None:
    ctx.log = add(add(ctx.log, graded_as(episode_id)), graded_as(episode_id))
    ctx.problems = check(ctx.log)


@when(parsers.parse('"{episode_id}" is graded'))
def graded_unknown(ctx: Ctx, episode_id: str) -> None:
    ctx.log = add(ctx.log, graded_as(episode_id))
    ctx.problems = check(ctx.log)


@given("an episode start recorded without an id or a profile")
def legacy_start(ctx: Ctx) -> None:
    ctx.log = started(opened())


@when("it is loaded again")
def reload(ctx: Ctx) -> None:
    from habitat_core.events import envelope_json
    from habitat_core.jsonl import Loaded, load

    text = "".join(envelope_json(e) + "\n" for e in ctx.log)
    assert '"episode_id"' not in text
    assert '"profile":"stub"' not in text
    loaded = load(text)
    assert isinstance(loaded, Loaded)
    ctx.problems = check(loaded.log)
    ctx.reloaded = loaded.log


@then("its hash is unchanged")
def hash_unchanged(ctx: Ctx) -> None:
    from habitat_core.events import computed_hash

    assert ctx.problems == ()
    assert [computed_hash(e) for e in ctx.reloaded] == [e.hash for e in ctx.log]
