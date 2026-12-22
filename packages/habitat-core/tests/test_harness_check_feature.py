"""Step definitions for features/harness_check.feature (design note 162: the check of the
processes once an experiment run: its spec, readability, the early signals, stopping early,
the provisional rate and the check's stage of the clock)."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.harness_clock import LoopClock, Tick, loop_clock
from habitat_core.harness_loop import (
    CheckLedger,
    Rate,
    early_signals,
    fired,
    learning_rate,
    strategy_problem,
)
from habitat_core.harness_records import ArmCount, LoopResult, Move, Signal
from habitat_core.lab import EarlySpec, LabSpec, load_lab_spec
from habitat_core.lab_types import JourneyRecord, VisitRecord, VisitVerdict
from habitat_core.plays import (
    broken_visits,
    check_line,
    check_verdicts,
    could_change,
    may_read_broken,
    readable_scenarios,
)

scenarios("../features/harness_check.feature")

START = datetime(2026, 12, 11, 20, 0, tzinfo=UTC)


def minute(value: float) -> datetime:
    return START + timedelta(minutes=value)


@dataclass
class Ctx:
    spec: dict[str, Any] = field(default_factory=dict[str, Any])
    loaded: Any = None
    reference: tuple[int, int] = (0, 0)
    verdicts: tuple[VisitVerdict, ...] = ()
    again: bool = False
    counts: dict[str, list[int]] = field(default_factory=dict[str, list[int]])
    plays: int = 0
    named: tuple[str, ...] = ()
    played: tuple[tuple[JourneyRecord, ...], ...] = ()
    may: bool = False
    result: dict[str, Any] = field(default_factory=dict[str, Any])
    stacked: bool = False
    signals: tuple[Signal, ...] = ()
    problem: str | None = None
    loops: list[tuple[LoopClock | None, list[Move], LoopResult | None]] = field(
        default_factory=list[tuple[LoopClock | None, list[Move], LoopResult | None]]
    )
    rate: Rate | None = None
    ticks: list[Tick] = field(default_factory=list[Tick])
    clock: LoopClock | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _spec(check: dict[str, Any] | None, reference: int | None) -> dict[str, Any]:
    harness: dict[str, Any] = {"agents": ["kai", "dev"]}
    if check is not None:
        harness["check"] = check
    found: dict[str, Any] = {
        "version": 0, "kind": "layers", "subject": "scenarios", "chain": True,
        "seeds": [0, 1, 2], "lab_runner": "claude-code", "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        "harness": harness,
    }  # fmt: skip
    if reference is not None:
        found["reference_plays"] = reference
    return found


# --- B162.1 --------------------------------------------------------------------------------------


@given(parsers.parse("a harness spec with a check of {plays:d} plays and {n:d} reference plays"))
def spec_with(ctx: Ctx, plays: int, n: int) -> None:
    ctx.spec = _spec({"plays": plays}, n)


@given(parsers.parse("a harness spec with a check of {plays:d} plays and no reference plays"))
def spec_without_reference(ctx: Ctx, plays: int) -> None:
    ctx.spec = _spec({"plays": plays}, None)


@given(parsers.parse("a harness spec with a check whose {name} is {value:d}"))
def spec_field(ctx: Ctx, name: str, value: int) -> None:
    check: dict[str, Any] = {"plays": value} if name == "plays" else {"early": {name: value}}
    ctx.spec = _spec(check, 10)


@when("it is loaded")
def loaded(ctx: Ctx) -> None:
    ctx.loaded = load_lab_spec(ctx.spec, "harness.yaml")


@then(parsers.re(r'it is refused at "(?P<name>[^"]+)", saying "(?P<words>[^"]*)"'))
def refused(ctx: Ctx, name: str, words: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    found = [p for p in ctx.loaded if name in p.path]
    assert found, ctx.loaded
    assert any(words in p.message for p in found), found


@then(
    parsers.parse(
        "it loads with a check of {plays:d} plays, {lost:d} lost pairs, {handed:d} more "
        "hand-overs and no stacked signal"
    )
)
def loads(ctx: Ctx, plays: int, lost: int, handed: int) -> None:
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    assert ctx.loaded.harness is not None
    check = ctx.loaded.harness.check
    assert check is not None
    assert (check.plays, check.early.lost, check.early.handed, check.early.stacked) == (
        plays, lost, handed, False,
    )  # fmt: skip


@then("a harness spec without a check is recorded without the field")
def unset() -> None:
    found = load_lab_spec(_spec(None, 3), "harness.yaml")
    assert isinstance(found, LabSpec), found
    assert "check" not in found.model_dump(mode="json")["harness"]


# --- B162.2, B162.3, B162.12 ---------------------------------------------------------------------


def _plays(passed: int, n: int) -> tuple[tuple[JourneyRecord, ...], ...]:
    def play(ok: bool) -> tuple[JourneyRecord, ...]:
        visit = VisitRecord(
            store="airline", task="t1", agent="dev", episode="e", run="r",
            outcome="pass" if ok else "fail",
        )  # fmt: skip
        return (
            JourneyRecord(
                scenario="travel_abroad", journey="j", outcome="pass" if ok else "fail",
                visits=(visit,), seconds=1.0,
            ),
        )  # fmt: skip

    return tuple(play(i < passed) for i in range(n))


@given(parsers.parse("a reference that passed a visit {before:d} of {n:d} plays"))
def reference(ctx: Ctx, before: int, n: int) -> None:
    ctx.reference = (before, n)


@when(parsers.parse("a check of {m:d} plays passes it {after:d} times"))
def checked(ctx: Ctx, m: int, after: int) -> None:
    ctx.verdicts = check_verdicts(_plays(*ctx.reference), _plays(after, m), m)


@then(parsers.parse('its verdict is "{verdict}"'))
def verdict_is(ctx: Ctx, verdict: str) -> None:
    (found,) = ctx.verdicts
    assert found.verdict == verdict, found
    assert found.readable == (verdict != "not_readable")


@then(parsers.parse('the check\'s line reads "{line}"'))
def line_reads(ctx: Ctx, line: str) -> None:
    assert check_line(ctx.verdicts) == line


@then("no visit is broken")
def none_broken(ctx: Ctx) -> None:
    assert [v for v in broken_visits(ctx.verdicts) if v.readable] == []
    assert all(v.verdict != "broken" for v in ctx.verdicts)


@when(parsers.parse("the first {played:d} of {m:d} plays pass it {after:d} times"))
def first_batch(ctx: Ctx, played: int, m: int, after: int) -> None:
    before, n = ctx.reference
    ctx.again = could_change(before, n, after, played, m)


@then(parsers.parse("the visit is {again} in the second batch"))
def played_again(ctx: Ctx, again: str) -> None:
    assert ctx.again == (again == "played")


# --- B162.21 to B162.24 --------------------------------------------------------------------------


def _layout(
    counts: dict[str, list[int]], n: int, only: tuple[str, ...] | None = None
) -> tuple[tuple[JourneyRecord, ...], ...]:
    """`n` plays of the scenarios in `counts`, each visit `s<i>` passing its count's first
    plays; with `only`, those scenarios' journeys."""

    def play(i: int) -> tuple[JourneyRecord, ...]:
        return tuple(
            JourneyRecord(
                scenario=scenario, journey="j", outcome="pass", seconds=1.0,
                visits=tuple(
                    VisitRecord(
                        store=f"s{k}", task="t", agent="a", episode="e", run="r",
                        outcome="pass" if i < passed else "fail",
                    )
                    for k, passed in enumerate(visits)
                ),
            )
            for scenario, visits in counts.items()
            if only is None or scenario in only
        )  # fmt: skip

    return tuple(play(i) for i in range(n))


