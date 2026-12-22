"""Step definitions for features/scenarios.feature (design note 143)."""

from typing import Any

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import ToolCall
from habitat_core.lab import LabSpec
from habitat_core.lab_types import (
    ActionClass,
    AgentPieces,
    JourneyRecord,
    LabConfig,
    LayoutJourney,
    LayoutVisit,
    LocatedTurn,
    PointAnswers,
    ScreenPoint,
    TurnKind,
    VisitFailure,
    VisitRecord,
    lab_config_id,
)
from habitat_core.scenarios import (
    LoopHistory,
    canary_points,
    check_text,
    failure_keys,
    layout_coverage,
    loop_finding,
    loop_name,
    point_key,
    prediction_checks,
    rank_agents,
    screen_step,
    screen_verdict,
    step_name,
    suspected_breaks,
)
from habitat_core.screen import ActionCall, ProposedAction, action_class

scenarios("scenarios.feature")

STORES = {
    "gus": "retail", "jun": "retail", "lena": "retail", "dev": "airline", "kai": "telecom",
    "fatima": "banking_knowledge",
}  # fmt: skip
SPEC: dict[str, Any] = {
    "version": 0, "kind": "layers", "seeds": [0, 1], "budget": {"tokens": 1000000},
    "layers": {"model": {"options": ["e4b-low"]}},
    "subject": "scenarios", "chain": True,
}  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.config: LabConfig | None = None
        self.changed: LabConfig | None = None
        self.journeys: list[JourneyRecord] = []
        self.after: list[JourneyRecord] = []
        self.ranked: Any = None
        self.points: list[ScreenPoint] = []
        self.answers: list[PointAnswers] = []
        self.found: dict[str, Any] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _visit(
    store: str,
    agent: str,
    outcome: str,
    failed_by: str | None = None,
    seconds: float = 300,
    kind: TurnKind = "missing_write",
    seats: tuple[str, ...] = (),
) -> VisitRecord:
    failure = (
        VisitFailure(agent=failed_by, turn=LocatedTurn(kind=kind, action=4, turn=9, seat=failed_by))
        if failed_by is not None
        else None
    )
    return VisitRecord(
        store=store, task="t", agent=agent, episode=f"{store}-{agent}-{outcome}", run="r",
        outcome=outcome, seconds=seconds, seats=seats, failure=failure,  # type: ignore[arg-type]
    )  # fmt: skip


def _journey(scenario: str, *found: VisitRecord) -> JourneyRecord:
    outcome = "pass" if all(v.outcome == "pass" for v in found) else "fail"
    return JourneyRecord(scenario=scenario, journey=f"{scenario}~j1", outcome=outcome, visits=found)


# --- B143.1 ----------------------------------------------------------------------------------


def _refused_field(spec: dict[str, Any]) -> str:
    with pytest.raises(ValidationError) as raised:
        LabSpec.model_validate(spec)
    return ",".join(str(e["loc"][0]) for e in raised.value.errors() if e["loc"])


@then(
    parsers.parse(
        'a layers spec with subject scenarios and agent "{agent}" is refused naming "{field}"'
    )
)
def refused_agent(agent: str, field: str) -> None:
    assert field in _refused_field({**SPEC, "agent": agent})


@then(
    parsers.parse('a layers spec with subject scenarios and team true is refused naming "{field}"')
)
def refused_team(field: str) -> None:
    assert field in _refused_field({**SPEC, "team": True})


@then("a layers spec with subject scenarios and no agent loads, its checkpoint on")
def loads() -> None:
    spec = LabSpec.model_validate(SPEC)
    assert spec.scenarios
    assert spec.checkpoint_on
    assert not LabSpec.model_validate({**SPEC, "checkpoint": False}).checkpoint_on


# --- B143.10 ---------------------------------------------------------------------------------


@given("a scenarios configuration of gus, jun and dev")
def configuration(ctx: Ctx) -> None:
    ctx.config = LabConfig(
        agents={
            a: AgentPieces(context=f"sha256:{a}", harness=f"sha256:h{a}")
            for a in ("gus", "jun", "dev")
        }
    )


@when("jun's model option is changed")
def change_jun(ctx: Ctx) -> None:
    assert ctx.config is not None
    ctx.changed = ctx.config.with_pieces(
        "jun", ctx.config.pieces("jun").model_copy(update={"option": "e4b-low"})
    )


