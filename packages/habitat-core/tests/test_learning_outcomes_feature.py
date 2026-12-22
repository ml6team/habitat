"""Step definitions for features/learning_outcomes.feature (design note 156)."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.experiment_memory import final_checkpoint_minutes, rank_open
from habitat_core.lab_types import (
    AgentMemory,
    AgentRank,
    JourneyRecord,
    LabLayer,
    LocatedTurn,
    PointAnswers,
    ScreenPoint,
    TurnKind,
    VisitFailure,
    VisitRecord,
)
from habitat_core.scenarios import (
    failure_patterns,
    pattern_words,
    reproducible_points,
    screen_verdict,
)

scenarios("../features/learning_outcomes.feature")

STORES = {
    "gus": "retail", "jun": "retail", "lena": "retail", "dev": "airline", "kai": "telecom",
    "fatima": "banking_knowledge",
}  # fmt: skip
BANK = "cancelled_trip/banking_knowledge"


@dataclass
class Ctx:
    plays: list[list[JourneyRecord]] = field(default_factory=list[list[JourneyRecord]])
    out_of_reach: tuple[str, ...] = ()
    ranks: tuple[AgentRank, ...] = ()
    chosen: str | None = None
    reason: str = ""
    changed: list[VisitRecord] = field(default_factory=list[VisitRecord])
    unchanged: list[VisitRecord] = field(default_factory=list[VisitRecord])
    result: Any = None
    points: list[ScreenPoint] = field(default_factory=list[ScreenPoint])
    answers: list[PointAnswers] = field(default_factory=list[PointAnswers])
    layer: LabLayer = "model"


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _visit(
    store: str, agent: str, outcome: str, failed_by: str | None = None, *, play: int = 1,
    kind: TurnKind = "missing_write", ending: str | None = None, seats: tuple[str, ...] = (),
    seconds: float = 300.0, number: int = 0,
) -> VisitRecord:  # fmt: skip
    failure = (
        VisitFailure(agent=failed_by, turn=LocatedTurn(kind=kind, action=4, turn=9))
        if failed_by is not None
        else None
    )
    return VisitRecord(
        store=store, task="t", agent=agent, episode=f"p{play}-{store}-{agent}-{number}",
        run=f"run-p{play}", outcome=outcome, seconds=seconds, seats=seats, failure=failure,  # type: ignore[arg-type]
        ending=ending,
    )  # fmt: skip


def _journey(scenario: str, *found: VisitRecord) -> JourneyRecord:
    outcome = "pass" if all(v.outcome == "pass" for v in found) else "fail"
    return JourneyRecord(scenario=scenario, journey=f"{scenario}~j1", outcome=outcome, visits=found)


def _play(
    play: int, *, dev: tuple[str | None, str | None, str | None] = (None, None, None),
    jun: int = 0, kai: bool = False, bank: tuple[str, str | None] | None = None,
    dev_kind: TurnKind = "missing_write",
) -> list[JourneyRecord]:  # fmt: skip
    """One play of the three scenarios: Dev's visits (shopping, cancelled, abroad) failed
    with the kind given (none: passed), Jun's Shop visits failed `jun` times, Kai's Telco
    visit failed, and the Bank visit failed as given (located kind, or `None` and an
    ending)."""
    shop, cancelled, abroad = dev

    def dev_visit(kind: str | None, n: int) -> VisitRecord:
        if kind is None:
            return _visit("airline", "dev", "pass", play=play, number=n)
        return _visit("airline", "dev", "fail", "dev", play=play, kind=kind, number=n)  # type: ignore[arg-type]

    def bank_visit() -> VisitRecord:
        if bank is None:
            return _visit("banking_knowledge", "fatima", "pass", play=play, number=5)
        kind, ending = bank
        if kind == "ending":
            return _visit("banking_knowledge", "fatima", "fail", play=play, ending=ending, number=5)
        return _visit("banking_knowledge", "fatima", "fail", "fatima", play=play, kind=kind,  # type: ignore[arg-type]
                      number=5)  # fmt: skip

    shop_visit = (
        _visit("retail", "gus", "fail", "jun", play=play, seats=("gus", "jun"), number=1)
        if jun >= 1
        else _visit("retail", "gus", "pass", play=play, seats=("gus", "jun"), number=1)
    )
    cancelled_shop = (
        _visit("retail", "gus", "fail", "jun", play=play, seats=("gus", "jun"), number=4)
        if jun >= 2
        else _visit("retail", "gus", "pass", play=play, seats=("gus", "jun"), number=4)
    )
    return [
        _journey("shopping_trip", shop_visit, dev_visit(shop, 2)),
        _journey("cancelled_trip", dev_visit(cancelled, 3), cancelled_shop, bank_visit()),
        _journey(
            "travel_abroad", dev_visit(abroad, 6),
            _visit("telecom", "kai", "fail" if kai else "pass", "kai" if kai else None,
                   play=play, kind="transfer", number=7),
        ),
    ]  # fmt: skip


def _rank(ctx: Ctx) -> None:
    memories = [AgentMemory(agent=a, store=s) for a, s in STORES.items()]
    ctx.ranks, ctx.chosen, ctx.reason = rank_open(
        ctx.plays[0], memories, ctx.plays, ctx.out_of_reach
    )


def _of(ctx: Ctx, agent: str) -> AgentRank:
    return next(r for r in ctx.ranks if r.agent == agent)


# --- B156.1 ----------------------------------------------------------------------------------


@given(
    "three plays where the cancelled trip's Bank visit failed at Fatima in every play, and "
    "Dev's cancelled trip visit in one"
)
def bank_every_play(ctx: Ctx) -> None:
    ctx.plays = [
        _play(1, dev=(None, "wrong_write", None), bank=("tool_error", None)),
        _play(2, bank=("transfer", None)),
        _play(3, bank=("wrong_write", None)),
    ]


@when("the agents are ranked with the cancelled trip's Bank visit out of reach")
def ranked_out_of_reach(ctx: Ctx) -> None:
    ctx.out_of_reach = (BANK,)
    _rank(ctx)


@then("Fatima has no failure pattern and no failure point, and Dev ranks first")
def fatima_untouched(ctx: Ctx) -> None:
    assert failure_patterns(ctx.plays, "fatima", ctx.out_of_reach) == ()
    assert reproducible_points(ctx.plays, "fatima", ctx.out_of_reach) == ()
    fatima = _of(ctx, "fatima")
    assert (fatima.failures, fatima.reproducible) == (0, 0)
    assert ctx.chosen == "dev"


# --- B156.2 ----------------------------------------------------------------------------------


@given("one play where Jun failed twice and Dev once, and the Bank visit ended by the loop guard")
def one_play(ctx: Ctx) -> None:
    ctx.plays = [_play(1, dev=("wrong_write", None, None), jun=2, bank=("ending", "loop_guard"))]


@when("the agents are ranked")
def ranked(ctx: Ctx) -> None:
    _rank(ctx)


@then(
    "Jun ranks first with 2 failures, Fatima has none, and Jun's failure points are that play's "
    "2 located failures"
)
def as_before(ctx: Ctx) -> None:
    assert ctx.chosen == "jun"
    assert _of(ctx, "jun").failures == 2
    assert _of(ctx, "jun").reproducible == 0
    assert _of(ctx, "fatima").failures == 0
    points = reproducible_points(ctx.plays, "jun")
    assert [p.episode for p in points] == ["p1-retail-gus-1", "p1-retail-gus-4"]


# --- B156.3, B156.7 --------------------------------------------------------------------------


@given(
    "three plays where the Bank visit failed with no located failure, ended by the customer, a "
    "counterpart error and a transfer"
)
def nobodys(ctx: Ctx) -> None:
    ctx.plays = [
        _play(1, bank=("ending", "customer_stop")),
        _play(2, bank=("ending", "counterpart_error")),
        _play(3, bank=("ending", "customer_transfer")),
    ]


@then("Fatima has no failure pattern")
def no_pattern(ctx: Ctx) -> None:
    assert failure_patterns(ctx.plays, "fatima") == ()
    assert _of(ctx, "fatima").reproducible == 0


@given(
    "three plays where the Bank visit failed with no located failure, ended by the loop guard, "
    "the context window and the step limit"
)
def endings(ctx: Ctx) -> None:
    ctx.plays = [
        _play(1, bank=("ending", "loop_guard")),
        _play(2, bank=("ending", "context_window")),
        _play(3, bank=("ending", "max_steps")),
    ]


@then(
    "Fatima ranks first, Fatima's pattern the cancelled trip at the Bank failed in 3 of 3 plays "
    "as an ending"
)
def fatima_ending(ctx: Ctx) -> None:
    assert ctx.chosen == "fatima"
    (pattern,) = failure_patterns(ctx.plays, "fatima")
    assert (pattern.visit, pattern.plays, pattern.of) == (BANK, 3, 3)
    assert pattern.kinds == ("ending", "ending", "ending")


@then("Fatima has no failure point")
def fatima_no_point(ctx: Ctx) -> None:
    assert reproducible_points(ctx.plays, "fatima") == ()


@then(parsers.parse('the learners\' words for it read "{words}"'))
def ending_words(ctx: Ctx, words: str) -> None:
    (pattern,) = failure_patterns(ctx.plays, "fatima")
    assert pattern_words(pattern) == words
    assert words in _of(ctx, "fatima").why


# --- B156.4 to B156.6 ------------------------------------------------------------------------


@given(
    "three plays where Kai's Telecom visit failed in every play, and Dev's three Airline visits "
    "failed in the first play only"
)
def kai_every_play(ctx: Ctx) -> None:
    ctx.plays = [
        _play(1, dev=("wrong_write", "wrong_write", "wrong_write"), kai=True),
        _play(2, kai=True),
        _play(3, kai=True),
    ]


@then("Kai ranks first, its pattern failed in 3 of 3 plays, and Dev second")
def kai_first(ctx: Ctx) -> None:
    assert ctx.chosen == "kai"
    assert _of(ctx, "kai").reproducible == 3
    assert _of(ctx, "dev").failures == 3
    assert [r.agent for r in ctx.ranks][:2] == ["kai", "dev"]
    assert "3 of 3 plays" in ctx.reason


@given(
    "three plays where Dev's cancelled trip visit failed as a missing write, a transfer and a "
    "wrong write"
)
def three_kinds(ctx: Ctx) -> None:
    ctx.plays = [
        _play(1, dev=(None, "missing_write", None)),
        _play(2, dev=(None, "transfer", None)),
        _play(3, dev=(None, "wrong_write", None)),
    ]


@when("Dev's failure patterns are read")
def read_patterns(ctx: Ctx) -> None:
    ctx.result = failure_patterns(ctx.plays, "dev")


@then(
    "Dev has one pattern, the cancelled trip at the Airline, failed in 3 of 3 plays with those "
    "three kinds"
)
def one_pattern(ctx: Ctx) -> None:
    (pattern,) = ctx.result
    assert (pattern.visit, pattern.plays, pattern.of) == ("cancelled_trip/airline", 3, 3)
    assert pattern.kinds == ("missing_write", "transfer", "wrong_write")
    assert pattern_words(pattern) == (
        "the cancelled trip's Airline visit, failed in 3 of 3 plays (a missing write, a "
        "transfer, a wrong write)"
    )


@given(
    "three plays where Dev's cancelled trip and shopping trip visits failed in every play, and "
    "Dev's travel abroad visit in one"
)
def two_reproducible(ctx: Ctx) -> None:
    ctx.plays = [
        _play(1, dev=("wrong_write", "transfer", "wrong_write")),
        _play(2, dev=("tool_error", "transfer", None)),
        _play(3, dev=("wrong_write", "missing_write", None)),
    ]


@when("Dev's failure points are chosen")
def choose_points(ctx: Ctx) -> None:
    ctx.result = reproducible_points(ctx.plays, "dev")


@then(
    "they are 4: the cancelled trip's and the shopping trip's of the first play, then both of "
    "the second play"
)
def four_points(ctx: Ctx) -> None:
    found = [(p.run, (p.journey or "").split("~")[0]) for p in ctx.result]
    # The patterns tie at three plays each; the first seen (the shopping trip) leads.
    assert found == [
        ("run-p1", "shopping_trip"), ("run-p1", "cancelled_trip"),
        ("run-p2", "shopping_trip"), ("run-p2", "cancelled_trip"),
    ]  # fmt: skip
    assert all(p.failure and p.agent == "dev" for p in ctx.result)


@then("none is from travel abroad")
def none_abroad(ctx: Ctx) -> None:
    assert not any((p.journey or "").startswith("travel_abroad") for p in ctx.result)


# --- B156.19 ---------------------------------------------------------------------------------


def _timed_screen(ctx: Ctx, layer: LabLayer) -> None:
    ctx.layer = layer
    ctx.points = [
        ScreenPoint(
            episode=f"e{n}", department="airline", task_id="t", seed=0, failure=n == 0,
            turn=LocatedTurn(kind="wrong_write" if n == 0 else "decisive_write", action=4, turn=9),
        )
        for n in range(3)
    ]  # fmt: skip
    right = (1, 9, 9)
    ctx.answers = [
        PointAnswers(
            point=n, asks=10, start_right=right[n], candidate_right=right[n],
            start_classes=tuple("expected_write" if a < right[n] else "wrong_write"
                                for a in range(10)),  # type: ignore[misc]
            candidate_classes=tuple("expected_write" if a < right[n] else "wrong_write"
                                    for a in range(10)),  # type: ignore[misc]
            start_seconds=tuple(20.0 for _ in range(10)),
            candidate_seconds=tuple(19.0 if a < 9 else 80.0 for a in range(10)),
        )
        for n in range(3)
    ]  # fmt: skip


@given(
    "a models screen of 1 failure point and 2 canaries where the option is as right as the start, "
    "faster by 1 second in 9 asks a point and slower by 60 in 1"
)
def models_screen(ctx: Ctx) -> None:
    _timed_screen(ctx, "model")


@given(
    "a harness screen of 1 failure point and 2 canaries where the change is as right as the "
    "start, faster by 1 second in 9 asks a point and slower by 60 in 1"
)
def harness_screen(ctx: Ctx) -> None:
    _timed_screen(ctx, "harness")


@when("it is decided")
def decided(ctx: Ctx) -> None:
    ctx.result = screen_verdict(ctx.points, ctx.answers, ctx.layer)


@then("it is not positive")
def not_positive(ctx: Ctx) -> None:
    assert not ctx.result.positive, ctx.result.reason


@then("it is positive on the efficiency route")
def efficient(ctx: Ctx) -> None:
    assert ctx.result.positive, ctx.result.reason
    assert ctx.result.route == "efficiency"


# --- B156.18 ---------------------------------------------------------------------------------


@then(
    "with runs of the processes of 30, 51 and 76 minutes the final checkpoint's minutes a play "
    "are 76"
)
def measured_final() -> None:
    assert final_checkpoint_minutes([30.0, 51.0, 75.4]) == 76.0


@then("with none recorded, or all shorter than 35 minutes, they are 35")
def assumed_final() -> None:
    assert final_checkpoint_minutes([]) == 35.0
    assert final_checkpoint_minutes([21.0, 34.2]) == 35.0
