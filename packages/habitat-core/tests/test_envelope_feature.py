"""Step definitions for features/envelope.feature (design note 040)."""

from pathlib import Path

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.context import AgentContext
from habitat_core.envelope import (
    HARNESS_FIELDS,
    EnvelopePolicy,
    context_envelope_problems,
    harness_envelope_problems,
    is_strict,
)
from habitat_core.gate import (
    ArmSummary,
    Decision,
    Evidence,
    GatePolicy,
    PairedSummary,
    SealedEvidence,
    decide,
)
from habitat_core.harness import SETTINGS_FIELDS, HarnessProfile, HarnessSettings
from habitat_core.jsonl import Loaded, load

scenarios("envelope.feature")

HARNESS = "habitat.dspy_react"
ROOT = Path(__file__).resolve().parents[3]
OLD_LOGS = (
    ROOT / "fixtures" / "sample-run" / "events.jsonl",
    ROOT / "web" / "tests" / "fixtures" / "desk-run" / "events.jsonl",
    ROOT / "web" / "tests" / "fixtures" / "environment-run" / "events.jsonl",
)


class Ctx:
    def __init__(self) -> None:
        self.policy = EnvelopePolicy(version=0)
        self.incumbent = HarnessProfile(agent="ava", harness=HARNESS)
        self.problems: tuple[str, ...] = ()
        self.decision: Decision | None = None
        self.evidence: Evidence | None = None
        self.error: ValidationError | None = None
        self.texts: list[str] = []
        self.loaded: list[Loaded] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def test_the_envelope_names_every_harness_setting() -> None:
    assert set(HARNESS_FIELDS) == set(SETTINGS_FIELDS)


@given(parsers.parse('an envelope whose harness section may change only "{name}"'))
def harness_only(ctx: Ctx, name: str) -> None:
    ctx.policy = EnvelopePolicy.model_validate({"version": 0, "harness": {"may_change": [name]}})


@given(parsers.parse('an envelope whose context section may change only "{name}"'))
def context_only(ctx: Ctx, name: str) -> None:
    ctx.policy = EnvelopePolicy.model_validate({"version": 0, "context": {"may_change": [name]}})


@given("the default envelope")
def default_envelope(ctx: Ctx) -> None:
    ctx.policy = EnvelopePolicy(version=0)


@given(parsers.parse('the seed profile of "{agent}"'))
def seed_profile(ctx: Ctx, agent: str) -> None:
    ctx.incumbent = HarnessProfile(agent=agent, harness=HARNESS)


def candidate(agent: str, **settings: object) -> HarnessProfile:
    return HarnessProfile(
        agent=agent, harness=HARNESS, settings=HarnessSettings.model_validate(settings)
    )


@when(
    parsers.parse(
        'a candidate of "{agent}" turns on "{middleware}" and sets the step limit to {steps:d}'
    )
)
def turns_on_and_sets(ctx: Ctx, agent: str, middleware: str, steps: int) -> None:
    found = candidate(agent, middleware=["loop_guard", middleware], max_steps=steps)
    ctx.problems = harness_envelope_problems(found, ctx.incumbent, ctx.policy)


@when(parsers.parse('a candidate of "{agent}" sets the step limit to {steps:d}'))
def sets_steps(ctx: Ctx, agent: str, steps: int) -> None:
    ctx.problems = harness_envelope_problems(
        candidate(agent, max_steps=steps), ctx.incumbent, ctx.policy
    )


@when(parsers.parse('a candidate of "{agent}" turns on "{middleware}" and keeps the step limit'))
def turns_on(ctx: Ctx, agent: str, middleware: str) -> None:
    found = candidate(agent, middleware=["loop_guard", middleware])
    ctx.problems = harness_envelope_problems(found, ctx.incumbent, ctx.policy)


@when(parsers.parse('a context candidate of "{agent}" changes its instructions'))
def context_changes(ctx: Ctx, agent: str) -> None:
    incumbent = AgentContext(agent=agent, harness=HARNESS, instructions={"resolve": "Be kind."})
    changed = incumbent.model_copy(update={"instructions": {"resolve": "Be precise."}})
    ctx.problems = context_envelope_problems(changed, incumbent, ctx.policy)