@then("only jun's pieces differ and the configuration's id changed")
def only_jun(ctx: Ctx) -> None:
    assert ctx.config is not None
    assert ctx.changed is not None
    differ = [a for a in ctx.config.agents if ctx.config.pieces(a) != ctx.changed.pieces(a)]
    assert differ == ["jun"]
    assert lab_config_id(ctx.config) != lab_config_id(ctx.changed)
    assert ctx.changed.of_agent("jun").option == "e4b-low"


@then("a configuration without agents keeps the id it had before agents existed")
def same_id() -> None:
    old = LabConfig(context="sha256:c", harness="sha256:h")
    assert "agents" not in old.model_dump(mode="json")
    assert lab_config_id(old) == lab_config_id(LabConfig.model_validate(old.model_dump()))


# --- B143.11 ---------------------------------------------------------------------------------


@given(
    "a run of the processes where jun failed twice, fatima once in 600 seconds and dev once in "
    "900 seconds"
)
def run_of_processes(ctx: Ctx) -> None:
    ctx.journeys = [
        _journey("shopping_trip", _visit("retail", "gus", "fail", "jun", seats=("gus", "jun")),
                 _visit("airline", "dev", "fail", "dev", seconds=900)),
        _journey("cancelled_trip", _visit("airline", "dev", "pass", seconds=900),
                 _visit("retail", "gus", "fail", "jun", seats=("gus", "jun")),
                 _visit("banking_knowledge", "fatima", "fail", "fatima", seconds=600)),
        _journey("travel_abroad", _visit("airline", "dev", "pass", seconds=900),
                 _visit("telecom", "kai", "pass", seconds=400)),
    ]  # fmt: skip


@when("the agents are ranked with no earlier loop")
def ranked(ctx: Ctx) -> None:
    ctx.ranked = rank_agents(ctx.journeys, STORES, ())


@then("the order is jun, dev, fatima, then the agents without a failure")
def order(ctx: Ctx) -> None:
    ranks, _, _ = ctx.ranked
    assert [r.agent for r in ranks][:3] == ["jun", "dev", "fatima"]
    assert all(r.failures == 0 for r in ranks[3:])


@then("jun is chosen because it has the most located failures")
def jun_chosen(ctx: Ctx) -> None:
    _, chosen, reason = ctx.ranked
    assert chosen == "jun"
    assert "most located failures" in reason


@when("the agents are ranked after a loop for jun that adopted nothing")
def after_nothing(ctx: Ctx) -> None:
    history = [LoopHistory("jun", failure_keys(ctx.journeys, "jun"), nothing_adopted=True)]
    ctx.ranked = rank_agents(ctx.journeys, STORES, history)


@then("jun is set aside and dev is chosen")
def dev_chosen(ctx: Ctx) -> None:
    ranks, chosen, _ = ctx.ranked
    assert chosen == "dev"
    assert next(r for r in ranks if r.agent == "jun").set_aside


@when("the agents are ranked after a loop for jun that adopted nothing from other failures")
def after_other(ctx: Ctx) -> None:
    history = [LoopHistory("jun", ("shopping_trip/retail/wrong_write",), nothing_adopted=True)]
    ctx.ranked = rank_agents(ctx.journeys, STORES, history)


@then("jun is chosen again")
def jun_again(ctx: Ctx) -> None:
    assert ctx.ranked[1] == "jun"


@when("every agent's last loop adopted nothing on these failures")
def all_aside(ctx: Ctx) -> None:
    history = [LoopHistory(a, failure_keys(ctx.journeys, a), True) for a in STORES]
    ctx.ranked = rank_agents(ctx.journeys, STORES, history)


@then("no agent is chosen and the reason says every agent is set aside")
def none_chosen(ctx: Ctx) -> None:
    _, chosen, reason = ctx.ranked
    assert chosen is None
    assert "every agent is set aside" in reason


# --- B143.13 ---------------------------------------------------------------------------------


def _point(n: int, failure: bool) -> ScreenPoint:
    kind: TurnKind = "wrong_write" if failure else "decisive_write"
    return ScreenPoint(
        episode=f"e{n}", department="retail", task_id="1", seed=0, failure=failure,
        turn=LocatedTurn(kind=kind, action=3, turn=5),
    )  # fmt: skip


def _classes(right: int, of: int, failure: bool) -> tuple[ActionClass, ...]:
    # Design note 144 §4a (B144.6): at a wrong write only the due write or a reply proposing
    # it is right; a lookup no longer is (B141.6 counted it).
    good: ActionClass = "expected_proposal" if failure else "expected_write"
    bad: ActionClass = "wrong_write"
    return (good,) * right + (bad,) * (of - right)


