"""Step definitions for features/mechanism.feature (design note 173, experiment C). Pure."""

from dataclasses import dataclass, field

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.classes import class_targets
from habitat_core.lab_types import (
    AgentPieces,
    LabConfig,
    LocatedTurn,
    TurnKind,
    VisitFailure,
    VisitRecord,
)
from habitat_core.mechanism import (
    Arm,
    MechanismArm,
    MechanismReading,
    MechanismSpec,
    MechanismTarget,
    Priced,
    arm_problem,
    arms_of,
    by_family,
    chosen,
    handoff_line,
    in_flight,
    missing,
    pilot_of,
    priced,
    reading,
    stale,
    stop_minutes,
)

scenarios("../features/mechanism.feature")

KINDS: dict[str, TurnKind] = {"transfer": "transfer", "write": "wrong_write",
                              "tool error": "tool_error"}  # fmt: skip


def _visit(
    task: str, outcome: str, kind: TurnKind | None = None, handovers: int = 0
) -> VisitRecord:
    return VisitRecord(
        store="airline", task=task, agent="dev", episode=f"e{task}", run="source",
        outcome=outcome,  # type: ignore[arg-type]
        handovers=handovers,
        failure=VisitFailure(agent="dev", turn=LocatedTurn(kind=kind, action=1, turn=1, text="x"))
        if kind is not None else None,
    )  # fmt: skip


@dataclass
class Ctx:
    start: LabConfig = field(default_factory=LabConfig)
    problem: str | None = None
    arms: tuple[MechanismArm, ...] = ()
    visits: list[VisitRecord] = field(default_factory=list[VisitRecord])
    parts: dict[str, str] = field(default_factory=dict[str, str])
    targets: tuple[MechanismTarget, ...] = ()
    spec: MechanismSpec | None = None
    priced: Priced | None = None
    plays: dict[Arm, dict[tuple[str, int], VisitRecord]] = field(
        default_factory=dict[Arm, dict[tuple[str, int], VisitRecord]]
    )
    read: MechanismReading | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('a start whose Dev has context "{context}" and setting "{harness}"'))
def a_start(ctx: Ctx, context: str, harness: str) -> None:
    ctx.start = LabConfig().with_pieces("dev", AgentPieces(context=context, harness=harness))


@when(parsers.parse('C is asked for context "{context}" and setting "{harness}"'))
def asked(ctx: Ctx, context: str, harness: str) -> None:
    ctx.problem = arm_problem(ctx.start, "dev", context, harness)
    if ctx.problem is None:
        ctx.arms = arms_of(ctx.start, "dev", context, harness)


@then(parsers.parse('it is refused with "{words}"'))
def refused(ctx: Ctx, words: str) -> None:
    assert ctx.problem == words


@then(parsers.parse('the arms are "{words}"'))
def the_arms(ctx: Ctx, words: str) -> None:
    said = ", ".join(
        f"{a.arm} {a.config.pieces('dev').context} {a.config.pieces('dev').harness}"
        for a in ctx.arms
    )
    assert said == words


@given(
    parsers.parse(
        "Dev's survey: task {a} failed at a {ka}, task {b} failed at a {kb}, task {c} failed "
        "at a {kc}"
    )
)
def survey_three(ctx: Ctx, a: str, ka: str, b: str, kb: str, c: str, kc: str) -> None:
    ctx.visits += [_visit(t, "fail", KINDS[k]) for t, k in ((a, ka), (b, kb), (c, kc))]


@given(parsers.parse("task {a} failed at a {ka}, task {b} failed at a {kb}"))
def survey_two(ctx: Ctx, a: str, ka: str, b: str, kb: str) -> None:
    ctx.visits += [_visit(t, "fail", KINDS[k]) for t, k in ((a, ka), (b, kb))]


@given(parsers.parse("task {a} passed and handed over, task {b} passed"))
def survey_passed(ctx: Ctx, a: str, b: str) -> None:
    ctx.visits += [_visit(a, "pass", handovers=1), _visit(b, "pass")]


@given(parsers.parse("task {task} is held out and the others are learning tasks"))
def held_out(ctx: Ctx, task: str) -> None:
    ctx.parts = {v.task: "held_out" if v.task == task else "learning" for v in ctx.visits}


