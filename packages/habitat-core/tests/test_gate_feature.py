"""Step definitions for features/gate.feature (design notes 021 and 059)."""

import json
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.context import ownership_problems
from habitat_core.gate import (
    AutonomyEvidence,
    Decision,
    EpisodeCeiling,
    Evidence,
    GatePolicy,
    GatingRun,
    JudgeCalibration,
    PairedSummary,
    Reason,
    SealedEvidence,
    decide,
    rescored,
    sealed_evidence,
    t_quantile,
    validation_evidence,
)
from tests.registry_logs import FIRST, HARNESS

scenarios("gate.feature")

POLICY = GatePolicy(version=0)


def runs(
    department: str,
    tasks: int,
    candidate_passes: int,
    incumbent_passes: int,
    repeats: int = 1,
    candidate_handoffs: int = 0,
    incumbent_handoffs: int = 0,
    candidate_tokens: int = 1000,
    incumbent_tokens: int = 1000,
    warranted: bool | None = None,
    candidate_seconds: float = 0,
    incumbent_seconds: float = 0,
) -> list[GatingRun]:
    """Tasks 0..n-1, each run `repeats` times per arm; the first k pass, the first h hand off.
    `warranted` is what the grader says of every task's gold (none: not recorded)."""
    found: list[GatingRun] = []
    for task in range(tasks):
        for _ in range(repeats):
            found.append(
                GatingRun(
                    department=department,
                    task_id=str(task),
                    arm="candidate",
                    outcome="pass" if task < candidate_passes else "fail",
                    handed_off=task < candidate_handoffs,
                    tokens=candidate_tokens,
                    handoff_warranted=warranted,
                    seconds=candidate_seconds,
                )
            )
            found.append(
                GatingRun(
                    department=department,
                    task_id=str(task),
                    arm="incumbent",
                    outcome="pass" if task < incumbent_passes else "fail",
                    handed_off=task < incumbent_handoffs,
                    tokens=incumbent_tokens,
                    handoff_warranted=warranted,
                    seconds=incumbent_seconds,
                )
            )
    return found


class Ctx:
    def __init__(self) -> None:
        self.validation = runs("retail", 15, 8, 7)
        self.sealed = runs("retail", 40, 25, 25, repeats=3)
        self.envelope: tuple[str, ...] = ()
        self.sampled: int | None = None
        self.decision: Decision | None = None
        # Note 059: the policy, the ceiling, the judge's calibration and autonomy's evidence.
        self.policy = POLICY
        self.ceiling: EpisodeCeiling | None = None
        self.calibration: JudgeCalibration | None = None
        self.autonomy: AutonomyEvidence | None = None
        self.recorded: dict[str, object] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("the live context resolves 62% of sealed tasks first time right")
def live_sealed(ctx: Ctx) -> None:
    ctx.sealed = runs("retail", 40, 18, 25, repeats=3)


@given("a candidate scores higher than the live context on validation")
def candidate_better_on_validation(ctx: Ctx) -> None:
    ctx.validation = runs("retail", 15, 10, 7)


@given("the candidate resolves 45% of sealed tasks first time right")
def candidate_worse_on_sealed(ctx: Ctx) -> None:
    assert sum(r.outcome == "pass" for r in ctx.sealed if r.arm == "candidate") == 18 * 3


@given("evidence within every bound")
def within_bounds(ctx: Ctx) -> None:
    ctx.validation = runs("retail", 15, 9, 7)
    ctx.sealed = runs("retail", 40, 26, 25, repeats=3)


@given("one gating episode raised a tamper alarm")
def tamper(ctx: Ctx) -> None:
    first = ctx.sealed[0]
    ctx.sealed = [first.model_copy(update={"outcome": "tamper"}), *ctx.sealed[1:]]


@given(parsers.parse("the validation gain is {gain:f}"))
def no_gain(ctx: Ctx, gain: float) -> None:
    ctx.validation = runs("retail", 15, 7, 7)


@given("the candidate hands off in 40% of sealed episodes against 10% for the live context")
def handoffs_rise(ctx: Ctx) -> None:
    ctx.sealed = runs("retail", 40, 26, 25, repeats=3, candidate_handoffs=16, incumbent_handoffs=4)