@then(parsers.parse('the envelope names "{text}"'))
def names(ctx: Ctx, text: str) -> None:
    assert any(text in problem for problem in ctx.problems), ctx.problems


@then(parsers.parse('the envelope does not name "{text}"'))
def does_not_name(ctx: Ctx, text: str) -> None:
    assert not any(text in problem for problem in ctx.problems), ctx.problems


@then("the envelope names nothing")
def names_nothing(ctx: Ctx) -> None:
    assert ctx.problems == ()


def _summary(candidate: float, incumbent: float) -> PairedSummary:
    def arm(rate: float) -> ArmSummary:
        return ArmSummary(rate=rate, handoff_rate=0.0, tokens=100, episodes=40, alarms=0)

    return PairedSummary(
        n=40,
        repeats=1,
        confidence=0.95,
        candidate=arm(candidate),
        incumbent=arm(incumbent),
        diff=candidate - incumbent,
        low=candidate - incumbent - 0.02,
        high=candidate - incumbent + 0.02,
        excluded=0,
    )


@given("evidence within every bound of the gate policy")
def good_evidence(ctx: Ctx) -> None:
    ctx.evidence = Evidence(
        validation=_summary(0.6, 0.5),
        sealed=SealedEvidence(pooled=_summary(0.62, 0.6), departments=()),
    )


@when(parsers.parse("the gate decides in autonomous mode on a {kind} layer"))
def decides(ctx: Ctx, kind: str) -> None:
    assert ctx.evidence is not None
    policy = GatePolicy(version=0, mode="autonomous")
    ctx.decision = decide(policy, ctx.evidence, (), strict=kind == "strict")


@then(parsers.parse('the outcome is "{outcome}"'))
def outcome_is(ctx: Ctx, outcome: str) -> None:
    assert ctx.decision is not None
    assert ctx.decision.outcome == outcome, ctx.decision.reasons


@then("the envelope reason says a person decides")
def person_decides(ctx: Ctx) -> None:
    assert ctx.decision is not None
    envelope = next(r for r in ctx.decision.reasons if r.rule == "envelope")
    assert envelope.verdict == "hold"
    assert "a person decides" in envelope.text


@when(parsers.parse('an envelope with the layer "{layer}" is loaded'))
def unknown_layer(ctx: Ctx, layer: str) -> None:
    try:
        EnvelopePolicy.model_validate({"version": 0, layer: {"gate": "strict"}})
    except ValidationError as error:
        ctx.error = error


@when(parsers.parse('an envelope whose harness may not "{name}" is loaded'))
def misspelled(ctx: Ctx, name: str) -> None:
    try:
        EnvelopePolicy.model_validate({"version": 0, "harness": {"may_not": [name]}})
    except ValidationError as error:
        ctx.error = error


@then(parsers.parse('it is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert ctx.error is not None
    assert text in str(ctx.error)
    ctx.error = None


@then(parsers.parse('the layer "{layer}" is strict'))
def strict_layer(ctx: Ctx, layer: str) -> None:
    assert is_strict(ctx.policy, layer)  # type: ignore[arg-type]


@then(parsers.parse('the layers "{first}" and "{second}" are standard'))
def standard_layers(ctx: Ctx, first: str, second: str) -> None:
    assert not is_strict(ctx.policy, first)  # type: ignore[arg-type]
    assert not is_strict(ctx.policy, second)  # type: ignore[arg-type]


@given("the logs recorded before Phase 5")
def old_logs(ctx: Ctx) -> None:
    ctx.texts = [path.read_text(encoding="utf-8") for path in OLD_LOGS]


@when("they are loaded")
def they_load(ctx: Ctx) -> None:
    for text in ctx.texts:
        result = load(text)
        assert isinstance(result, Loaded), result
        ctx.loaded.append(result)


@then("every hash verifies")
def hashes_verify(ctx: Ctx) -> None:
    assert len(ctx.loaded) == len(OLD_LOGS)
    assert all(found.log for found in ctx.loaded)