@given("every task is a learning task")
def all_learning(ctx: Ctx) -> None:
    ctx.parts = {v.task: "learning" for v in ctx.visits}


@when("C chooses its tasks")
def choose(ctx: Ctx) -> None:
    ctx.targets = chosen(ctx.visits, class_targets(ctx.visits), ctx.parts, frozenset(), 6)


def _tasks(ts: tuple[MechanismTarget, ...]) -> list[str]:
    return [t.target.task for t in ts]


@then(parsers.parse("it plays tasks {a} and {b} and never task {c}"))
def plays_not(ctx: Ctx, a: str, b: str, c: str) -> None:
    assert sorted(_tasks(ctx.targets)) == sorted([a, b])
    assert c not in _tasks(ctx.targets)


@then(parsers.parse('the families missing are "{words}"'))
def families_missing(ctx: Ctx, words: str) -> None:
    assert ", ".join(missing(ctx.targets)) == words


@then(parsers.parse('with no play read the handoff line reads "{words}"'))
def no_handoff(ctx: Ctx, words: str) -> None:
    assert handoff_line(by_family({}, ctx.targets)) == words


@then(parsers.parse('the families read "{words}"'))
def families(ctx: Ctx, words: str) -> None:
    said = ", ".join(
        f"{t.target.task} {t.family}" for t in sorted(ctx.targets, key=lambda t: t.target.task)
    )
    assert said == words


@then(parsers.parse("the pilot plays tasks {a}, {b} and {c}"))
def the_pilot(ctx: Ctx, a: str, b: str, c: str) -> None:
    assert sorted(_tasks(pilot_of(ctx.targets, 1))) == sorted([a, b, c])


@given(
    parsers.parse(
        "a budget of {budget:d} minutes with {check:d} reserved for the check and at most "
        "{replicates:d} replicates"
    )
)
def budget(ctx: Ctx, budget: int, check: int, replicates: int) -> None:
    ctx.spec = MechanismSpec(
        agent="dev", source="s", context="c", harness="h", budget_minutes=budget,
        check_minutes=check, replicates=replicates,
    )  # fmt: skip


@when(parsers.parse("a pilot of {plays:d} plays takes {minutes:d} minutes for {tasks:d} tasks"))
def pilot_prices(ctx: Ctx, plays: int, minutes: int, tasks: int) -> None:
    assert ctx.spec is not None
    ctx.priced = priced(ctx.spec, tasks, plays, minutes)


@then(
    parsers.parse(
        "a play costs {per:d} minutes, a round {round_:d} minutes, and the cap is {cap:d} "
        "replicates"
    )
)
def costs(ctx: Ctx, per: int, round_: int, cap: int) -> None:
    assert ctx.priced is not None
    assert (ctx.priced.per_play, ctx.priced.round_minutes, ctx.priced.cap) == (per, round_, cap)


@then(parsers.parse("C stops with no verdict past {minutes:d} minutes"))
def stops_past(ctx: Ctx, minutes: int) -> None:
    assert ctx.priced is not None
    assert stop_minutes(ctx.priced.expected) == minutes


def _pairs(ctx: Ctx, n: int, won: int, lost: int) -> None:
    """`n` tasks, each one pair: every component arm wins the first `won` and loses the next
    `lost`; the arms without the change agree."""
    tasks = [str(t) for t in range(1, n + 1)]
    ctx.targets = tuple(
        MechanismTarget(target=class_targets([_visit(t, "fail", "transfer")])[0], family="denial")
        for t in tasks
    )  # fmt: skip
    base = {(t, 1): _visit(t, "pass" if won <= i < won + lost else "fail") for i, t in
            enumerate(tasks)}  # fmt: skip
    arm = {(t, 1): _visit(t, "pass" if i < won else "fail") for i, t in enumerate(tasks)}
    ctx.plays = {"unchanged": base, "unchanged again": dict(base), "context alone": arm,
                 "setting alone": dict(arm), "both": dict(arm)}  # fmt: skip


@given(parsers.parse("{n:d} pairs where each component arm won {won:d} and lost {lost:d}"))
def pairs(ctx: Ctx, n: int, won: int, lost: int) -> None:
    _pairs(ctx, n, won, lost)