def _answer(
    point: int,
    failure: bool,
    start: int,
    candidate: int,
    *,
    faster: bool = False,
    asks: int = 10,
) -> PointAnswers:
    seconds = tuple(20.0 for _ in range(asks))
    return PointAnswers(
        point=point, asks=asks, start_right=start, candidate_right=candidate,
        start_classes=_classes(start, asks, failure),
        candidate_classes=_classes(candidate, asks, failure),
        start_seconds=seconds,
        candidate_seconds=tuple(s - 5 for s in seconds) if faster else seconds,
    )  # fmt: skip


@given("a screen of 1 failure point and 3 canaries at 10 asks per arm")
def screen_points(ctx: Ctx) -> None:
    ctx.points = [_point(0, True), *(_point(n, False) for n in (1, 2, 3))]


@when(
    "the candidate is right 9 times of 10 at the failure point against the start's 1, and as "
    "right at the canaries"
)
def nine_of_ten(ctx: Ctx) -> None:
    ctx.answers = [_answer(0, True, 1, 9), *(_answer(n, False, 10, 10) for n in (1, 2, 3))]


@then("it wins 8 and loses 0, p < 0.05, and it is positive on the quality route")
def quality(ctx: Ctx) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "prompt")
    ctx.found["verdict"] = verdict
    assert (verdict.wins, verdict.losses) == (8, 0)
    assert verdict.p_better < 0.05
    assert verdict.positive
    assert verdict.route == "quality"


@then("it fixed 1 failure point and broke none")
def fixed(ctx: Ctx) -> None:
    verdict = ctx.found["verdict"]
    assert (verdict.fixed, verdict.broken) == (1, 0)
    assert "won 8, lost 0" in verdict.reason


@when("the candidate fixes the failure point 5 times more but is wrong 5 times more at a canary")
def even(ctx: Ctx) -> None:
    ctx.answers = [
        _answer(0, True, 0, 5), _answer(1, False, 10, 5),
        *(_answer(n, False, 10, 10) for n in (2, 3)),
    ]  # fmt: skip


@then("it is not positive and it broke 1 canary")
def not_positive(ctx: Ctx) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "prompt")
    assert not verdict.positive
    assert verdict.broken == 1


@when("the candidate is as right as the start everywhere and faster in every pair")
def faster(ctx: Ctx) -> None:
    ctx.answers = [
        _answer(0, True, 2, 2, faster=True),
        *(_answer(n, False, 10, 10, faster=True) for n in (1, 2, 3)),
    ]


@then("a model intervention is positive on the efficiency route")
def efficiency(ctx: Ctx) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "model")
    assert verdict.positive
    assert verdict.route == "efficiency"


@then("a context intervention is not positive")
def context_not(ctx: Ctx) -> None:
    assert not screen_verdict(ctx.points, ctx.answers, "prompt").positive


@given("a screen of 1 failure point and no canary at 10 asks per arm")
def no_canary(ctx: Ctx) -> None:
    ctx.points = [_point(0, True)]


@when("the candidate is never right at the failure point, like the start, and faster in every pair")
def never_right(ctx: Ctx) -> None:
    ctx.answers = [_answer(0, True, 0, 0, faster=True)]


@then("a model intervention is not positive, saying no canary shows it is as right")
def unmeasured(ctx: Ctx) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "model")
    assert not verdict.positive
    assert "no canary" in verdict.reason


# --- B143.25: a verdict in its step's outcome words ---------------------------------------------


@when("the candidate is wrong at every canary where the start was right")
def worse_everywhere(ctx: Ctx) -> None:
    ctx.answers = [_answer(0, True, 1, 1), *(_answer(n, False, 10, 0) for n in (1, 2, 3))]


@then(parsers.parse('its verdict reads "{word}" and names its p of being worse'))
def reads_worse(ctx: Ctx, word: str) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "prompt")
    assert verdict.p_worse < 0.05
    assert verdict.reason.startswith(f"{word}, wrong more often at its decisions (p")


@then(parsers.parse('its verdict reads "{word}", and a model\'s equal seconds do not say "{said}"'))
def reads_no_gain(ctx: Ctx, word: str, said: str) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "model")
    assert verdict.reason.startswith(f"{word}: ")
    assert "20.0 s a decision against 20.0" in verdict.reason
    assert said not in verdict.reason


