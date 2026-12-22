"""Step definitions for features/memory.feature (design note 033)."""

from itertools import pairwise

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.allocation import validate_plan
from habitat_core.events import CandidateProposed, Log, MemoryRecorded, PlanMade
from habitat_core.floor import Emit, Planned, Tick, step
from habitat_core.floor_types import Memory, PlanBlock, PlanReply, make_memory, minutes_of
from habitat_core.floor_view import floor_view
from habitat_core.memory import expected_pass, importance, retrieve, streams
from tests.floors import DEPARTMENTS, as_log, opened, run_day, settings

scenarios("memory.feature")

BADGES = ("retail", "airline")


class Ctx:
    def __init__(self) -> None:
        self.reason: str | None = None
        self.emitted: tuple[Emit, ...] = ()
        self.expected = 0.0
        self.importance = 0
        self.memories: list[Memory] = []
        self.ranked: tuple[Memory, ...] = ()
        self.log: Log = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("an agent with the retail and airline badges at 10:00")
def ten_o_clock(ctx: Ctx) -> None:
    pass


def _blocks(*pairs: tuple[str, str]) -> tuple[PlanBlock, ...]:
    return tuple(PlanBlock(department=d, until=u) for d, u in pairs)


PLANS = {
    "times out of order": _blocks(("retail", "13:00"), ("airline", "12:00")),
    "seven blocks": _blocks(*((d, f"{11 + i}:00") for i, d in enumerate(["retail"] * 7))),
    "a block before now": _blocks(("retail", "09:30"), ("airline", "17:00")),
}


@when("a plan naming telecom is validated")
def telecom_plan(ctx: Ctx) -> None:
    blocks = _blocks(("telecom", "12:00"), ("retail", "17:00"))
    ctx.reason = validate_plan(blocks, BADGES, minutes_of("10:00"), minutes_of("17:00"))
    world = opened("self_organised", settings(rates=dict.fromkeys(DEPARTMENTS, 0.0))).world
    for _ in range(60):
        world = step(world, Tick()).world
    reply = PlanReply(blocks=blocks, planner="agent.ava.plan")
    ctx.emitted = step(world, Planned(agent="ava", trigger="day_start", reply=reply)).emitted


@when(parsers.parse("a plan with {problem} is validated"))
def bad_plan(ctx: Ctx, problem: str) -> None:
    ctx.reason = validate_plan(PLANS[problem], BADGES, minutes_of("10:00"), minutes_of("17:00"))


@then("it is refused because telecom is not one of its badges")
def not_badge(ctx: Ctx) -> None:
    assert ctx.reason == "telecom is not one of its badges"


@then(parsers.parse("it is refused because of {reason}"))
def refused_because(ctx: Ctx, reason: str) -> None:
    assert ctx.reason == reason


@then("the rule plan is used and recorded as not valid")
def rule_used(ctx: Ctx) -> None:
    made = next(e.payload for e in ctx.emitted if isinstance(e.payload, PlanMade))
    assert not made.valid
    assert made.reason == "telecom is not one of its badges"
    assert {b.department for b in made.blocks} <= set(BADGES)
    assert made.planner == "agent.ava.plan"


@given("a self-organised floor where no trigger fires after the day's start")
def quiet_floor(ctx: Ctx) -> None:
    ctx.emitted = run_day("self_organised", settings(rates=dict.fromkeys(DEPARTMENTS, 0.0)))[1]


@given("a self-organised floor whose queues shift every few minutes")
def busy_floor(ctx: Ctx) -> None:
    rates = {"retail": 10.0, "telecom": 8.0, "airline": 8.0, "banking_knowledge": 8.0}
    ctx.emitted = run_day("self_organised", settings(flooded=True, rates=rates))[1]


@when("a day runs")
def day_runs(ctx: Ctx) -> None:
    assert ctx.emitted


def _plans(emitted: tuple[Emit, ...]) -> dict[str, list[PlanMade]]:
    found: dict[str, list[PlanMade]] = {}
    for e in emitted:
        if isinstance(e.payload, PlanMade):
            found.setdefault(e.payload.agent, []).append(e.payload)
    return found


@then("each agent is asked for exactly one plan")
def one_plan(ctx: Ctx) -> None:
    plans = _plans(ctx.emitted)
    assert len(plans) == 12
    assert all(len(p) == 1 and p[0].trigger == "day_start" for p in plans.values())


@then("no agent is asked for more than three re-plans")
def three_replans(ctx: Ctx) -> None:
    plans = _plans(ctx.emitted)
    replans = [p for made in plans.values() for p in made if p.trigger == "queue_shift"]
    assert replans, "the busy floor should provoke at least one re-plan"
    assert all(sum(p.trigger == "queue_shift" for p in made) <= 3 for made in plans.values())