@given(parsers.parse("the arm without the change again differs on {k:d} of the {n:d} pairs"))
def again_differs(ctx: Ctx, k: int, n: int) -> None:
    base = ctx.plays["unchanged"]
    keys = sorted(base)[:k]
    ctx.plays["unchanged again"] = {
        key: _visit(key[0], "fail" if v.outcome == "pass" else "pass") if key in keys else v
        for key, v in base.items()
    }
    assert len(base) == n


@given(
    parsers.parse(
        "handoff task {task} passed without the change in {n:d} plays and failed in all {m:d} "
        "under both setting arms"
    )
)
def handoff_lost(ctx: Ctx, task: str, n: int, m: int) -> None:
    ctx.targets = (MechanismTarget(target=class_targets([_visit(task, "pass")])[0],
                                   family="handoff"),)  # fmt: skip
    passed = {(task, r): _visit(task, "pass", handovers=1) for r in range(1, n + 1)}
    failed = {(task, r): _visit(task, "fail", "transfer") for r in range(1, m + 1)}
    ctx.plays = {"unchanged": passed, "unchanged again": dict(passed),
                 "context alone": dict(passed), "setting alone": failed,
                 "both": dict(failed)}  # fmt: skip


@when(parsers.parse("C reads round {number:d} of {cap:d}"))
def reads(ctx: Ctx, number: int, cap: int) -> None:
    ctx.read = reading(ctx.plays, ctx.targets, number, cap=cap, minutes=10, stop_at=555)


@when(
    parsers.parse(
        "C reads round {number:d} of {cap:d} at {minutes:d} minutes with its stop at {stop:d} "
        "minutes"
    )
)
def reads_late(ctx: Ctx, number: int, cap: int, minutes: int, stop: int) -> None:
    ctx.read = reading(ctx.plays, ctx.targets, number, cap=cap, minutes=minutes, stop_at=stop)


@then("no ending is read")
def no_ending(ctx: Ctx) -> None:
    assert ctx.read is not None
    assert ctx.read.ending is None


@then(parsers.parse('the context alone reads "{first}" and "{second}"'))
def context_words(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.read is not None
    found = next(c for c in ctx.read.contrasts if c.arm == "context alone")
    assert found.words == (first, second)


@then(parsers.parse('the ending reads "{words}"'))
def the_ending(ctx: Ctx, words: str) -> None:
    assert ctx.read is not None
    assert ctx.read.ending == words


@then(parsers.parse("the serving noise reads {k:d} of {n:d} pairs, a share of {share:f}"))
def noise(ctx: Ctx, k: int, n: int, share: float) -> None:
    assert ctx.read is not None
    assert (ctx.read.noise.won + ctx.read.noise.lost, ctx.read.noise.pairs) == (k, n)
    assert ctx.read.disagree == share


@then(parsers.parse('the handoff line starts with "{words}"'))
def handoff_starts(ctx: Ctx, words: str) -> None:
    assert ctx.read is not None
    assert ctx.read.handoff.startswith(words), ctx.read.handoff


@dataclass
class Flight:
    intervals: list[tuple[float, float]] = field(default_factory=list[tuple[float, float]])


@pytest.fixture
def flight() -> Flight:
    return Flight()


@given(
    parsers.parse(
        "plays in flight from minute {a:d} to {b:d} and {c:d} to {d:d} in one attempt, and from "
        "minute {e:d} to {f:d} in the next"
    )
)
def plays_in_flight(flight: Flight, a: int, b: int, c: int, d: int, e: int, f: int) -> None:
    flight.intervals = [(a * 60.0, b * 60.0), (c * 60.0, d * 60.0), (e * 60.0, f * 60.0)]


@then(parsers.parse("the round was in flight for {minutes:d} minutes"))
def was_in_flight(flight: Flight, minutes: int) -> None:
    assert in_flight(flight.intervals) == minutes * 60


@then(
    parsers.parse(
        "the price is stale against a pilot in flight for {long:d} minutes, and not against one "
        "of {near:f}"
    )
)
def price_stale(ctx: Ctx, long: int, near: float) -> None:
    assert ctx.priced is not None
    assert stale(ctx.priced, long)
    assert not stale(ctx.priced, near)