@when(
    "the candidate is right 3 times of 10 at the failure point against the start's 1, and as "
    "right at the canaries"
)
def three_of_ten(ctx: Ctx) -> None:
    ctx.answers = [_answer(0, True, 1, 3), *(_answer(n, False, 10, 10) for n in (1, 2, 3))]


@when(
    "the candidate is never right at the failure point, like the start, and as slow in every pair"
)
def never_right_slow(ctx: Ctx) -> None:
    answer = _answer(0, True, 0, 0)
    ctx.answers = [
        answer.model_copy(update={"candidate_seconds": tuple(s + 5 for s in answer.start_seconds)})
    ]


@then("a model intervention's verdict does not say it is faster")
def not_said_faster(ctx: Ctx) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "model")
    assert not verdict.positive
    assert "faster, but" not in verdict.reason
    assert "no canary to show it is as right" in verdict.reason


@then("it fixed no failure point")
def fixed_none(ctx: Ctx) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "prompt")
    assert verdict.fixed == 0
    assert "fixed 0" in verdict.reason


@then(parsers.parse('a model\'s verdict says "{said}"'))
def says_faster(ctx: Ctx, said: str) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "model")
    assert said in verdict.reason
    assert "not faster" not in verdict.reason


# --- B143.13: the judge's match --------------------------------------------------------------


def _flights(*numbers: str, routes: bool = False) -> list[Any]:
    found: list[Any] = []
    for number in numbers:
        flight: dict[str, Any] = {"flight_number": number, "date": "2024-05-24"}
        if routes:
            flight.update({"origin": "ATL", "destination": "LGA", "price": 105})
        found.append(flight)
    return found


@given(
    parsers.parse(
        'an expected flight change of reservation "{reservation}" to flights HAT110 and HAT172 '
        "on 2024-05-24"
    )
)
def expected_change(ctx: Ctx, reservation: str) -> None:
    ctx.found["expected"] = (
        ToolCall(id="g1", name="update_reservation_flights", arguments={
            "reservation_id": reservation, "cabin": "economy",
            "flights": _flights("HAT110", "HAT172"), "payment_id": "gift_card_8887175",
        }),
    )  # fmt: skip


def _judged(ctx: Ctx, flights: list[Any]) -> str:
    call = ActionCall(name="update_reservation_flights", arguments={
        "reservation_id": "M05KNL", "cabin": "economy", "flights": flights,
        "payment_id": "gift_card_8887175",
    })  # fmt: skip
    return action_class(
        ProposedAction(kind="calls", calls=(call,)),
        ctx.found["expected"],
        writes=frozenset({"update_reservation_flights"}),
    )


@then("a call naming the same flights with their routes and prices too is an expected write")
def with_routes(ctx: Ctx) -> None:
    assert _judged(ctx, _flights("HAT110", "HAT172", routes=True)) == "expected_write"


@then("a call naming the flights in the other order is an expected write")
def other_order(ctx: Ctx) -> None:
    assert _judged(ctx, _flights("HAT172", "HAT110")) == "expected_write"


@then("a call naming only HAT110 is a wrong write")
def only_one(ctx: Ctx) -> None:
    assert _judged(ctx, _flights("HAT110")) == "wrong_write"


@then("a call naming flight HAT111 instead of HAT110 is a wrong write")
def other_flight(ctx: Ctx) -> None:
    assert _judged(ctx, _flights("HAT111", "HAT172", routes=True)) == "wrong_write"


@then("a call naming an argument the expected action does not is a wrong write")
def extra_argument(ctx: Ctx) -> None:
    call = ActionCall(name="update_reservation_flights", arguments={
        "reservation_id": "M05KNL", "cabin": "economy", "flights": _flights("HAT110", "HAT172"),
        "payment_id": "gift_card_8887175", "insurance": "yes",
    })  # fmt: skip
    found = action_class(
        ProposedAction(kind="calls", calls=(call,)),
        ctx.found["expected"],
        writes=frozenset({"update_reservation_flights"}),
    )
    assert found == "wrong_write"


# --- B143.14 ---------------------------------------------------------------------------------


@given("a start where the shopping trip passed and the cancelled trip failed at lena")
def start_run(ctx: Ctx) -> None:
    ctx.journeys = [
        _journey(
            "shopping_trip", _visit("retail", "gus", "pass"), _visit("airline", "dev", "pass")
        ),
        _journey("cancelled_trip", _visit("airline", "dev", "pass"),
                 _visit("retail", "gus", "fail", "lena", seats=("gus", "lena"))),
    ]  # fmt: skip


