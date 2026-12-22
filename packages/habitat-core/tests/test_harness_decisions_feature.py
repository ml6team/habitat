"""Step definitions for features/harness_decisions.feature (design note 166, part 4: the
deciding moves and when each is legal, the rule's line, the two conditions of "verified" and
the rate that counts verified gains only)."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import CheckPlayed, ResultRecorded
from habitat_core.harness_clock import LoopClock, Tick, loop_clock
from habitat_core.harness_loop import (
    RULE_REVERTS,
    ChangeSetInHand,
    LoopState,
    PlanInHand,
    Rate,
    check_ledger,
    fixed_next,
    gain_state,
    learning_rate,
    legal_moves,
    move_arguments,
    move_problem,
    provisional_reasons,
    rule_line,
)
from habitat_core.harness_records import LoopResult, Move
from habitat_core.lab_types import LabConfig, VisitVerdict

scenarios("../features/harness_decisions.feature")

CHANGE_SET = "sha256:" + "c" * 64
PLAN = "sha256:" + "d" * 64
DIAGNOSIS = "sha256:" + "e" * 64
CONFIG = LabConfig(context="sha256:" + "a" * 64)
START = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
NOT_AT = "4 tasks won, 1 lost of 6, p 0.19, not at 0.10"


@dataclass
class Ctx:
    state: LoopState | None = None
    events: list[Any] = field(default_factory=list[Any])
    rate: Rate | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _state(*, decides: bool, change_set: dict[str, Any] | None = None) -> LoopState:
    held = (
        (
            ChangeSetInHand.model_validate(
                {"record": CHANGE_SET, "diagnosis": DIAGNOSIS, "plan": PLAN, "agent": "kai",
                 **change_set}
            ),
        )
        if change_set is not None
        else ()
    )  # fmt: skip
    return LoopState(
        surveyed=True, diagnosed=True, agents=("kai",), screen=decides, decides=decides,
        plans=(PlanInHand(record=PLAN, diagnosis=DIAGNOSIS, implemented=True),),
        change_sets=held,
    )  # fmt: skip


def _with(ctx: Ctx, **update: Any) -> None:
    assert ctx.state is not None
    ctx.state = ctx.state.model_copy(update=update)


# --- The states ----------------------------------------------------------------------------------


@given("a loop's state without a screen that holds a measured change set")
def without_screen(ctx: Ctx) -> None:
    ctx.state = _state(decides=False, change_set={"trial": "favoured"})


@given("a deciding loop's state that holds a change set written in this loop")
def deciding(ctx: Ctx) -> None:
    ctx.state = _state(decides=True, change_set={})


@given("a deciding loop's state that holds no change set")
def deciding_empty(ctx: Ctx) -> None:
    ctx.state = _state(decides=True)


@given("a deciding loop's state that holds a measured change set")
def deciding_measured(ctx: Ctx) -> None:
    ctx.state = _state(decides=True, change_set={"measured": True, "rule_adopts": True})


@given(parsers.parse("a deciding loop's state that holds a measured change set the rule {would}"))
def deciding_ruled(ctx: Ctx, would: str) -> None:
    ctx.state = _state(
        decides=True, change_set={"measured": True, "rule_adopts": would == "would adopt"}
    )


@given("a deciding loop's state that holds a change set its trial favoured")
def deciding_favoured(ctx: Ctx) -> None:
    ctx.state = _state(decides=True, change_set={"trial": "favoured", "screen": "holds"})


@given("the experiment run's loop 1 adopted, and no check covered it")
def adoption(ctx: Ctx) -> None:
    _with(ctx, adoptions=(1,), unchecked=(1,))


@given("a check was played in this loop")
def checked_here(ctx: Ctx) -> None:
    _with(ctx, checked_here=True)


@given(parsers.parse("the spec's held-out ceilings are {tasks:d} tasks and {replays:d} replays"))
def ceilings(ctx: Ctx, tasks: int, replays: int) -> None:
    _with(ctx, held_out_tasks=tasks, held_out_replays=replays)


@given(parsers.parse('control asks after a check that read "{line}"'))
def asks_after(ctx: Ctx, line: str) -> None:
    _with(ctx, adoptions=(1,), unchecked=(1,), after_check=line)


# --- Legal moves ---------------------------------------------------------------------------------


def _legal(ctx: Ctx) -> dict[str, Any]:
    assert ctx.state is not None
    return {m.move: m for m in legal_moves(ctx.state)}


@then(parsers.parse('the legal moves hold no "{move}"'))
def holds_no(ctx: Ctx, move: str) -> None:
    assert move not in _legal(ctx)


@then(parsers.re(r'the legal moves hold (?P<moves>"[^,]+"(?:, "[^"]+")*(?: and "[^"]+")?)$'))
def holds(ctx: Ctx, moves: str) -> None:
    named = [m.strip(' "') for m in moves.replace(" and ", ", ").split(",")]
    assert set(named) <= set(_legal(ctx)), _legal(ctx).keys()


@then(parsers.parse('the legal moves are "{moves}"'))
def legal_are(ctx: Ctx, moves: str) -> None:
    assert list(_legal(ctx)) == [m.strip() for m in moves.split(",")]


@then(parsers.parse('the move "{move}" is refused, saying "{words}"'))
def refused(ctx: Ctx, move: str, words: str) -> None:
    assert ctx.state is not None
    assert words in (move_problem(move, {"reason": "why"}, ctx.state) or "")


@then(parsers.parse('the move "{move}" of that change set is refused, saying "{words}"'))
def refused_of(ctx: Ctx, move: str, words: str) -> None:
    assert ctx.state is not None
    found = move_problem(move, {"change_set": CHANGE_SET, "reason": "why"}, ctx.state)
    assert words in (found or "")


@then(parsers.parse('the move "{move}" of the change set "{named}" is refused, saying "{words}"'))
def refused_named(ctx: Ctx, move: str, named: str, words: str) -> None:
    assert ctx.state is not None
    found = move_problem(move, {"change_set": named, "reason": "why"}, ctx.state)
    assert words in (found or "")


@then(parsers.parse('the move "{move}" of that change set is made, its reason kept'))
def made_of(ctx: Ctx, move: str) -> None:
    assert ctx.state is not None
    given_ = {"change_set": CHANGE_SET[7:19], "reason": "the reading carries it"}
    assert move_problem(move, given_, ctx.state) is None
    assert move_arguments(move, given_, ctx.state) == {
        "change_set": CHANGE_SET, "reason": "the reading carries it",
    }  # fmt: skip


@then(parsers.parse('the legal move "{move}" says "{words}" and names no "{name}"'))
def says_without(ctx: Ctx, move: str, words: str, name: str) -> None:
    found = _legal(ctx)[move]
    assert words in found.does
    assert name not in found.arguments


@then(parsers.parse('the legal move "{move}" says "{words}" and names "{arguments}"'))
def says_with(ctx: Ctx, move: str, words: str, arguments: str) -> None:
    found = _legal(ctx)[move]
    assert words in found.does
    assert arguments in found.arguments


@then(parsers.parse('the legal move "{move}" says "{words}"'))
def says(ctx: Ctx, move: str, words: str) -> None:
    assert words in _legal(ctx)[move].does


@then(parsers.parse('the words of a deciding screen say "{first}" and "{second}"'))
def screen_says(ctx: Ctx, first: str, second: str) -> None:
    state = _state(decides=True, change_set={})
    found = {m.move: m for m in legal_moves(state)}["screen"].does
    assert first in found
    assert second in found
    plain = _state(decides=False, change_set={}).model_copy(update={"screen": True})
    assert first not in {m.move: m for m in legal_moves(plain)}["screen"].does


def _sizes(text: str) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for item in text.split(","):
        name, _, value = item.strip().partition("=")
        found[name] = int(value) if value else CHANGE_SET
    return found


@then(parsers.parse('a run_loop of that change set is made with the arguments "{arguments}"'))
def run_loop_arguments(ctx: Ctx, arguments: str) -> None:
    assert ctx.state is not None
    assert move_arguments("run_loop", {"change_set": CHANGE_SET}, ctx.state) == _sizes(arguments)


@then(
    parsers.parse(
        "a run_loop of that change set with tasks {tasks:d} and replays {replays:d} is made "
        "with those sizes"
    )
)
def run_loop_sized(ctx: Ctx, tasks: int, replays: int) -> None:
    assert ctx.state is not None
    asked = {"change_set": CHANGE_SET, "tasks": tasks, "replays": replays}
    assert move_arguments("run_loop", asked, ctx.state) == asked  # type: ignore[arg-type]


@then(
    parsers.parse(
        'a run_loop of that change set with {name} {value:d} is refused, saying "{words}"'
    )
)
def run_loop_refused(ctx: Ctx, name: str, value: int, words: str) -> None:
    assert ctx.state is not None
    found = move_problem("run_loop", {"change_set": CHANGE_SET, name: value}, ctx.state)
    assert words.strip() in (found or "")


@then(parsers.parse("the fixed order's next move is \"{move}\", by note 162's rule"))
def next_by_rule(ctx: Ctx, move: str) -> None:
    assert ctx.state is not None
    assert fixed_next(ctx.state) == (move, {"reason": RULE_REVERTS})


@then(parsers.parse('the fixed order\'s next move is "{move}", with the reason "{reason}"'))
def next_with_reason(ctx: Ctx, move: str, reason: str) -> None:
    assert ctx.state is not None
    assert fixed_next(ctx.state) == (move, {"change_set": CHANGE_SET, "reason": reason})


@then(
    parsers.parse("the fixed order's next move is a run_loop of {tasks:d} tasks and {r:d} replays")
)
def next_measures(ctx: Ctx, tasks: int, r: int) -> None:
    assert ctx.state is not None
    assert fixed_next(ctx.state) == (
        "run_loop", {"change_set": CHANGE_SET, "tasks": tasks, "replays": r},
    )  # fmt: skip


# --- "Verified" ----------------------------------------------------------------------------------


def _adopted(ctx: Ctx, loop: int, rule: str | None, points: float = 10.0) -> None:
    more: dict[str, Any] = {}
    if rule is not None:
        adopts = rule == "would adopt"
        more = {
            "decided_by": "lab_agent", "reason": "the reading carries it",
            "rule_adopts": adopts,
            "rule": rule_line(adopts, rule.removeprefix("would not: ")),
        }  # fmt: skip
    result = LoopResult.model_validate(
        {"diagnosis": DIAGNOSIS, "verdict": "adopted", "text": "adopted", "provisional": True,
         "gain_points": points, **more}
    )  # fmt: skip
    ctx.events.append(
        ResultRecorded(
            record=f"sha256:{loop:064d}", loop=loop, experiment="e", experiment_run=1,
            result=result,
        )
    )  # fmt: skip


def _check(ctx: Ctx, kind: str, covers: tuple[int, ...], **more: Any) -> None:
    ctx.events.append(
        CheckPlayed.model_validate(
            {"loop": max((*covers, 1)), "experiment": "e", "experiment_run": 1, "kind": kind,
             "covers": covers, "config": CONFIG, "reference_plays": 10, "in_effect": CONFIG,
             **more}
        )
    )  # fmt: skip


BROKEN = VisitVerdict.model_validate(
    {
        "visit": "shopping_trip/airline",
        "before": 8,
        "before_plays": 10,
        "after": 1,
        "after_plays": 5,
        "verdict": "broken",
        "p_lower": 0.01,
        "p_higher": 0.99,
    }
)


@given(parsers.parse("loop {n:d} adopted a change set the rule {rule}, gaining {points:g} points"))
def adopted_gaining(ctx: Ctx, n: int, rule: str, points: float) -> None:
    _adopted(ctx, n, rule if rule == "would adopt" else f"would not: {NOT_AT}", points)


@given(parsers.parse("loop {n:d} adopted a change set the rule {rule}"))
def adopted(ctx: Ctx, n: int, rule: str) -> None:
    _adopted(ctx, n, rule.strip())


@given(parsers.parse("loop {n:d} adopted a change set by the gate, with no rule's line"))
def adopted_by_gate(ctx: Ctx, n: int) -> None:
    _adopted(ctx, n, None)


@given("no check covered it")
def no_check(ctx: Ctx) -> None:
    del ctx


@given("a check covered it with no visit broken")
@given("a later check covered it with no visit broken")
def covered(ctx: Ctx) -> None:
    _check(ctx, "end", (1,), checked=(1,), text="every readable visit held")


@given("a check covered both with no visit broken")
def covered_both(ctx: Ctx) -> None:
    _check(ctx, "end", (1, 2), checked=(1, 2), text="every readable visit held")


@given(parsers.parse('a check read "{line}" and it was kept'))
def kept(ctx: Ctx, line: str) -> None:
    _check(ctx, "end", (1,), broken=(BROKEN,), text=line)


@given(parsers.parse('a check read "{line}" and it was reverted'))
def reverted(ctx: Ctx, line: str) -> None:
    _check(ctx, "end", (1,), broken=(BROKEN,), text=line)
    _check(ctx, "repeat", (), withdrawn=1, reverted=(1,), text="every readable visit held")


@given(parsers.parse('the lab agent reverted it, saying "{reason}"'))
def reverted_by_agent(ctx: Ctx, reason: str) -> None:
    _check(
        ctx, "revert", (), withdrawn=1, reverted=(1,), reason=reason,
        text=f"reverted by the lab agent: {reason}",
    )  # fmt: skip


def _results(ctx: Ctx) -> list[ResultRecorded]:
    return [e for e in ctx.events if isinstance(e, ResultRecorded)]


@then(parsers.parse('loop {n:d}\'s gain is "{state}"'))
def gain_is(ctx: Ctx, n: int, state: str) -> None:
    result = next(r.result for r in _results(ctx) if r.loop == n)
    found = gain_state(n, result, check_ledger(ctx.events))
    assert found is not None
    assert found.text == state.strip()


def _clock(minutes: float) -> LoopClock:
    clock = loop_clock(
        [
            Tick(at=START, type="RunStarted"),
            Tick(at=START + timedelta(minutes=minutes), type="MoveMade", tool="adopt"),
        ]
    )
    assert clock is not None
    return clock


def _rate(ctx: Ctx, reasons: bool) -> None:
    ledger = check_ledger(ctx.events)
    found = [(r.loop, ledger.settled(r.loop, r.result)) for r in _results(ctx)]
    moves = [Move(number=1, tool="adopt", reason="r", tokens=1000)]
    ctx.rate = learning_rate(
        [(_clock(30), moves, result) for _, result in found],
        provisional_reasons([(r.loop, r.result) for r in _results(ctx)], ledger)
        if reasons else (),
    )  # fmt: skip


@when("the rate of the two loops is read with the reasons")
@when("the rate of the loop is read with the reasons")
def rate_with(ctx: Ctx) -> None:
    _rate(ctx, True)


@when("the rate of the loop is read without reasons")
def rate_without(ctx: Ctx) -> None:
    _rate(ctx, False)


@then(
    parsers.parse("its verified gain is {gain:g} points and its provisional gain {provisional:g}")
)
def gains(ctx: Ctx, gain: float, provisional: float) -> None:
    assert ctx.rate is not None
    assert (ctx.rate.gain_points, ctx.rate.provisional_points) == (gain, provisional)


@then(parsers.parse('its words say "{words}"'))
def rate_says(ctx: Ctx, words: str) -> None:
    assert ctx.rate is not None
    assert words in ctx.rate.text


@then(parsers.parse('the rule\'s line of a reading it would adopt is "{line}"'))
def line_adopts(line: str) -> None:
    assert rule_line(True) == line


@then(parsers.parse('of one it would not, for "{why}", "{line}"'))
def line_not(why: str, line: str) -> None:
    assert rule_line(False, why) == line
