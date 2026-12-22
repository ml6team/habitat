"""Step definitions for features/adoption_error_rate.feature (design note 157 §1, §2, §3, §5)."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.lab import LabSpec, load_lab_spec
from habitat_core.lab_types import (
    JourneyRecord,
    LocatedTurn,
    ScreenPoint,
    VisitRecord,
    VisitVerdict,
)
from habitat_core.plays import (
    broken_visits,
    learning_shows,
    play_range,
    visit_passes,
    visit_verdicts,
)
from habitat_core.scenarios import replay_target, replay_verdict

scenarios("../features/adoption_error_rate.feature")


@dataclass
class Ctx:
    spec: dict[str, Any] = field(default_factory=dict[str, Any])
    loaded: Any = None
    changed: list[VisitRecord] = field(default_factory=list[VisitRecord])
    unchanged: list[VisitRecord] = field(default_factory=list[VisitRecord])
    result: Any = None
    points: list[ScreenPoint] = field(default_factory=list[ScreenPoint])
    before: list[list[JourneyRecord]] = field(default_factory=list[list[JourneyRecord]])
    after: list[list[JourneyRecord]] = field(default_factory=list[list[JourneyRecord]])
    verdicts: tuple[VisitVerdict, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- B157.1, B157.2: the spec --------------------------------------------------------------------


def _spec(subject: str | None = "scenarios", **more: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "version": 0,
        "kind": "layers",
        "seeds": [0, 1],
        "chain": True,
        "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        **more,
    }
    if subject is not None:
        spec["subject"] = subject
    else:
        spec["agent"] = "gus"
        spec["departments"] = ["retail"]
    return spec


@given(parsers.parse("a scenarios spec whose screen replays each visit {k:d} times"))
def replays_spec(ctx: Ctx, k: int) -> None:
    ctx.spec = _spec(screen={"variants": 3, "asks": 10, "visit_replays": k})


@given(parsers.parse("a spec with {plays:d} reference plays whose subject is {subject}"))
def reference_spec(ctx: Ctx, plays: int, subject: str) -> None:
    ctx.spec = _spec(None if subject == "none" else subject, reference_plays=plays)


@given(
    parsers.parse(
        'a scenarios spec with {plays:d} reference plays and a starting checkpoint named "{run}"'
    )
)
def named_spec(ctx: Ctx, plays: int, run: str) -> None:
    ctx.spec = _spec(reference_plays=plays, starting_checkpoint=run)


@when("it is loaded")
def load(ctx: Ctx) -> None:
    ctx.loaded = load_lab_spec(ctx.spec, "experiments/x.yaml")


@then(parsers.parse('it is refused, naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    assert any(name in problem.path for problem in ctx.loaded), ctx.loaded


@then(parsers.parse("it loads with {k:d} visit replays"))
def loads_replays(ctx: Ctx, k: int) -> None:
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    assert ctx.loaded.visit_replays == k


@then(parsers.parse("it loads with {plays:d} reference plays and that starting checkpoint"))
def loads_reference(ctx: Ctx, plays: int) -> None:
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    assert ctx.loaded.reference_plays == plays
    assert ctx.loaded.starting_checkpoint == "exp-noise-layers-s0"


# --- B157.4 to B157.7: the rule and the margin ---------------------------------------------------


def _visit(outcome: str, seconds: float, n: int, *, store: str = "retail") -> VisitRecord:
    return VisitRecord(
        store=store, task="t", agent="jun", episode=f"e{n}-{outcome}", run="r", outcome=outcome,  # type: ignore[arg-type]
        seconds=seconds,
    )  # fmt: skip


def _pairs(
    ctx: Ctx, *, won: int, lost: int, both: int, neither: int, mine: float, theirs: float
) -> None:
    """Replays paired in order: `won` pairs the change passed alone, `lost` the start passed
    alone, `both` both passed and `neither` neither."""
    shapes = ["PF"] * won + ["FP"] * lost + ["PP"] * both + ["FF"] * neither
    ctx.changed = [_visit("pass" if s[0] == "P" else "fail", mine, n) for n, s in enumerate(shapes)]
    ctx.unchanged = [
        _visit("pass" if s[1] == "P" else "fail", theirs, n) for n, s in enumerate(shapes)
    ]


@given(
    "visit replays where the change won 3 pairs and lost none of 3, at 300 s a visit in each arm"
)
def three_won(ctx: Ctx) -> None:
    _pairs(ctx, won=3, lost=0, both=0, neither=0, mine=300, theirs=300)


@given("visit replays of 20 where the change won 4 pairs and lost 2, at 300 s a visit in each arm")
def four_two(ctx: Ctx) -> None:
    _pairs(ctx, won=4, lost=2, both=5, neither=9, mine=300, theirs=300)


@given(
    parsers.parse(
        "visit replays of 20 where the change won 8 pairs and lost 1, the change at {mine:d} s a "
        "visit and the start at {theirs:d} s"
    )
)
def eight_one(ctx: Ctx, mine: int, theirs: int) -> None:
    _pairs(ctx, won=8, lost=1, both=4, neither=7, mine=mine, theirs=theirs)


@given(
    parsers.parse(
        "visit replays of 20 where neither arm won a pair, the change at {mine:d} s a visit and "
        "the start at {theirs:d} s"
    )
)
def tied(ctx: Ctx, mine: int, theirs: int) -> None:
    _pairs(ctx, won=0, lost=0, both=10, neither=10, mine=mine, theirs=theirs)


@when(parsers.parse("they are judged for the {route} route with a margin of {margin:f}"))
def judged(ctx: Ctx, route: str, margin: float) -> None:
    ctx.result = replay_verdict(ctx.changed, ctx.unchanged, route, margin=margin)  # type: ignore[arg-type]


@then(parsers.parse('the change is not adopted, and the words read "{words}"'))
def not_adopted(ctx: Ctx, words: str) -> None:
    assert not ctx.result.adopted
    assert ctx.result.text == words


@then(parsers.parse('the change is adopted, and the words read "{words}"'))
def adopted(ctx: Ctx, words: str) -> None:
    assert ctx.result.adopted
    assert ctx.result.text == words


# --- B157.8: one target --------------------------------------------------------------------------


def _point(scenario: str, store: str, n: int) -> ScreenPoint:
    return ScreenPoint(
        episode=f"e{n}", department=store, task_id="t", seed=0, failure=True,
        turn=LocatedTurn(kind="missing_write", action=4, turn=9), run="r",
        journey=f"{scenario}~j{n}", visit=0, agent="jun",
    )  # fmt: skip


@given("failure points at the Shop's shopping trip twice, then the Airline's cancelled trip")
def three_points(ctx: Ctx) -> None:
    ctx.points = [
        _point("shopping_trip", "retail", 1),
        _point("shopping_trip", "retail", 2),
        _point("cancelled_trip", "airline", 3),
    ]


@when("the step's replay target is chosen")
def choose(ctx: Ctx) -> None:
    ctx.result = replay_target(ctx.points)


@then("it is the Shop's shopping trip alone")
def shop_alone(ctx: Ctx) -> None:
    assert [(t.scenario, t.store) for t in ctx.result] == [("shopping_trip", "retail")]


# --- B157.19: the four words ---------------------------------------------------------------------


def _plays(passed: int, of: int, *, store: str = "telecom") -> list[list[JourneyRecord]]:
    """`of` plays of one visit, the first `passed` of them passing."""
    return [
        [
            JourneyRecord(
                scenario="travel_abroad", journey=f"travel_abroad~p{n}",
                outcome="pass" if n < passed else "fail",
                visits=(_visit("pass" if n < passed else "fail", 300, n, store=store),),
            )
        ]
        for n in range(of)
    ]  # fmt: skip


@given(
    parsers.parse(
        "a visit passed in {before:d} of {n:d} earlier plays and {after:d} of {m:d} later ones"
    )
)
def passed_in(ctx: Ctx, before: int, n: int, after: int, m: int) -> None:
    ctx.before, ctx.after = _plays(before, n), _plays(after, m)


@when("the two are compared")
def compared(ctx: Ctx) -> None:
    ctx.verdicts = visit_verdicts(ctx.before, ctx.after)


@then(parsers.parse('the visit reads "{word}" at p {p:f} lower'))
def reads_at(ctx: Ctx, word: str, p: float) -> None:
    (found,) = ctx.verdicts
    assert found.verdict == word
    assert round(found.p_lower, 2) == p


@then(parsers.parse('the visit reads "{word}"'))
def reads(ctx: Ctx, word: str) -> None:
    (found,) = ctx.verdicts
    assert found.verdict == word


@given("ten plays of two visits, the first passed in 4 of them and the second in 7")
def two_visits(ctx: Ctx) -> None:
    ctx.before = [
        [
            JourneyRecord(
                scenario="cancelled_trip", journey=f"cancelled_trip~p{n}", outcome="fail",
                visits=(
                    _visit("pass" if n < 4 else "fail", 300, n, store="airline"),
                    _visit("pass" if n < 7 else "fail", 300, n, store="retail"),
                ),
            )
        ]
        for n in range(10)
    ]  # fmt: skip


@when("their passes are read")
def passes_read(ctx: Ctx) -> None:
    ctx.result = visit_passes(ctx.before)


@then("the first reads 4 of 10 from 0.17 to 0.69 and the second 7 of 10 from 0.40 to 0.89")
def intervals(ctx: Ctx) -> None:
    first, second = ctx.result
    assert (first.visit, first.passes, first.plays) == ("cancelled_trip/airline", 4, 10)
    assert (round(first.low, 2), round(first.high, 2)) == (0.17, 0.69)
    assert (second.visit, second.passes, second.plays) == ("cancelled_trip/retail", 7, 10)
    assert (round(second.low, 2), round(second.high, 2)) == (0.40, 0.89)


@then("the plays passed between 0 and 2 of 2 visits")
def range_of(ctx: Ctx) -> None:
    assert play_range(ctx.before) == (0, 2, 2)


# --- B157.21: learning shows ---------------------------------------------------------------------


def _verdicts(*words: str) -> tuple[VisitVerdict, ...]:
    return tuple(
        VisitVerdict(
            visit=f"travel_abroad/s{n}", before=5, before_plays=10, after=5, after_plays=3,
            verdict=word, p_lower=0.5, p_higher=0.5,  # type: ignore[arg-type]
        )
        for n, word in enumerate(words)
    )  # fmt: skip


@given("one visit fixed and another broken")
def fixed_broken(ctx: Ctx) -> None:
    ctx.verdicts = _verdicts("fixed", "broken", "unchanged")


@given("one visit fixed and none broken")
def fixed_only(ctx: Ctx) -> None:
    ctx.verdicts = _verdicts("fixed", "unchanged", "unclear")


@then("learning shows at no visit")
def shows_none(ctx: Ctx) -> None:
    assert learning_shows(ctx.verdicts) == ()


@then("learning shows at the fixed visit alone")
def shows_fixed(ctx: Ctx) -> None:
    assert learning_shows(ctx.verdicts) == ("travel_abroad/s0",)


# --- B157.16: broken at the loop's start already -------------------------------------------------


@given(
    parsers.parse(
        "a visit passed in {ref:d} of {n:d} reference plays, {start:d} of {m:d} at the loop's "
        "start and {after:d} of {k:d} after it"
    )
)
def three_sets(ctx: Ctx, ref: int, n: int, start: int, m: int, after: int, k: int) -> None:
    reference = _plays(ref, n)
    ctx.verdicts = visit_verdicts(reference, _plays(after, k))
    ctx.result = visit_verdicts(reference, _plays(start, m))


@then("it is not among the visits that revert the loop")
def not_reverting(ctx: Ctx) -> None:
    assert broken_visits(ctx.verdicts, ctx.result) == ()


@then("it is among the visits that revert the loop")
def reverting(ctx: Ctx) -> None:
    assert [v.visit for v in broken_visits(ctx.verdicts, ctx.result)] == ["travel_abroad/telecom"]