@given(
    parsers.parse(
        'a reference of {n:d} plays in which "{scenario}" passed its visits "{counts}" times'
    )
)
def reference_of_scenarios(ctx: Ctx, n: int, scenario: str, counts: str) -> None:
    ctx.plays = n
    ctx.counts = {scenario: [int(c) for c in counts.split(",")]}


@given(parsers.parse('in which "{scenario}" passed its visits "{counts}" times'))
def and_scenario(ctx: Ctx, scenario: str, counts: str) -> None:
    ctx.counts[scenario] = [int(c) for c in counts.split(",")]


@when(parsers.parse("the scenarios a check of {m:d} plays is to play are read"))
def scenarios_read(ctx: Ctx, m: int) -> None:
    ctx.named = readable_scenarios(_layout(ctx.counts, ctx.plays), m)


@then(parsers.re(r'they are "(?P<names>[^"]*)"'))
def scenarios_are(ctx: Ctx, names: str) -> None:
    assert list(ctx.named) == [n.strip() for n in names.split(",") if n.strip()]


@when(
    parsers.parse(
        "a check of {m:d} plays plays the scenarios the reference names, every visit passing"
    )
)
def check_named(ctx: Ctx, m: int) -> None:
    reference = _layout(ctx.counts, ctx.plays)
    ctx.named = readable_scenarios(reference, m)
    passing = {scenario: [m] * len(v) for scenario, v in ctx.counts.items()}
    ctx.played = _layout(passing, m, ctx.named) if ctx.named else ()
    ctx.verdicts = check_verdicts(reference, ctx.played, m, whole=True)


@then(parsers.parse('no play of the check holds a journey of "{scenario}"'))
def not_played(ctx: Ctx, scenario: str) -> None:
    assert ctx.played
    assert all(j.scenario != scenario for play in ctx.played for j in play)