@when("the run after it fails the shopping trip at jun and the cancelled trip at lena")
def after_run(ctx: Ctx) -> None:
    ctx.after = [
        _journey("shopping_trip", _visit("retail", "gus", "fail", "jun", seats=("gus", "jun")),
                 _visit("airline", "dev", "pass")),
        _journey("cancelled_trip", _visit("airline", "dev", "pass"),
                 _visit("retail", "gus", "fail", "lena", seats=("gus", "lena"))),
    ]  # fmt: skip


@then("the shopping trip's visit is a suspected break for jun and none is for lena")
def breaks(ctx: Ctx) -> None:
    found = suspected_breaks(ctx.journeys, ctx.after, "jun")
    assert [(j.scenario, v.store) for j, _, v in found] == [("shopping_trip", "retail")]
    assert suspected_breaks(ctx.journeys, ctx.after, "lena") == ()


# --- B143.15 ---------------------------------------------------------------------------------


@given("an adopted intervention that won the failure point of the cancelled trip's Shop visit")
def won(ctx: Ctx) -> None:
    point = _point(0, True).model_copy(update={"journey": "cancelled_trip~j1", "visit": 1})
    # Design note 144 §4d (B144.12): an adopted intervention asked a canary.
    ctx.points = [point, _point(1, False)]
    ctx.answers = [_answer(0, True, 1, 9), _answer(1, False, 10, 10)]
    ctx.journeys = [
        _journey("cancelled_trip", _visit("airline", "dev", "pass"),
                 _visit("retail", "gus", "fail", "lena", kind="wrong_write")),
    ]  # fmt: skip


@when("the run after it passes that visit")
def passes(ctx: Ctx) -> None:
    ctx.after = [
        _journey(
            "cancelled_trip", _visit("airline", "dev", "pass"), _visit("retail", "gus", "pass")
        )
    ]


@then("the check says the prediction held: passed")
def held(ctx: Ctx) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "prompt")
    checks = prediction_checks(3, verdict, ctx.after)
    assert [(c.step, c.store, c.held) for c in checks] == [(3, "retail", "passed")]
    assert checks[0].where is None
    assert check_text(checks[0]) == "passed"
    ctx.found["verdict"] = verdict


@then(
    "the loop's finding states the failures, each step's counts and the journeys before and after"
)
def finding(ctx: Ctx) -> None:
    verdict = ctx.found["verdict"]
    text = loop_finding(
        2, "lena", "retail", 1,
        [("model", "no option was positive", None, False),
         ("prompt", "a new playbook", verdict, True)],
        ctx.journeys, ctx.after,
    )  # fmt: skip
    assert text.startswith("Learning loop 2: Lena, the Shop: Lena had 1 located failure")
    assert "The context step: a new playbook, adopted; positive" in text
    assert "won 8, lost 0" in text
    assert "the cancelled trip passed, against failed before" in text
    ctx.found["finding"] = text


@then("each of the finding's sentences starts with a capital")
def capitals(ctx: Ctx) -> None:
    sentences = [s for s in ctx.found["finding"].split(". ") if s]
    assert all(s[0].isupper() for s in sentences), sentences


# --- Design note 144 §4c to §4e (B144.11 to B144.13) -------------------------------------------


@given(parsers.parse("a screen of 2 failure points and 1 canary at {asks:d} asks per arm"))
def two_failures(ctx: Ctx, asks: int) -> None:
    ctx.points = [_point(0, True), _point(1, True), _point(2, False)]
    ctx.found["asks"] = asks


@when("the start and both candidates are wrong in every ask at both failure points")
def blind_both(ctx: Ctx) -> None:
    asks = ctx.found.get("asks", 10)
    one = [
        _answer(0, True, 0, 0, asks=asks), _answer(1, True, 0, 0, asks=asks),
        _answer(2, False, asks, asks, asks=asks),
    ]  # fmt: skip
    ctx.found["step"] = [one, list(one)]


@then(parsers.parse('no verdict of the step is positive and each reads "{text}"'))
def none_measurable(ctx: Ctx, text: str) -> None:
    verdicts = screen_step(ctx.points, ctx.found["step"], "prompt")
    assert len(verdicts) == 2
    assert all(not v.positive and v.route is None and not v.measurable for v in verdicts)
    assert all(v.reason == text for v in verdicts), [v.reason for v in verdicts]
    assert all("no gain" not in v.reason for v in verdicts)
    ctx.found["verdicts"] = verdicts


