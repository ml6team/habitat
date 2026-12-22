"""Step definitions for features/loop_cards.feature (design note 140)."""

from typing import Any

from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import (
    AttemptProposed,
    LabStepped,
    LabStepStarted,
    LoopPlanned,
    PhaseFinished,
)
from habitat_core.lab import pair
from habitat_core.lab_types import Analysis, LabConfig, PanelRun, SpendTotal
from habitat_core.runs import in_flight, run_card

from .lab_logs import BASELINE, add, planned, run_started

scenarios("loop_cards.feature")


def _runs(passes: int, prefix: str, n: int = 20) -> tuple[PanelRun, ...]:
    return tuple(
        PanelRun(
            department="retail", task_id=str(i), seed=0, passed=i < passes, seconds=600.0,
            tokens=90_000, team_tokens=80_000, episode_id=f"{prefix}{i}",
        )
        for i in range(n)
    )  # fmt: skip


def _step(
    index: int,
    phase: str,
    config: LabConfig,
    mine: tuple[PanelRun, ...],
    outcome: str,
    **extra: Any,
) -> LabStepped:
    start = _runs(8, "s")
    return LabStepped(
        step=index, layer="prompt" if phase != "baseline" else "baseline", phase=phase,  # type: ignore[arg-type]
        incumbent=BASELINE, candidate=config, runs=mine,
        paired=pair(mine, start) if phase != "baseline" else None, outcome=outcome,  # type: ignore[arg-type]
        reasons=("test",), spend=SpendTotal(), seconds=60.0, **extra,
    )  # fmt: skip


def _loop(*payloads: Any) -> Any:
    log: Any = ()
    log = add(log, run_started("local"))
    log = add(log, planned("local", ("prompt",)).model_copy(update={"schedule": "phases"}))
    log = add(log, _step(0, "baseline", BASELINE, _runs(8, "s"), "measured"))
    log = add(
        log,
        LoopPlanned(loop=2, phase="prompt", attempts=2, summary="plan", source="fixed"),
    )
    for payload in payloads:
        log = add(log, payload)
    return log


A = BASELINE.model_copy(update={"context": "sha256:" + "a" * 64})
B = BASELINE.model_copy(update={"context": "sha256:" + "b" * 64})
V = BASELINE.model_copy(update={"context": "sha256:" + "d" * 64})


@given("a phased loop whose one branch was not positive", target_fixture="log")
def nothing_positive() -> Any:
    branch = _step(1, "planned", A, _runs(9, "a"), "no_gain", attempt=1)
    finished = PhaseFinished(
        loop=2,
        layer="prompt",
        steps=(1,),
        adopted=None,
        finding="No intervention was positive",
    )
    return _loop(branch, finished)


@given("a phased loop that adopted a validation of two positive branches", target_fixture="log")
def validated() -> Any:
    one = _step(1, "planned", A, _runs(13, "a"), "positive", attempt=1)
    two = _step(2, "planned", B, _runs(12, "b"), "positive", attempt=2)
    both = _step(3, "validate", V, _runs(15, "v"), "promoted", combines=(1, 2))
    assert both.paired is not None
    finished = PhaseFinished(
        loop=2, layer="prompt", steps=(1, 2, 3), adopted=3, finding="adopts both",
        gain=both.paired.gain, low=both.paired.low, high=both.paired.high, positive=(1, 2),
        adopted_by=3,
    )  # fmt: skip
    return _loop(one, two, both, finished)


@when("its card is read", target_fixture="card")
def card_read(log: Any) -> Any:
    return run_card("exp-layers-test-layers-s1", log, {})


@then(parsers.parse('the card names "{name}" and says nothing was adopted'))
def card_names(card: Any, name: str) -> None:
    assert card.loop is not None
    assert card.loop.name == name
    assert card.loop.adopted is False
    assert card.loop.measured_by is None


@then("the card has no arms and no gain")
def no_arms(card: Any) -> None:
    assert card.arms == ()
    assert card.loop.gain is None