@given("the candidate uses twice the live context's tokens per episode")
def costly(ctx: Ctx) -> None:
    ctx.sealed = runs("retail", 40, 26, 25, repeats=3, candidate_tokens=2000, incumbent_tokens=1000)


@given("the candidate is a context for another agent")
def other_agent(ctx: Ctx) -> None:
    ctx.envelope = ownership_problems(FIRST, "ben", HARNESS)


@given(parsers.parse("the sealed set was sampled to {sample:d} tasks per department"))
def sampled(ctx: Ctx, sample: int) -> None:
    ctx.sampled = sample


def evidence_of(ctx: Ctx) -> Evidence:
    return Evidence(
        validation=validation_evidence(ctx.validation, ctx.policy),
        sealed=sealed_evidence(ctx.sealed, ctx.policy, ctx.sampled),
    )


@when("the candidate reaches the gate")
def reaches_gate(ctx: Ctx) -> None:
    ctx.decision = decide(
        ctx.policy, evidence_of(ctx), ctx.envelope, ceiling=ctx.ceiling,
        calibration=ctx.calibration,
    )  # fmt: skip


def decided(ctx: Ctx) -> Decision:
    assert ctx.decision is not None
    return ctx.decision


@then("the gate rejects it")
def rejects(ctx: Ctx) -> None:
    assert decided(ctx).outcome == "reject", decided(ctx).reasons


@then("the gate holds it")
def holds(ctx: Ctx) -> None:
    assert decided(ctx).outcome == "hold", decided(ctx).reasons


@then("the gate promotes it")
def promotes(ctx: Ctx) -> None:
    assert decided(ctx).outcome == "promote", decided(ctx).reasons


RULES = {
    "the ceiling": ("ceiling", "reject"),
    "the unwarranted handoffs": ("guard", "hold"),
    "the completion drop": ("completion", "hold"),
    "the time": ("time", "reject"),
    "the sealed result": ("sealed", "reject"),
    "the tamper alarm": ("alarms", "hold"),
    "the validation gain": ("validation", "reject"),
    "the handoff rate": ("guard", "hold"),
    "the cost": ("cost", "reject"),
    "the envelope": ("envelope", "reject"),
}


@then(parsers.parse("a reason names {what}"))
def reason_names(ctx: Ctx, what: str) -> None:
    if what.startswith("the sample of "):
        sample = what.removeprefix("the sample of ")
        found = [r for r in decided(ctx).reasons if r.rule == "sample" and r.verdict == "hold"]
        assert found
        assert sample in found[0].text
        return
    rule, verdict = RULES[what]
    assert any(r.rule == rule and r.verdict == verdict for r in decided(ctx).reasons), decided(
        ctx
    ).reasons


@then(parsers.parse("the 95% two-sided t quantile with {df:d} degrees of freedom is {expected:f}"))
@then(parsers.parse("the 95% two-sided t quantile with {df:d} degree of freedom is {expected:f}"))
def quantile(df: int, expected: float) -> None:
    assert t_quantile(0.975, df) == pytest.approx(expected, abs=5e-4)


# --- The balanced gate (design note 059) ----------------------------------------------------

V1 = GatePolicy(version=1)
RECORDED = Path(__file__).parent / "fixtures" / "library-desk-harness-decision.json"
# The library desk's gate.yaml as it was on 8 Oct 2026 (version 0), and note 059's version 1
# with the same sealed repeats; its ceiling from budgets.yaml.
LIBRARY_V0 = GatePolicy.model_validate({"version": 0, "sealed": {"repeats": 2}})
LIBRARY_V1 = GatePolicy.model_validate({"version": 1, "sealed": {"repeats": 2}})
LIBRARY_CEILING = EpisodeCeiling(tokens=100_000, seconds=600)


def reason(ctx: Ctx, rule: str) -> Reason:
    found = [r for r in decided(ctx).reasons if r.rule == rule]
    assert len(found) == 1, decided(ctx).reasons
    return found[0]