@then("no two of an agent's plans are less than 30 minutes apart")
def thirty_apart(ctx: Ctx) -> None:
    for made in _plans(ctx.emitted).values():
        minutes = [p.minute for p in made]
        assert all(b - a >= 30 for a, b in pairwise(minutes))


@given(parsers.parse("an agent whose expected pass rate in retail is {rate:f}"))
def expected(ctx: Ctx, rate: float) -> None:
    ctx.expected = expected_pass(3, 0)
    assert ctx.expected == pytest.approx(rate)


@when(parsers.parse("a case {outcome} and the agent {handed} handed off"))
def a_case(ctx: Ctx, outcome: str, handed: str) -> None:
    ctx.importance = importance(ctx.expected, outcome == "passes", handed == "has")


@then(parsers.parse("the observation's importance is {value:d}"))
def importance_is(ctx: Ctx, value: int) -> None:
    assert ctx.importance == value


def _memory(text: str, minute: int, weight: int) -> Memory:
    return make_memory("ava", "observation", text, minute=minute, importance=weight)


@given("two memories equal but for their age")
def by_age(ctx: Ctx) -> None:
    ctx.memories = [
        _memory("airline task 3 passed", 10, 5),
        _memory("airline task 3 passed", 200, 5),
    ]
    ctx.ranked = retrieve(ctx.memories, "airline", now=300, k=2)


@then("the newer is retrieved first")
def newer_first(ctx: Ctx) -> None:
    assert ctx.ranked[0].minute == 200


@given("two memories equal but for their importance")
def by_weight(ctx: Ctx) -> None:
    ctx.memories = [
        _memory("airline task 3 failed", 50, 2),
        _memory("airline task 4 failed", 50, 9),
    ]
    ctx.ranked = retrieve(ctx.memories, "airline failed", now=300, k=2)


@then("the more important is retrieved first")
def important_first(ctx: Ctx) -> None:
    assert ctx.ranked[0].importance == 9


@given("a memory about retail and one about airline, equal otherwise")
def by_topic(ctx: Ctx) -> None:
    ctx.memories = [_memory("airline queue long", 50, 5), _memory("retail queue long", 50, 5)]


@when(parsers.parse('memories are retrieved for "{query}"'))
def retrieved_for(ctx: Ctx, query: str) -> None:
    ctx.ranked = retrieve(ctx.memories, query, now=60, k=2)


@then("the retail memory is retrieved first")
def retail_first(ctx: Ctx) -> None:
    assert ctx.ranked[0].text.startswith("retail")


@given(parsers.parse("an agent whose memories sum to an importance of {total:d}"))
def heavy_memories(ctx: Ctx, total: int) -> None:
    emitted = run_day("fixed", settings(rates=dict.fromkeys(DEPARTMENTS, 0.0)))[1]
    extra = tuple(
        Emit(MemoryRecorded(agent="ava", memory=_memory(f"retail task {i} failed", i, 10)))
        for i in range(total // 10)
    )
    ctx.log = as_log((*emitted, *extra))


@when("the floor is projected")
def projected(ctx: Ctx) -> None:
    assert ctx.log


@then("the agent is marked reflection due")
def reflection(ctx: Ctx) -> None:
    ava = next(a for a in floor_view(ctx.log).agents if a.id == "ava")
    assert ava.reflection_due
    assert ava.importance >= 150


@then("no learning round is recorded")
def no_round(ctx: Ctx) -> None:
    assert not any(isinstance(e.payload, CandidateProposed) for e in ctx.log)


@given("a self-organised day's log")
def self_organised_log(ctx: Ctx) -> None:
    ctx.log = as_log(run_day("self_organised", settings(flooded=True))[1])


@when("the memory streams are projected twice")
def twice(ctx: Ctx) -> None:
    ctx.memories = [m for ms in streams(ctx.log).values() for m in ms]


@then("they are equal and every memory is a recorded event")
def equal_streams(ctx: Ctx) -> None:
    assert streams(ctx.log) == streams(tuple(ctx.log))
    recorded = [e.payload.memory for e in ctx.log if isinstance(e.payload, MemoryRecorded)]
    assert sorted(m.id for m in ctx.memories) == sorted(m.id for m in recorded)
    assert {m.kind for m in recorded} == {"observation", "plan"}


def test_rule_plan_keeps_badges() -> None:
    emitted = run_day("self_organised", settings(flooded=True))[1]
    for made in (e.payload for e in emitted if isinstance(e.payload, PlanMade)):
        assert made.valid
        assert made.planner == "rule"