@then("the card's arms are the validation's start and combination on its items")
def validation_arms(card: Any) -> None:
    assert [a.label for a in card.arms] == ["baseline", "final"]
    assert card.arms[0].passes == 8
    assert card.arms[1].passes == 15
    assert card.arms[1].episodes == 20


@then("the card's gain and interval are the validation's")
def validation_gain(card: Any) -> None:
    assert card.loop.gain is not None
    assert abs(card.loop.gain - 7 / 20) < 1e-9
    assert card.loop.low is not None


@then("the card says it was adopted by the validation")
def adopted_by(card: Any) -> None:
    assert card.loop.adopted is True
    assert card.loop.measured_by == 3
    assert card.loop.measured_phase == "validate"


@given("a phased loop whose validation of steps 2 and 4 has started", target_fixture="log")
def validation_started() -> Any:
    started = LabStepStarted(
        step=5, layer="prompt", label="interventions 1 and 3 together", items=20,
        phase="validate", combines=(2, 4),
    )  # fmt: skip
    return _loop(started)


@then(parsers.parse('its in-flight record has the phase "{phase}" and combines 2 and 4'))
def flight(log: Any, phase: str) -> None:
    found = in_flight(log)
    assert found is not None
    assert found.phase == phase
    assert found.combines == (2, 4)


LINES = ("playbook:", "add p1", "+ p1: Before modifying pending order items, verify the item ids.")


@given(
    "a phased loop whose first intervention's branch has started after its proposal",
    target_fixture="log",
)
def branch_started() -> Any:
    proposed = AttemptProposed(
        step=1, layer="prompt", attempt=1, surface="playbook",
        analysis=Analysis(
            pattern="DB/wrong_write/modify_pending_order_items", surface="playbook",
            aim="Instruct the agent on modifying pending order items.", evidence=("e1",),
        ),
        parent=BASELINE, candidate=A, lines=LINES,
    )  # fmt: skip
    started = LabStepStarted(
        step=1, layer="prompt", label="a new playbook", items=20, attempt=1, of=3
    )
    return _loop(proposed, started)


@then("its in-flight record has the attempt's aim, pattern, surface and change")
def flight_change(log: Any) -> None:
    found = in_flight(log)
    assert found is not None
    assert found.step == 1
    assert found.aim == "Instruct the agent on modifying pending order items."
    assert found.pattern == "DB/wrong_write/modify_pending_order_items"
    assert found.surface == "playbook"
    assert found.lines == LINES


@given(
    "a phased loop from before note 139 whose end recorded its best attempt's gain without "
    "adopting it",
    target_fixture="log",
)
def older_loop() -> Any:
    branch = _step(1, "planned", A, _runs(10, "a"), "no_gain", attempt=1)
    assert branch.paired is not None
    finished = PhaseFinished(
        loop=2, layer="prompt", steps=(1,), adopted=None, finding="No attempt is adopted",
        gain=branch.paired.gain, low=branch.paired.low, high=branch.paired.high,
    )  # fmt: skip
    return _loop(branch, finished)


@given("the second loop of a chain diagnosing its start before its plan", target_fixture="log")
def diagnosing_second() -> Any:
    from habitat_core.lab_types import Carried

    log: Any = ()
    log = add(log, run_started("local"))
    carried = Carried(
        previous="exp-layers-test-layers-s0", iteration=2, start=BASELINE, optimism=1.0,
        optimism_reason="phases",
    )  # fmt: skip
    log = add(
        log,
        planned("local", ("prompt",)).model_copy(update={"schedule": "phases", "carried": carried}),
    )
    log = add(log, _step(0, "baseline", BASELINE, _runs(8, "s"), "measured"))
    return add(
        log,
        LabStepStarted(
            step=1, layer="prompt", label="diagnosing the start on 10 train tasks", items=10
        ),
    )


@then(parsers.parse('the card names "{name}"'))
def card_named(card: Any, name: str) -> None:
    assert card.loop is not None
    assert card.loop.name == name