@given("a version 1 gate policy")
def version_one(ctx: Ctx) -> None:
    ctx.policy = V1


@given("the candidate resolves no sealed task while the live context resolves some")
def resolves_none(ctx: Ctx) -> None:
    ctx.sealed = runs("retail", 40, 0, 25, repeats=3)


@given(parsers.parse("a per-episode ceiling of {tokens:d} tokens and {seconds:d} seconds"))
def ceiling(ctx: Ctx, tokens: int, seconds: int) -> None:
    ctx.ceiling = EpisodeCeiling(tokens=tokens, seconds=seconds)


@given(parsers.parse("one of the candidate's sealed episodes used {amount:d} {unit}"))
def costly_episode(ctx: Ctx, amount: int, unit: str) -> None:
    first = next(i for i, r in enumerate(ctx.sealed) if r.arm == "candidate")
    update = {"tokens": amount} if unit == "tokens" else {"seconds": float(amount)}
    ctx.sealed = [
        r.model_copy(update=update) if i == first else r for i, r in enumerate(ctx.sealed)
    ]


@given(
    parsers.parse(
        "the candidate hands off on {candidate:d}% of sealed episodes whose gold has "
        "{gold}, against {incumbent:d}% for the live context"
    )
)
def handoffs_by_warrant(ctx: Ctx, candidate: int, gold: str, incumbent: int) -> None:
    ctx.sealed = runs(
        "retail", 40, 26, 25, repeats=3, candidate_handoffs=40 * candidate // 100,
        incumbent_handoffs=40 * incumbent // 100, warranted=gold == "a handoff",
    )  # fmt: skip


@given(
    parsers.parse(
        "the judges score the candidate's task completion {candidate:f} against {incumbent:f} "
        "for the live context"
    )
)
def completion_scores(ctx: Ctx, candidate: float, incumbent: float) -> None:
    ctx.sealed = [
        r.model_copy(update={"completion": candidate if r.arm == "candidate" else incumbent})
        for r in ctx.sealed
    ]


@given(
    parsers.parse(
        "the completion judge is calibrated on {labels:d} labels at {agreement:d}% agreement "
        "with people"
    )
)
def calibrated(ctx: Ctx, labels: int, agreement: int) -> None:
    ctx.calibration = JudgeCalibration(
        rubric="completion", labels=labels, agreement=agreement / 100
    )


@given("the completion judge is not calibrated")
def not_calibrated(ctx: Ctx) -> None:
    ctx.calibration = None


@given(
    parsers.parse(
        "people reviewed {reviewed:d} of the agent's last {window:d} episodes, all agreeing with "
        "the grader"
    )
)
def reviewed_all_agreeing(ctx: Ctx, reviewed: int, window: int) -> None:
    ctx.autonomy = AutonomyEvidence(
        window=window, episodes=window, reviewed=reviewed, comparable=reviewed, agreeing=reviewed
    )


@given(
    parsers.parse(
        "people reviewed {reviewed:d} of the agent's last {window:d} episodes, {agreeing:d} "
        "agreeing with the grader"
    )
)
def reviewed_some_agreeing(ctx: Ctx, reviewed: int, window: int, agreeing: int) -> None:
    ctx.autonomy = AutonomyEvidence(
        window=window, episodes=window, reviewed=reviewed, comparable=reviewed, agreeing=agreeing
    )


@when("the candidate reaches the gate in autonomous mode")
def reaches_gate_autonomously(ctx: Ctx) -> None:
    ctx.decision = decide(
        ctx.policy, evidence_of(ctx), ctx.envelope, ceiling=ctx.ceiling,
        calibration=ctx.calibration, autonomy=ctx.autonomy,
    )  # fmt: skip


@given(
    "the candidate uses three times the live context's tokens per episode and resolves four "
    "times as many sealed tasks"
)
def costly_but_better(ctx: Ctx) -> None:
    ctx.sealed = runs("retail", 40, 24, 6, repeats=3, candidate_tokens=3000, incumbent_tokens=1000)


@given("the candidate's sealed episodes take twice the live context's seconds")
def slower(ctx: Ctx) -> None:
    ctx.sealed = runs(
        "retail", 40, 26, 25, repeats=3, candidate_seconds=20.0, incumbent_seconds=10.0
    )