@then(parsers.parse('each visit of "{scenario}" is "{verdict}" with {plays:d} plays'))
def each_visit(ctx: Ctx, scenario: str, verdict: str, plays: int) -> None:
    mine = [v for v in ctx.verdicts if v.visit.startswith(f"{scenario}/")]
    assert len(mine) == len(ctx.counts[scenario])
    assert all((v.verdict, v.after_plays, v.readable) == (verdict, plays, False) for v in mine)
    # The reference's order is kept.
    assert [v.visit.partition("/")[0] for v in ctx.verdicts] == [
        scenario for scenario, visits in ctx.counts.items() for _ in visits
    ]


@when(parsers.parse("the reference is to have {want:d} plays and the check {m:d}"))
def reference_lacks(ctx: Ctx, want: int, m: int) -> None:
    before, n = ctx.reference
    ctx.may = may_read_broken(before, n, want, m)


@then(parsers.parse("the visit {may} be readable once the reference is complete"))
def may_be(ctx: Ctx, may: str) -> None:
    assert ctx.may == (may == "may")


@when(parsers.parse('a repeat of {m:d} plays plays only "{scenario}", every visit passing'))
def repeat_only(ctx: Ctx, m: int, scenario: str) -> None:
    reference = _layout(ctx.counts, ctx.plays)
    passing = {name: [m] * len(v) for name, v in ctx.counts.items()}
    ctx.verdicts = check_verdicts(reference, _layout(passing, m, (scenario,)), m)


@then(parsers.parse('its verdicts name only the visits of "{scenario}"'))
def names_only(ctx: Ctx, scenario: str) -> None:
    assert ctx.verdicts
    assert all(v.visit.startswith(f"{scenario}/") for v in ctx.verdicts)


# --- B162.4 --------------------------------------------------------------------------------------


@when(parsers.parse('the strategy "{text}" is checked'))
def strategy_checked(ctx: Ctx, text: str) -> None:
    ctx.problem = strategy_problem(text)


@then(parsers.parse('the strategy is refused, naming "{name}"'))
def strategy_refused(ctx: Ctx, name: str) -> None:
    assert ctx.problem is not None
    assert name in ctx.problem


@then(parsers.parse('the strategy "{text}" may be recorded'))
def strategy_sound(text: str) -> None:
    assert strategy_problem(text) is None


# --- B162.10 -------------------------------------------------------------------------------------


@given(
    parsers.parse(
        "a result whose pinned set passed {pw:d} of 4 with the change and {pwo:d} of 4 without"
    )
)
def pinned(ctx: Ctx, pw: int, pwo: int) -> None:
    ctx.result = {
        "pinned_with": ArmCount(passed=pw, played=4),
        "pinned_without": ArmCount(passed=pwo, played=4),
    }


@given(
    parsers.parse(
        "{lost:d} held-out pairs lost, {hw:d} cases handed to a person with the change and "
        "{hwo:d} without"
    )
)
def pairs(ctx: Ctx, lost: int, hw: int, hwo: int) -> None:
    ctx.result |= {"lost": lost, "handed_with": hw, "handed_without": hwo}


@given("the agent already has an adoption no check covered")
def has_unchecked(ctx: Ctx) -> None:
    ctx.stacked = True


def _result(ctx: Ctx) -> LoopResult:
    return LoopResult.model_validate(
        {"diagnosis": "d", "verdict": "adopted", "text": "", **ctx.result}
    )


@when("the early signals are read with the default thresholds")
def signals_default(ctx: Ctx) -> None:
    ctx.signals = early_signals(_result(ctx), EarlySpec(), stacked=ctx.stacked)


@when("the early signals are read with stacked adoptions as a signal")
def signals_stacked(ctx: Ctx) -> None:
    ctx.signals = early_signals(_result(ctx), EarlySpec(stacked=True), stacked=ctx.stacked)


@then(parsers.re(r'the signals that fired are "(?P<names>[^"]*)"'))
def signals_fired(ctx: Ctx, names: str) -> None:
    assert ", ".join(s.name for s in fired(ctx.signals)) == names


@then("every signal is recorded with the counts it read")
def signals_recorded(ctx: Ctx) -> None:
    assert [s.name for s in ctx.signals] == ["pinned", "lost", "handed", "stacked"]
    assert all(s.read for s in ctx.signals)


# --- B162.16, B162.17 ----------------------------------------------------------------------------


def _loop(ctx: Ctx, points: float, minutes: float, provisional: bool) -> None:
    number = len(ctx.loops)
    began = minute(number * 1000)
    clock = loop_clock(
        [
            Tick(at=began, type="RunStarted"),
            Tick(at=began + timedelta(minutes=minutes), type="MoveMade", tool="run_loop"),
        ]
    )
    result = LoopResult(
        diagnosis="d", verdict="adopted", text="", gain_points=points, provisional=provisional
    )
    move = Move(number=1, tool="run_loop", reason="r")
    ctx.loops.append((clock, [move], result))