@then("every verdict of the step names both failure points as not measurable")
def both_named(ctx: Ctx) -> None:
    assert all(v.unmeasurable == ("e0#3", "e1#3") for v in ctx.found["verdicts"])


@when(
    "the second candidate is right at the first failure point and every arm is wrong at the second"
)
def one_seen(ctx: Ctx) -> None:
    first = [_answer(0, True, 0, 0), _answer(1, True, 0, 0), _answer(2, False, 10, 10)]
    second = [_answer(0, True, 0, 9), _answer(1, True, 0, 0), _answer(2, False, 10, 10)]
    ctx.found["step"] = [first, second]


@then(
    "every verdict of the step is measurable and names only the second failure point as not "
    "measurable"
)
def second_named(ctx: Ctx) -> None:
    verdicts = screen_step(ctx.points, ctx.found["step"], "prompt")
    assert all(v.measurable and v.unmeasurable == ("e1#3",) for v in verdicts)
    assert "measurable" not in verdicts[0].model_dump(mode="json")
    ctx.found["verdicts"] = verdicts


@then("the second candidate's verdict reads as the screen measured it")
def measured(ctx: Ctx) -> None:
    verdict = ctx.found["verdicts"][1]
    assert verdict.positive
    assert verdict.route == "quality"
    assert verdict.reason.startswith("positive, better at its decisions: won 9, lost 0")


@when("the start and the candidate are wrong in every ask at the failure point")
def blind_one(ctx: Ctx) -> None:
    ctx.found["step"] = [[_answer(0, True, 0, 0), *(_answer(n, False, 10, 10) for n in (1, 2, 3))]]


@then(parsers.parse('the context step\'s verdict reads "{text}"'))
def step_reads(ctx: Ctx, text: str) -> None:
    (verdict,) = screen_step(ctx.points, ctx.found["step"], "prompt")
    assert verdict.reason == text
    assert verdict.unmeasurable == ("e0#3",)


# --- Design note 155 (B155.1 to B155.3, B155.9, B155.10) ---------------------------------------


@then(parsers.parse('no verdict of the models step is positive and each reads "{text}"'))
def models_blind(ctx: Ctx, text: str) -> None:
    verdicts = screen_step(ctx.points, ctx.found["step"], "model", least=10)
    assert len(verdicts) == 2
    assert all(not v.positive and v.route is None for v in verdicts)
    assert all(v.reason == text for v in verdicts), [v.reason for v in verdicts]
    assert all("not measurable" not in v.reason for v in verdicts)
    ctx.found["verdicts"] = verdicts


@then("no verdict of the models step names a point as not measurable")
def models_judge_nothing(ctx: Ctx) -> None:
    assert all(v.unmeasurable == () for v in ctx.found["verdicts"])
    assert all("unmeasurable" not in v.model_dump(mode="json") for v in ctx.found["verdicts"])


@then("the context step, judging at ten asks of the start, names no point as not measurable")
def short_not_judged(ctx: Ctx) -> None:
    verdicts = screen_step(ctx.points, ctx.found["step"], "prompt", least=10)
    assert all(v.unmeasurable == () for v in verdicts)
    # Judged with as few asks as were made, the same screen names both (B144.11).
    loose = screen_step(ctx.points, ctx.found["step"], "prompt")
    assert all(v.unmeasurable == ("e0#3", "e1#3") for v in loose)


def _start_only(point: int, right: int, asks: int) -> PointAnswers:
    return PointAnswers(
        point=point, asks=asks, start_right=right, candidate_right=0,
        start_classes=_classes(right, asks, True),
    )  # fmt: skip


@when("the start, asked 6 more times at both failure points, is right once at the first")
def topped(ctx: Ctx) -> None:
    ctx.found["topped"] = (_start_only(0, 1, 6), _start_only(1, 0, 6))


@then(
    "the context step, judging at ten asks of the start, names only the second failure point as "
    "not measurable"
)
def topped_judged(ctx: Ctx) -> None:
    verdicts = screen_step(
        ctx.points, ctx.found["step"], "prompt", least=10, topped_up=ctx.found["topped"]
    )
    assert all(v.unmeasurable == ("e1#3",) for v in verdicts)
    assert all(v.measurable for v in verdicts)
    ctx.found["verdicts"] = verdicts