@given("no gating episode recorded its seconds")
def no_seconds(ctx: Ctx) -> None:
    assert all(r.seconds == 0 for r in (*ctx.validation, *ctx.sealed))


@then(parsers.parse('the cost reason rejects saying "{text}"'))
def cost_rejects(ctx: Ctx, text: str) -> None:
    found = reason(ctx, "cost")
    assert found.verdict == "reject", found
    assert text in found.text, found


@then(parsers.parse('the {rule} reason is skipped saying "{text}"'))
def skipped_saying(ctx: Ctx, rule: str, text: str) -> None:
    found = reason(ctx, rule)
    assert found.verdict == "skip", found
    assert text in found.text, found


@then("the completion reason is skipped naming the drop and the calibration")
def completion_reported(ctx: Ctx) -> None:
    found = reason(ctx, "completion")
    assert found.verdict == "skip", found
    assert "0.55" in found.text, found
    assert "0.80" in found.text, found
    assert "not calibrated" in found.text, found


@then(parsers.parse("the autonomy reason names the verification rate {value} below {floor}"))
def autonomy_verification(ctx: Ctx, value: str, floor: str) -> None:
    found = reason(ctx, "autonomy")
    assert found.verdict == "hold", found
    assert f"verification rate {value}, below {floor}" in found.text, found


@then(parsers.parse("the autonomy reason names the agreement {value} below {floor}"))
def autonomy_agreement(ctx: Ctx, value: str, floor: str) -> None:
    found = reason(ctx, "autonomy")
    assert found.verdict == "hold", found
    assert f"agreement with the grader {value}, below {floor}" in found.text, found


@then("the autonomy reason passes")
def autonomy_passes(ctx: Ctx) -> None:
    assert reason(ctx, "autonomy").verdict == "pass"


@then("the cost reason passes naming tokens per resolved task")
def cost_passes(ctx: Ctx) -> None:
    found = reason(ctx, "cost")
    assert found.verdict == "pass", found
    assert "tokens per resolved task" in found.text, found


@given("the gate decision recorded on 8 Oct 2026 for the library desk's harness candidate")
def recorded_decision(ctx: Ctx) -> None:
    ctx.recorded = json.loads(RECORDED.read_text())["payload"]


def recorded_evidence(ctx: Ctx) -> Evidence:
    validation = ctx.recorded["validation"]
    sealed = ctx.recorded["sealed"]
    return Evidence(
        validation=PairedSummary.model_validate(validation),
        sealed=SealedEvidence.model_validate(sealed),
    )


@when("it is decided again under the library desk's version 0 policy")
def decided_again(ctx: Ctx) -> None:
    ctx.decision = decide(LIBRARY_V0, recorded_evidence(ctx), ())


@then("every reason equals the recorded one, byte for byte")
def same_reasons(ctx: Ctx) -> None:
    recorded = json.dumps(ctx.recorded["reasons"], sort_keys=True)
    again = json.dumps([r.model_dump(mode="json") for r in decided(ctx).reasons], sort_keys=True)
    assert again == recorded
    assert decided(ctx).outcome == ctx.recorded["outcome"]


@when("it is re-scored under note 059's version 1 policy with the library desk's ceiling")
def rescore(ctx: Ctx) -> None:
    ctx.decision = decide(LIBRARY_V1, rescored(recorded_evidence(ctx)), (), ceiling=LIBRARY_CEILING)


@then("the only reject reason is the validation tie")
def only_validation(ctx: Ctx) -> None:
    rejects = [r for r in decided(ctx).reasons if r.verdict == "reject"]
    assert [r.rule for r in rejects] == ["validation"], decided(ctx).reasons
    assert "43% against 43%" in rejects[0].text


@then(parsers.parse('the cost reason passes at tokens per resolved task "{a}" against "{b}"'))
def cost_per_resolved(ctx: Ctx, a: str, b: str) -> None:
    found = reason(ctx, "cost")
    assert found.verdict == "pass", found
    assert f"tokens per resolved task {a} against {b}" in found.text, found