@given(parsers.parse("a loop that adopted {points:g} points provisionally in {minutes:g} minutes"))
def adopted_provisionally(ctx: Ctx, points: float, minutes: float) -> None:
    _loop(ctx, points, minutes, True)


@given(
    parsers.parse(
        "a loop that adopted {points:g} points with a run after it in {minutes:g} minutes"
    )
)
def adopted_checked(ctx: Ctx, points: float, minutes: float) -> None:
    _loop(ctx, points, minutes, False)


def _numbers(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in text.split(",") if n.strip())


def _read(ctx: Ctx, ledger: CheckLedger) -> None:
    ctx.rate = learning_rate(
        [
            (clock, moves, ledger.settled(number, result))
            for number, (clock, moves, result) in enumerate(ctx.loops, start=1)
        ]
    )


@when("the rate is read with no check recorded")
def rate_unchecked(ctx: Ctx) -> None:
    _read(ctx, CheckLedger(provisional=tuple(range(1, len(ctx.loops) + 1))))


@when(parsers.re(r'the rate is read with a check that covered loops "(?P<checked>[^"]*)"$'))
def rate_checked(ctx: Ctx, checked: str) -> None:
    _read(
        ctx,
        CheckLedger(provisional=tuple(range(1, len(ctx.loops) + 1)), checked=_numbers(checked)),
    )


@when(
    parsers.re(
        r'the rate is read with a check that covered loops "(?P<checked>[^"]*)" and reverted '
        r'loops "(?P<reverted>[^"]*)"'
    )
)
def rate_reverted(ctx: Ctx, checked: str, reverted: str) -> None:
    _read(
        ctx,
        CheckLedger(
            provisional=tuple(range(1, len(ctx.loops) + 1)), checked=_numbers(checked),
            reverted=_numbers(reverted),
        ),
    )  # fmt: skip


def _rate(ctx: Ctx) -> Rate:
    assert ctx.rate is not None
    return ctx.rate


@then(
    parsers.parse("the verified gain is {gain:g} points and the provisional gain {provisional:g}")
)
def gains(ctx: Ctx, gain: float, provisional: float) -> None:
    assert (_rate(ctx).gain_points, _rate(ctx).provisional_points) == (gain, provisional)


@then(parsers.parse('the rate\'s words say "{words}"'))
def rate_says(ctx: Ctx, words: str) -> None:
    assert words in _rate(ctx).text, _rate(ctx).text


@then(parsers.parse('the rate\'s words do not say "{words}"'))
def rate_silent(ctx: Ctx, words: str) -> None:
    assert words not in _rate(ctx).text


@then(parsers.parse("the rate is {per_hour:g} points an hour"))
def rate_is(ctx: Ctx, per_hour: float) -> None:
    assert _rate(ctx).per_hour == per_hour


@then(parsers.parse("{hits:d} of {loops:d} loops is a hit"))
def hits_are(ctx: Ctx, hits: int, loops: int) -> None:
    assert (_rate(ctx).hits, _rate(ctx).loops) == (hits, loops)


# --- The clock -----------------------------------------------------------------------------------


@given(parsers.parse("a loop whose run starts at minute {at:g}"))
def starts(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="RunStarted"))


@given(parsers.parse("the move {tool} is recorded at minute {at:g}"))
def move(ctx: Ctx, tool: str, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="MoveMade", tool=tool))


@given(parsers.parse("the gate's verdict is recorded at minute {at:g}"))
def verdict(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="LabStepped"))


@given(parsers.parse("a check starts at minute {at:g}"))
def check_starts(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="CheckStarted"))


@given(parsers.parse("a check's plays are recorded at minute {at:g}"))
def check_played(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="CheckPlayed"))


@given(parsers.parse("a run after the adoption is recorded at minute {at:g}"))
def run_after(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="ScenariosRan", purpose="after"))


@given(parsers.parse("the loop's end is recorded at minute {at:g}"))
def ended(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="AgentLoopFinished"))


@when("the clock is read")
def read(ctx: Ctx) -> None:
    ctx.clock = loop_clock(ctx.ticks)


@then(parsers.parse("the stage {stage} is {minutes:g} minutes"))
def stage_is(ctx: Ctx, stage: str, minutes: float) -> None:
    assert ctx.clock is not None
    assert round(ctx.clock.seconds(stage) / 60, 2) == minutes, ctx.clock.stages


@then(parsers.parse("the loop's own minutes are {own:g} and its working minutes {working:g}"))
def own_minutes(ctx: Ctx, own: float, working: float) -> None:
    assert ctx.clock is not None
    assert round(ctx.clock.loop_seconds / 60, 2) == own
    assert round(ctx.clock.work_seconds / 60, 2) == working