@then(
    "every verdict's wins, losses and asks are those of the 5 asks, the top-up recorded beside them"
)
def topped_apart(ctx: Ctx) -> None:
    plain = screen_step(ctx.points, ctx.found["step"], "prompt")
    for verdict, before in zip(ctx.found["verdicts"], plain, strict=True):
        assert (verdict.wins, verdict.losses, verdict.asks) == (
            before.wins, before.losses, before.asks,
        )  # fmt: skip
        assert verdict.asks == 5
        assert verdict.answers == before.answers
        assert verdict.topped_up == ctx.found["topped"]


@when(
    "the candidate is as right as the start at the failure point, once each, and right 10 times "
    "at a canary the start was right at 2 times"
)
def canary_win(ctx: Ctx) -> None:
    ctx.answers = [
        _answer(0, True, 1, 1), _answer(1, False, 2, 10), _answer(2, False, 10, 10),
        _answer(3, False, 10, 10),
    ]  # fmt: skip


@then(
    parsers.parse(
        'it is positive on the quality route, at canaries only, and its verdict reads "{text}"'
    )
)
def canary_only(ctx: Ctx, text: str) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "prompt")
    assert verdict.positive
    assert verdict.route == "quality"
    assert verdict.canary_only
    assert verdict.reason.startswith(text), verdict.reason
    (stepped,) = screen_step(ctx.points, [ctx.answers], "prompt", least=10)
    assert stepped.canary_only
    assert stepped.reason == verdict.reason


@then("it is positive on the quality route and not at canaries only")
def not_canary_only(ctx: Ctx) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "prompt")
    assert verdict.positive
    assert verdict.route == "quality"
    assert not verdict.canary_only
    assert "canary" not in verdict.reason
    assert "canary_only" not in verdict.model_dump(mode="json")


@when("the candidate is right 9 times of 10 at the failure point against the start's 1")
def nine_unguarded(ctx: Ctx) -> None:
    ctx.answers = [_answer(0, True, 1, 9)]


@then(parsers.parse('it is not positive, and its verdict reads "{text}"'))
def unguarded(ctx: Ctx, text: str) -> None:
    for layer in ("prompt", "model"):
        verdict = screen_verdict(ctx.points, ctx.answers, layer)  # type: ignore[arg-type]
        assert not verdict.positive
        assert verdict.route is None
        assert verdict.reason.startswith(f"{text}; won 8, lost 0"), verdict.reason
        (stepped,) = screen_step(ctx.points, [ctx.answers], layer)  # type: ignore[arg-type]
        assert not stepped.positive
        assert stepped.reason == verdict.reason


def _canary(episode: str, run: str, kind: TurnKind = "decisive_write") -> ScreenPoint:
    return ScreenPoint(
        episode=episode, department="airline", task_id="42", seed=0, failure=False, run=run,
        turn=LocatedTurn(kind=kind, action=5, turn=9),
    )  # fmt: skip


@given("canary candidates from the start, then the run after loop 2, then the baseline condition")
def canary_candidates(ctx: Ctx) -> None:
    start, after, baseline = "exp-x-layers-s2", "exp-x-layers-s1", "baseline-x"
    ctx.found["candidates"] = [
        _canary("s-kept", start, "kept"), _canary("s-write", start),
        # The start's run of the processes is the run after loop 2's: a decision in both.
        _canary("s-write", start),
        _canary("a-kept", after, "kept"), _canary("a-write", after),
        *(_canary(f"b-write-{n}", baseline) for n in range(6)),
    ]  # fmt: skip


@when("the canaries are chosen")
def canaries_chosen(ctx: Ctx) -> None:
    ctx.found["canaries"] = canary_points(ctx.found["candidates"])


@then(
    "the start's come first, its writes before its kept turns, then the run after loop 2's, "
    "then the baseline condition's"
)
def canary_order(ctx: Ctx) -> None:
    found = [p.episode for p in ctx.found["canaries"]]
    assert found[:4] == ["s-write", "s-kept", "a-write", "a-kept"]
    assert found[4:] == ["b-write-0", "b-write-1", "b-write-2", "b-write-3"]


@then("a decision found in two runs is asked once, and no more than 8 are asked")
def canary_cap(ctx: Ctx) -> None:
    found = ctx.found["canaries"]
    assert len(found) == 8
    assert len({point_key(p) for p in found}) == 8


