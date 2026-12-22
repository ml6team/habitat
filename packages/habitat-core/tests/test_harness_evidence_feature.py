"""Step definitions for features/harness_evidence.feature (design note 167: the evidence
protocol in the spec, `continue_plan` on current evidence, and plans in effect by the check
ledger)."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import CheckPlayed, ResultRecorded
from habitat_core.evidence import INSTEAD
from habitat_core.harness_loop import (
    LoopState,
    PlanInHand,
    PlanResidual,
    legal_moves,
    move_arguments,
    move_problem,
    plans_in_effect,
)
from habitat_core.harness_records import LegalMove, LoopResult
from habitat_core.lab import LabSpec, load_lab_spec
from habitat_core.lab_types import LabConfig

scenarios("../features/harness_evidence.feature")

PLAN = "sha256:" + "d" * 64
DIAGNOSIS = "sha256:" + "e" * 64
CONFIG = LabConfig(context="sha256:" + "a" * 64)
LAB = {"max_loops": 1, "max_experiment_runs": 3}
TEXTS = {
    "reproduces": 'the symptom "transfer" is in 3 of 11 current plays',
    "vanished": (
        'the symptom "transfer" was in 6 of 11 cases of the survey the plan was made from '
        "and in 0 of 11 current plays; 7 failed otherwise (wrong_write 5, communication 1, "
        "missing_write 1)"
    ),
    "stale": "the 11 plays in hand are of an earlier configuration",
    "unobserved": "the agent has no current play",
}


@dataclass
class Ctx:
    spec: dict[str, Any] = field(default_factory=dict[str, Any])
    loaded: Any = None
    state: LoopState | None = None
    events: list[Any] = field(default_factory=list[Any])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _spec(**harness: Any) -> dict[str, Any]:
    return {
        "version": 0, "kind": "layers", "subject": "scenarios", "chain": True,
        "seeds": [0, 1, 2], "lab_runner": "claude-code", "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        "reference_plays": 10,
        "harness": {"agents": ["kai", "dev"], "check": {"plays": 5}, **harness},
    }  # fmt: skip


def _state(*, evidence: bool, reading: str | None, continued: bool = False) -> LoopState:
    residuals = (
        (PlanResidual.model_validate({"plan": PLAN, "reading": reading, "text": TEXTS[reading]}),)
        if reading is not None
        else ()
    )
    return LoopState(
        surveyed=True, agents=("dev",), screen=True, decides=True, loop=2, evidence=evidence,
        plans=(
            PlanInHand(
                record=PLAN, diagnosis=DIAGNOSIS, current=False, adopted=True, tried=True,
                continued=continued,
            ),
        ),
        residuals=residuals,
    )  # fmt: skip


def _legal(ctx: Ctx) -> dict[str, LegalMove]:
    assert ctx.state is not None
    return {m.move: m for m in legal_moves(ctx.state)}


# --- The spec ------------------------------------------------------------------------------------


@given("a harness spec with the evidence protocol, a lab agent and no screen")
def no_screen(ctx: Ctx) -> None:
    ctx.spec = _spec(evidence=1, lab=LAB)


@given("a harness spec with the evidence protocol, a screen and no lab agent")
def no_lab(ctx: Ctx) -> None:
    ctx.spec = _spec(evidence=1, screen={})


@given(parsers.parse("a harness spec with the evidence protocol at version {version:d}"))
def versioned(ctx: Ctx, version: int) -> None:
    ctx.spec = _spec(evidence=version, screen={}, lab=LAB)


@given("a harness spec with a screen, a lab agent and no evidence protocol")
def no_protocol(ctx: Ctx) -> None:
    ctx.spec = _spec(screen={}, lab=LAB)


@when("it is loaded")
def loaded(ctx: Ctx) -> None:
    ctx.loaded = load_lab_spec(ctx.spec, "harness.yaml")


@then(parsers.re(r'it is refused at "(?P<name>[^"]+)", saying "(?P<words>[^"]*)"'))
def refused_at(ctx: Ctx, name: str, words: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    found = [p for p in ctx.loaded if name in p.path]
    assert found, ctx.loaded
    assert any(words in p.message for p in found), found


@given("a harness spec with the evidence protocol, a screen and a lab agent")
def whole(ctx: Ctx) -> None:
    ctx.spec = _spec(evidence=1, screen={}, lab=LAB)


@then(parsers.parse("it loads with the evidence protocol at version {version:d}"))
def loads_with(ctx: Ctx, version: int) -> None:
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    assert ctx.loaded.harness is not None
    assert ctx.loaded.harness.evidence == version


@then("it loads, and its record names no evidence")
def no_field(ctx: Ctx) -> None:
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    assert "evidence" not in ctx.loaded.model_dump(mode="json")["harness"]


# --- The states ----------------------------------------------------------------------------------


@given("a loop's state without the protocol whose adopted plan's symptom vanished")
def without_protocol(ctx: Ctx) -> None:
    ctx.state = _state(evidence=False, reading=None)


@given(
    parsers.parse("a loop's state under the protocol whose adopted plan's symptom \"{reading}\"")
)
def under_protocol(ctx: Ctx, reading: str) -> None:
    ctx.state = _state(evidence=True, reading=reading)


@given("a loop's state under the protocol whose adopted plan has no residual reading")
def no_reading(ctx: Ctx) -> None:
    ctx.state = _state(evidence=True, reading=None)


@given("a loop's state under the protocol whose adopted plan was continued in this loop")
def continued(ctx: Ctx) -> None:
    ctx.state = _state(evidence=True, reading="reproduces", continued=True)


@then(parsers.parse('the legal moves hold no "{move}"'))
def holds_no(ctx: Ctx, move: str) -> None:
    assert move not in _legal(ctx)


@then(parsers.parse('the legal moves hold "{move}"'))
def holds(ctx: Ctx, move: str) -> None:
    assert move in _legal(ctx)


def _problem(ctx: Ctx, move: str) -> str | None:
    assert ctx.state is not None
    return move_problem(move, {"plan": PLAN}, ctx.state)


@then("a continue_plan of that plan is made")
def continue_made(ctx: Ctx) -> None:
    assert ctx.state is not None
    assert _problem(ctx, "continue_plan") is None
    assert move_arguments("continue_plan", {"plan": PLAN}, ctx.state)["plan"] == PLAN


@then(parsers.parse('a continue_plan of that plan is refused, saying "{words}"'))
def continue_refused(ctx: Ctx, words: str) -> None:
    found = _problem(ctx, "continue_plan")
    assert found is not None
    assert words in found


@then(parsers.parse('the refusal says "{words}"'))
def refusal_says(ctx: Ctx, words: str) -> None:
    found = _problem(ctx, "continue_plan")
    assert found is not None
    assert words in found
    assert INSTEAD in found


@then(parsers.parse('the legal move "{move}" says no "{words}"'))
def says_no(ctx: Ctx, move: str, words: str) -> None:
    assert words not in _legal(ctx)[move].does


@then(parsers.parse('the legal move "{move}" says "{words}"'))
def says(ctx: Ctx, move: str, words: str) -> None:
    assert words in _legal(ctx)[move].does


@then("an implement of that plan is made")
def implement_made(ctx: Ctx) -> None:
    assert ctx.state is not None
    assert _problem(ctx, "implement") is None
    assert move_arguments("implement", {"plan": PLAN}, ctx.state) == {"plan": PLAN}


@then(parsers.parse('the state\'s residual of that plan says "{words}"'))
def residual_says(ctx: Ctx, words: str) -> None:
    assert ctx.state is not None
    assert words in ctx.state.model_dump(mode="json")["residuals"][0]["text"]


# --- Plans in effect -----------------------------------------------------------------------------


def _adopted(loop: int, plan: str) -> ResultRecorded:
    return ResultRecorded(
        record=f"sha256:{loop:064d}", loop=loop, experiment="e", experiment_run=1,
        result=LoopResult(
            diagnosis=DIAGNOSIS, plan=plan, change_set=f"sha256:{loop:064x}",
            verdict="adopted", text="adopted", provisional=True,
        ),
    )  # fmt: skip


@given(
    parsers.parse('loop {one:d} adopted the plan "{p1}" and loop {two:d} adopted the plan "{p2}"')
)
def two_adopted(ctx: Ctx, one: int, p1: str, two: int, p2: str) -> None:
    ctx.events += [_adopted(one, p1), _adopted(two, p2)]


@given(parsers.parse("a check reverted loop {loop:d}"))
def reverted(ctx: Ctx, loop: int) -> None:
    ctx.events.append(
        CheckPlayed(
            loop=loop, experiment="e", experiment_run=1, kind="end", covers=(1, loop),
            config=CONFIG, reference_plays=10, reverted=(loop,), in_effect=CONFIG,
            text="1 broken",
        )
    )  # fmt: skip


@given(parsers.parse("loop {loop:d}'s result is read again after the check"))
def read_again(ctx: Ctx, loop: int) -> None:
    ctx.events.append(next(e for e in ctx.events if getattr(e, "loop", 0) == loop))


@then(parsers.parse('the plans in effect are "{plans}"'))
def in_effect(ctx: Ctx, plans: str) -> None:
    assert ", ".join(plans_in_effect(ctx.events)) == plans