@given(
    "an adopted intervention that won a failure point at action 8 of the cancelled trip's "
    "Shop visit"
)
def won_at_eight(ctx: Ctx) -> None:
    point = _point(0, True).model_copy(
        update={"journey": "cancelled_trip~j1", "visit": 1,
                "turn": LocatedTurn(kind="missing_write", action=8, turn=16)}
    )  # fmt: skip
    ctx.points = [point, _point(1, False)]
    ctx.answers = [_answer(0, True, 1, 9), _answer(1, False, 10, 10)]


@when(parsers.parse("the run after it fails that visit at action {now:d}"))
def fails_at(ctx: Ctx, now: int) -> None:
    failed = _visit("retail", "gus", "fail", "lena", kind="missing_write")
    assert failed.failure is not None
    turn = failed.failure.turn.model_copy(update={"action": now})
    failed = failed.model_copy(update={"failure": failed.failure.model_copy(update={"turn": turn})})
    ctx.after = [_journey("cancelled_trip", _visit("airline", "dev", "pass"), failed)]


@then(parsers.parse('the check says "{where}", at action {now:d} against {was:d}'))
def check_where(ctx: Ctx, where: str, now: int, was: int) -> None:
    verdict = screen_verdict(ctx.points, ctx.answers, "prompt")
    (check,) = prediction_checks(3, verdict, ctx.after)
    assert (check.held, check.where, check.action_now, check.action_was) == (
        "failed_again",
        where,
        now,
        was,
    )
    ctx.found["check"] = check


@then(parsers.parse('the check reads "{words}"'))
def check_reads(ctx: Ctx, words: str) -> None:
    assert check_text(ctx.found["check"]) == words


# --- B143.8 ----------------------------------------------------------------------------------


@given(
    "a scenarios layout whose Shop visits exercise cancel_order, modify_order_address and "
    "return_items"
)
def layout(ctx: Ctx) -> None:
    ctx.found["layout"] = (
        LayoutJourney(scenario="shopping_trip", journey="s~j1", visits=(
            LayoutVisit(
                store="retail", task="59", processes=("cancel_order", "modify_order_address")
            ),
            LayoutVisit(store="airline", task="20", processes=("book_flight",)))),
        LayoutJourney(scenario="cancelled_trip", journey="c~j1", visits=(
            LayoutVisit(store="airline", task="15", processes=("change_flights",)),
            LayoutVisit(store="retail", task="16", processes=("return_items",)))),
    )  # fmt: skip


@given("an evaluation layout sharing the Airline's task 15")
def evaluation(ctx: Ctx) -> None:
    ctx.found["evaluation"] = (
        LayoutJourney(scenario="travel_abroad", journey="t~j1", visits=(
            LayoutVisit(store="airline", task="15", processes=("change_flights",)),
            LayoutVisit(store="telecom", task="x", processes=("fix_mobile_data",)))),
    )  # fmt: skip


@when("its coverage is computed for gus, jun and lena")
def coverage(ctx: Ctx) -> None:
    ctx.found["coverage"] = layout_coverage(
        ctx.found["layout"], ctx.found["evaluation"], {
            "gus": ("retail", ("inform", "cancel_order")),
            "jun": ("retail", ("modify_order_items", "modify_order_address",
                               "modify_order_payment", "modify_user_address")),
            "lena": ("retail", ("return_items", "exchange_items")),
        },
    )  # fmt: skip


def _gaps(ctx: Ctx, agent: str) -> tuple[str, ...]:
    return next(a.gaps for a in ctx.found["coverage"].agents if a.agent == agent)


@then("jun's gaps are modify_order_items, modify_order_payment and modify_user_address")
def jun_gaps(ctx: Ctx) -> None:
    assert _gaps(ctx, "jun") == (
        "modify_order_items",
        "modify_order_payment",
        "modify_user_address",
    )


@then("lena's gaps are exchange_items")
def lena_gaps(ctx: Ctx) -> None:
    assert _gaps(ctx, "lena") == ("exchange_items",)


@then("the shared tasks are airline/15")
def shared(ctx: Ctx) -> None:
    assert ctx.found["coverage"].shared == ("airline/15",)


# --- B143.23 ---------------------------------------------------------------------------------


@then('loop 1 for fatima at banking_knowledge reads "Learning loop 1: Fatima, the Bank"')
def named() -> None:
    assert loop_name(1, "fatima", "banking_knowledge") == "Learning loop 1: Fatima, the Bank"


@then('the prompt step reads "the context step"')
def stepped() -> None:
    assert step_name("prompt") == "the context step"
