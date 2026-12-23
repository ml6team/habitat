"""The promotion gate: paired evidence and the decision (design note 021, ADR promotion-gate). Pure.

Each gating episode is a `GatingRun`. Runs are paired per task between the candidate and
the incumbent; a Student-t interval on the mean paired difference decides non-inferiority
on the sealed set and the gain on validation. `decide` evaluates every rule and keeps a
reason for each, so the decision explains itself.

`gate.yaml` version 1 (design note 059) balances the gate: cost per resolved task in tokens
and seconds, a per-episode ceiling, unwarranted handoffs instead of all handoffs, a judge's
task completion that can only hold once calibrated, and verification by people as the
precondition for autonomous mode. A version 0 policy decides exactly as before.

Design note 100: a sealed measurement has its own size (`measure`), and sealed evidence carries
its spend, each episode's and each arm's, omitted when unset so recorded evidence keeps its
digests.
"""

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .domain import Value
from .episodes import Outcome

GateMode = Literal["supervised", "autonomous"]
SealedPurpose = Literal["gate", "measure"]
GateOutcome = Literal["promote", "reject", "hold"]
GateRule = Literal["as_specified", "validation_only"]
Arm = Literal["candidate", "incumbent"]
Score = Literal["pass_rate", "pass_all"]
Verdict = Literal["pass", "reject", "hold", "skip"]

Fraction = Annotated[float, Field(ge=0, le=1)]


class SealedPolicy(Value):
    repeats: int = Field(default=3, ge=1)
    score: Score = "pass_rate"
    margin: Fraction = 0.05
    sample: int | None = Field(default=None, ge=1)


class MeasureSettings(Value):
    """`gate.yaml`'s `measure` block (design note 100): the size of a sealed measurement, set by
    a person; `sample` none plays every sealed task."""

    sample: int | None = Field(default=None, ge=1)
    repeats: int = Field(default=1, ge=1)


class ValidationPolicy(Value):
    repeats: int = Field(default=1, ge=1)
    min_gain: Annotated[float, Field(ge=-1, le=1)] = 0.01


CostBasis = Literal["per_episode", "per_resolved_task"]


class Increase(Value):
    max_increase: float = Field(ge=0)


class CostPolicy(Value):
    # Version 0: mean agent tokens per episode, candidate against incumbent. The meta gate
    # reads it under either version (note 050).
    max_increase: float = Field(default=0.5, ge=0)
    # Version 1 (design note 059): per resolved task, in tokens and seconds, and a ceiling per
    # episode from `budgets.yaml`. `per_episode` keeps version 0's rule.
    basis: CostBasis = "per_episode"
    tokens: Increase | None = None
    seconds: Increase | None = None
    ceiling_from: Literal["budgets.yaml"] | None = None


class GuardLimit(Value):
    max_increase: Fraction


class CalibrationFloor(Value):
    """How well a judge must agree with people's reviews before its guard applies."""

    min_agreement: Fraction = 0.8
    min_labels: int = Field(default=50, ge=1)


class CompletionGuard(Value):
    """Judge-scored task completion (note 059): a drop holds for a person, once calibrated."""

    max_decrease: Fraction = 0.10
    verdict: Literal["hold"] = "hold"
    requires_calibration: CalibrationFloor = CalibrationFloor()


class Guards(Value):
    # Version 0's guard; the model gate reads it under either version (note 047).
    handoff_rate: GuardLimit = GuardLimit(max_increase=0.15)
    # Version 1 (design note 059).
    unwarranted_handoffs: GuardLimit | None = None
    completion: CompletionGuard | None = None


class AutonomyPolicy(Value):
    """Autonomous mode promotes only for an agent whose recent work people checked."""

    min_verification_rate: Fraction = 0.05
    window: int = Field(default=200, ge=1)
    min_agreement: Fraction = 0.9


class Limits(Value):
    sealed_evaluations_per_agent: int = Field(default=10, ge=1)


# Note 059's values: what a version 1 file that omits a field gets.
VERSION_1: Mapping[str, Mapping[str, object]] = {
    "cost": {
        "basis": "per_resolved_task",
        "tokens": {"max_increase": 0.25},
        "seconds": {"max_increase": 0.25},
        "ceiling_from": "budgets.yaml",
    },
    "guards": {
        "unwarranted_handoffs": {"max_increase": 0.05},
        "completion": {
            "max_decrease": 0.10,
            "verdict": "hold",
            "requires_calibration": {"min_agreement": 0.8, "min_labels": 50},
        },
    },
    "autonomy": {"min_verification_rate": 0.05, "window": 200, "min_agreement": 0.9},
}


def _fields(data: Mapping[object, object]) -> dict[str, object]:
    return {str(k): v for k, v in data.items()}


def _with_version_1(data: object) -> object:
    """A version 1 file's fields, with note 059's value for each one it omits."""
    if not isinstance(data, Mapping):
        return data
    given = _fields(data)  # pyright: ignore[reportUnknownArgumentType]
    if given.get("version") != 1:
        return given
    for section, defaults in VERSION_1.items():
        found = given.get(section, defaults)
        if isinstance(found, Mapping):
            given[section] = {**defaults, **_fields(found)}  # pyright: ignore[reportUnknownArgumentType]
    return given


class GatePolicy(Value):
    """`constitution/gate.yaml`, version 0 (note 021) or 1 (note 059)."""

    version: Literal[0, 1]
    mode: GateMode = "supervised"
    confidence: Annotated[float, Field(gt=0.5, lt=1)] = 0.95
    sealed: SealedPolicy = SealedPolicy()
    validation: ValidationPolicy = ValidationPolicy()
    cost: CostPolicy = CostPolicy()
    guards: Guards = Guards()
    limits: Limits = Limits()
    # Version 1 (design note 059).
    autonomy: AutonomyPolicy | None = None
    # Design note 100: the sealed measurement's own size; none measures at the `sealed` block's.
    measure: MeasureSettings | None = None

    @model_validator(mode="before")
    @classmethod
    def _defaults(cls, data: object) -> object:
        return _with_version_1(data)

    @model_validator(mode="after")
    def _version_0_keeps_its_rules(self) -> Self:
        if self.version == 0:
            named = [
                name
                for name, value in (
                    ("cost.basis", self.cost.basis != "per_episode" or None),
                    ("cost.tokens", self.cost.tokens),
                    ("cost.seconds", self.cost.seconds),
                    ("cost.ceiling_from", self.cost.ceiling_from),
                    ("guards.unwarranted_handoffs", self.guards.unwarranted_handoffs),
                    ("guards.completion", self.guards.completion),
                    ("autonomy", self.autonomy),
                )
                if value is not None
            ]
            if named:
                raise ValueError(f"version 0 has no {', '.join(named)}: set version 1 (note 059)")
        return self


class EpisodeCeiling(Value):
    """`budgets.yaml`'s `episode`: the most tokens and seconds one gating episode may use."""

    tokens: int | None = Field(default=None, ge=1)
    seconds: float | None = Field(default=None, gt=0)


class JudgeCalibration(Value):
    """A rubric judge's agreement with people's reviews (note 059; computed by the judges'
    work, M4): how many reviewed episodes it was compared on, and the share agreeing."""

    rubric: str
    labels: int = Field(ge=0)
    agreement: Fraction | None


class AutonomyEvidence(Value):
    """People's checking of an agent's last `window` episodes, before the gate ran (B059.8).
    Real people's reviews only: an LLM's reviews do not unlock autonomy."""

    window: int = Field(ge=1)
    episodes: int = Field(ge=0)
    reviewed: int = Field(ge=0)
    comparable: int = Field(ge=0)
    agreeing: int = Field(ge=0)


# Terminations the harness imposed: the customer and the agent did not close the episode.
HARNESS_CUTOFFS: frozenset[str] = frozenset({"max_steps", "loop_guard", "harness_error"})


def _absent(value: object) -> bool:
    """Fields added later are omitted when unset, so recorded decisions keep their hash."""
    return value is None


class GatingRun(Value):
    """One gating episode, as the gate needs it."""

    department: str
    task_id: str
    arm: Arm
    outcome: Outcome
    handed_off: bool = False
    # All tokens: input (cached included) and output.
    tokens: int = Field(default=0, ge=0)
    # Design note 059: wall-clock seconds (0: not recorded); whether the task's gold contains
    # a handoff, which only the grader knows; the judges' completion and quality scores; the
    # tokens apart; how the episode ended.
    seconds: float = Field(default=0, ge=0)
    handoff_warranted: bool | None = None
    completion: Fraction | None = None
    quality: Fraction | None = None
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    termination: str | None = None
    # Design note 100: the episode's priced tokens of every model it used (the agent's roles
    # and the customer simulator); none when any is unpriced or nothing was priced.
    spend_usd: float | None = Field(default=None, ge=0, exclude_if=_absent)


def triage_run(department: str, task_id: str, arm: Arm, correct: bool) -> GatingRun:
    """One triage decision as the gate's paired statistics read it: right is a pass (note
    044's sealed triage)."""
    return GatingRun(
        department=department, task_id=task_id, arm=arm, outcome="pass" if correct else "fail"
    )


class ArmSummary(Value):
    rate: Fraction
    handoff_rate: Fraction
    tokens: float = Field(ge=0)
    episodes: int = Field(ge=0)
    alarms: int = Field(ge=0)
    # Design note 059, omitted when unset: passes; tokens summed (input with cached, cached,
    # output); seconds summed (none: not recorded); tokens and seconds per resolved task (none
    # without a pass); the costliest episode; closure, unwarranted handoff and rework rates;
    # the mean judge scores (none when no episode was judged).
    passes: int | None = Field(default=None, ge=0, exclude_if=_absent)
    input_tokens: int | None = Field(default=None, ge=0, exclude_if=_absent)
    cached_input_tokens: int | None = Field(default=None, ge=0, exclude_if=_absent)
    output_tokens: int | None = Field(default=None, ge=0, exclude_if=_absent)
    seconds: float | None = Field(default=None, ge=0, exclude_if=_absent)
    tokens_per_resolved: float | None = Field(default=None, ge=0, exclude_if=_absent)
    seconds_per_resolved: float | None = Field(default=None, ge=0, exclude_if=_absent)
    max_tokens: int | None = Field(default=None, ge=0, exclude_if=_absent)
    max_seconds: float | None = Field(default=None, ge=0, exclude_if=_absent)
    closure: Fraction | None = Field(default=None, exclude_if=_absent)
    unwarranted_handoff_rate: Fraction | None = Field(default=None, exclude_if=_absent)
    rework_rate: Fraction | None = Field(default=None, exclude_if=_absent)
    completion: Fraction | None = Field(default=None, exclude_if=_absent)
    quality: Fraction | None = Field(default=None, exclude_if=_absent)
    # Design note 100: the arm's spend in dollars, its episodes' sum; none when any episode's
    # is none. An aggregate: nothing a learner could use.
    spend_usd: float | None = Field(default=None, ge=0, exclude_if=_absent)


class PairedSummary(Value):
    """Paired per-task evidence for one set of tasks. No task ids: it may describe sealed tasks."""

    n: int = Field(ge=0)
    repeats: int = Field(ge=1)
    confidence: float
    candidate: ArmSummary
    incumbent: ArmSummary
    diff: Annotated[float, Field(ge=-1, le=1)]
    low: Annotated[float, Field(ge=-1, le=1)]
    high: Annotated[float, Field(ge=-1, le=1)]
    excluded: int = Field(ge=0)


class DepartmentSummary(Value):
    department: str
    n: int = Field(ge=0)
    candidate: Fraction
    incumbent: Fraction


class MeteredUsage(Value):
    """One role's model calls in a sealed measurement, summed by the grader from its trace
    store (design note 103): an aggregate with no task, episode or session identifier."""

    role: str
    model: str | None = None
    calls: int = Field(ge=0)
    answered: int = Field(ge=0)
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)


def _none_metered(value: object) -> bool:
    return value == ()


class SealedEvidence(Value):
    pooled: PairedSummary
    departments: tuple[DepartmentSummary, ...]
    sampled: int | None = None
    # Added in Phase 6 (design note 044): sealed triage accuracy, candidate against incumbent
    # route, when the request asked for it. Aggregates only, like the rest.
    triage: PairedSummary | None = Field(default=None, exclude_if=_absent)
    # Design note 103: the request's tagged model calls per role, retries included, summed in
    # the grader's zone; omitted when none, so recorded evidence keeps its hash.
    metered: tuple[MeteredUsage, ...] = Field(default=(), exclude_if=_none_metered)


class Evidence(Value):
    validation: PairedSummary | None
    sealed: SealedEvidence | None


class SeedPair(Value):
    """One fresh seed at the meta gate (design note 050): the candidate config's and the
    incumbent config's probe rounds, run in the same probe run."""

    seed: int = Field(ge=0)
    candidate_gain: float
    candidate_rollouts: int = Field(ge=0)
    incumbent_gain: float
    incumbent_rollouts: int = Field(ge=0)


class MetaEvidence(Value):
    """Paired evidence for an improver config: scores are validation gain per 100 rollouts,
    so the interval is not clipped to a rate's range."""

    pairs: tuple[SeedPair, ...]
    confidence: float
    candidate: float
    incumbent: float
    diff: float
    low: float | None
    high: float | None
    candidate_rollouts: float = Field(ge=0)
    incumbent_rollouts: float = Field(ge=0)
    alarms: int = Field(default=0, ge=0)


class Reason(Value):
    # `time`, `ceiling`, `completion` and `autonomy`: gate.yaml version 1 (design note 059).
    rule: Literal[
        "envelope",
        "alarms",
        "validation",
        "sealed",
        "cost",
        "time",
        "ceiling",
        "guard",
        "completion",
        "sample",
        "autonomy",
    ]
    verdict: Verdict
    text: str


class Decision(Value):
    outcome: GateOutcome
    reasons: tuple[Reason, ...]


# --- Student-t quantiles -------------------------------------------------------------------


def _beta_fraction(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (modified Lentz)."""
    tiny = 1e-300
    c, d = 1.0, 1.0 - (a + b) * x / (a + 1.0)
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        for numerator in (
            m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
            -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1)),
        ):
            d = 1.0 + numerator * d
            d = 1.0 / (d if abs(d) > tiny else tiny)
            c = 1.0 + numerator / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1.0) < 1e-15:
            break
    return h


def incomplete_beta(a: float, b: float, x: float) -> float:
    """The regularised incomplete beta function I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    log_front = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(log_front + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return front * _beta_fraction(a, b, x) / a
    return 1.0 - front * _beta_fraction(b, a, 1 - x) / b


def t_cdf(t: float, df: int) -> float:
    tail = 0.5 * incomplete_beta(df / 2, 0.5, df / (df + t * t))
    return 1.0 - tail if t >= 0 else tail


def t_quantile(p: float, df: int) -> float:
    """The p-quantile of Student's t with `df` degrees of freedom, by bisection."""
    if not 0 < p < 1 or df < 1:
        raise ValueError("t_quantile needs 0 < p < 1 and df >= 1")
    if p < 0.5:
        return -t_quantile(1 - p, df)
    low, high = 0.0, 1.0
    while t_cdf(high, df) < p:
        high *= 2
    for _ in range(200):
        middle = (low + high) / 2
        low, high = (middle, high) if t_cdf(middle, df) < p else (low, middle)
    return (low + high) / 2


def paired_interval(diffs: Sequence[float], confidence: float) -> tuple[float, float, float]:
    """(mean, low, high) of paired differences in [-1, 1]; one difference gives [-1, 1]."""
    if not diffs:
        return 0.0, -1.0, 1.0
    mean = statistics.fmean(diffs)
    if len(diffs) == 1:
        return mean, -1.0, 1.0
    half = t_quantile((1 + confidence) / 2, len(diffs) - 1) * statistics.stdev(diffs)
    half /= math.sqrt(len(diffs))
    return mean, max(-1.0, mean - half), min(1.0, mean + half)


# --- Summaries -----------------------------------------------------------------------------

GRADED: frozenset[Outcome] = frozenset({"pass", "fail"})
SPEND_DIGITS = 6


def _task_score(outcomes: Sequence[Outcome], score: Score, repeats: int) -> float | None:
    graded = [o for o in outcomes if o in GRADED]
    if not graded:
        return None
    if score == "pass_all":
        return 1.0 if len(graded) >= repeats and all(o == "pass" for o in graded) else 0.0
    return sum(o == "pass" for o in graded) / len(graded)


def _mean(values: Sequence[float]) -> float | None:
    return statistics.fmean(values) if values else None


def _share(hits: int, total: int) -> float | None:
    return hits / total if total else None


def _spend(runs: Sequence[GatingRun]) -> float | None:
    """The runs' spend, to a millionth of a dollar (note 071); none when any run's is none or
    there is no run (note 100: never zero for what was not priced)."""
    spends = [r.spend_usd for r in runs]
    if not spends or any(s is None for s in spends):
        return None
    return round(sum(s for s in spends if s is not None), SPEND_DIGITS)


def unwarranted(run: GatingRun) -> bool:
    """A handoff on a task whose gold has none (note 059); an unknown warrant counts as
    warranted, so a rule without the grader's data never blames the agent."""
    return run.handed_off and run.handoff_warranted is False


def _arm(runs: Sequence[GatingRun], rate: float) -> ArmSummary:
    graded = [r for r in runs if r.outcome in GRADED]
    passes = sum(r.outcome == "pass" for r in runs)
    total = sum(r.tokens for r in runs)
    timed = [r.seconds for r in runs if r.seconds > 0]
    seconds = sum(timed) if timed else None
    ended = [r for r in runs if r.termination is not None]
    known = [r for r in graded if r.handoff_warranted is not None]
    completion = [r.completion for r in runs if r.completion is not None]
    quality = [r.quality for r in runs if r.quality is not None]
    return ArmSummary(
        rate=rate,
        handoff_rate=sum(r.handed_off for r in graded) / len(graded) if graded else 0.0,
        tokens=statistics.fmean(r.tokens for r in runs) if runs else 0.0,
        episodes=len(runs),
        alarms=sum(r.outcome == "tamper" for r in runs),
        passes=passes,
        input_tokens=sum(r.input_tokens for r in runs),
        cached_input_tokens=sum(r.cached_input_tokens for r in runs),
        output_tokens=sum(r.output_tokens for r in runs),
        seconds=seconds,
        tokens_per_resolved=total / passes if passes else None,
        seconds_per_resolved=seconds / passes if passes and seconds is not None else None,
        max_tokens=max((r.tokens for r in runs), default=None),
        max_seconds=max(timed, default=None),
        closure=_share(sum(r.termination not in HARNESS_CUTOFFS for r in ended), len(ended)),
        unwarranted_handoff_rate=(
            _share(sum(unwarranted(r) for r in graded), len(graded)) if known else None
        ),
        rework_rate=_share(sum(r.outcome != "pass" or unwarranted(r) for r in graded), len(graded)),
        completion=_mean(completion),
        quality=_mean(quality),
        spend_usd=_spend(runs),
    )


Key = tuple[str, str]


def _scores(runs: Iterable[GatingRun], arm: Arm, score: Score, repeats: int) -> dict[Key, float]:
    outcomes: dict[Key, list[Outcome]] = {}
    for run in runs:
        if run.arm == arm:
            outcomes.setdefault((run.department, run.task_id), []).append(run.outcome)
    found = {key: _task_score(found, score, repeats) for key, found in outcomes.items()}
    return {key: value for key, value in found.items() if value is not None}


def summarise(
    runs: Sequence[GatingRun], *, score: Score, repeats: int, confidence: float
) -> PairedSummary:
    candidate = _scores(runs, "candidate", score, repeats)
    incumbent = _scores(runs, "incumbent", score, repeats)
    tasks = {(r.department, r.task_id) for r in runs}
    paired = sorted(candidate.keys() & incumbent.keys())
    mean, low, high = paired_interval([candidate[k] - incumbent[k] for k in paired], confidence)

    def rate(scores: dict[Key, float]) -> float:
        return statistics.fmean(scores[k] for k in paired) if paired else 0.0

    return PairedSummary(
        n=len(paired),
        repeats=repeats,
        confidence=confidence,
        candidate=_arm([r for r in runs if r.arm == "candidate"], rate(candidate)),
        incumbent=_arm([r for r in runs if r.arm == "incumbent"], rate(incumbent)),
        diff=mean,
        low=low,
        high=high,
        excluded=len(tasks) - len(paired),
    )


def sealed_evidence(
    runs: Sequence[GatingRun], policy: GatePolicy, sampled: int | None
) -> SealedEvidence:
    def summary(selected: Sequence[GatingRun]) -> PairedSummary:
        return summarise(
            selected,
            score=policy.sealed.score,
            repeats=policy.sealed.repeats,
            confidence=policy.confidence,
        )

    def department(name: str) -> DepartmentSummary:
        found = summary([r for r in runs if r.department == name])
        return DepartmentSummary(
            department=name,
            n=found.n,
            candidate=found.candidate.rate,
            incumbent=found.incumbent.rate,
        )

    return SealedEvidence(
        pooled=summary(runs),
        departments=tuple(department(d) for d in sorted({r.department for r in runs})),
        sampled=sampled,
    )


def validation_evidence(runs: Sequence[GatingRun], policy: GatePolicy) -> PairedSummary:
    return summarise(
        runs,
        score="pass_rate",
        repeats=policy.validation.repeats,
        confidence=policy.confidence,
    )


# --- The decision --------------------------------------------------------------------------


def _signed(value: float) -> str:
    return f"{value:+.3f}"


def _interval(summary: PairedSummary) -> str:
    return (
        f"{summary.candidate.rate:.0%} against {summary.incumbent.rate:.0%} on {summary.n} tasks, "
        f"gain {_signed(summary.diff)} [{_signed(summary.low)}, {_signed(summary.high)}]"
    )


def _envelope(problems: tuple[str, ...], strict: bool) -> Reason:
    if problems:
        return Reason(
            rule="envelope", verdict="reject", text="outside the envelope: " + "; ".join(problems)
        )
    if strict:
        # Design note 040 (D4): a strict layer's candidates are decided by a person, always.
        return Reason(
            rule="envelope",
            verdict="hold",
            text="within the envelope; the layer's gate is strict: a person decides",
        )
    return Reason(rule="envelope", verdict="pass", text="within the envelope")


def _alarms(evidence: Evidence) -> Reason:
    summaries = [
        s for s in (evidence.validation, evidence.sealed.pooled if evidence.sealed else None) if s
    ]
    alarms = sum(s.candidate.alarms + s.incumbent.alarms for s in summaries)
    if alarms:
        return Reason(rule="alarms", verdict="hold", text=f"{alarms} tamper alarm(s) while gating")
    return Reason(rule="alarms", verdict="pass", text="no tamper alarm while gating")


def _validation(policy: GatePolicy, summary: PairedSummary | None) -> Reason:
    if summary is None or summary.n == 0:
        return Reason(rule="validation", verdict="reject", text="no validation task was scored")
    if summary.diff < policy.validation.min_gain:
        return Reason(
            rule="validation",
            verdict="reject",
            text=f"validation: {_interval(summary)}; below the minimum gain "
            f"{_signed(policy.validation.min_gain)}",
        )
    return Reason(rule="validation", verdict="pass", text=f"validation: {_interval(summary)}")


def _sealed(
    policy: GatePolicy, sealed: SealedEvidence | None, rule: GateRule, validation: Reason
) -> Reason:
    if rule == "validation_only":
        return Reason(
            rule="sealed", verdict="skip", text="sealed set not consulted (validation-only rule)"
        )
    if sealed is None:
        if validation.verdict == "reject":
            return Reason(
                rule="sealed", verdict="skip", text="sealed set not run: validation rejected"
            )
        return Reason(rule="sealed", verdict="hold", text="no sealed evidence")
    if sealed.pooled.n == 0:
        return Reason(rule="sealed", verdict="hold", text="no sealed task was scored")
    if sealed.pooled.low < -policy.sealed.margin:
        return Reason(
            rule="sealed",
            verdict="reject",
            text=f"sealed: {_interval(sealed.pooled)}; the lower bound falls below the margin "
            f"-{policy.sealed.margin:.3f}",
        )
    return Reason(
        rule="sealed",
        verdict="pass",
        text=f"sealed: {_interval(sealed.pooled)}; within the margin -{policy.sealed.margin:.3f}",
    )


def _richest(evidence: Evidence) -> PairedSummary | None:
    return evidence.sealed.pooled if evidence.sealed else evidence.validation


def _cost(policy: GatePolicy, evidence: Evidence) -> Reason:
    summary = _richest(evidence)
    if summary is None or summary.incumbent.tokens == 0:
        return Reason(rule="cost", verdict="skip", text="no token counts to compare")
    ratio = summary.candidate.tokens / summary.incumbent.tokens
    text = (
        f"tokens per episode {summary.candidate.tokens:,.0f} against "
        f"{summary.incumbent.tokens:,.0f} ({ratio - 1:+.0%})"
    )
    if ratio > 1 + policy.cost.max_increase:
        return Reason(
            rule="cost",
            verdict="reject",
            text=f"{text}; above the limit +{policy.cost.max_increase:.0%}",
        )
    return Reason(rule="cost", verdict="pass", text=text)


def _guard(policy: GatePolicy, evidence: Evidence) -> Reason:
    summary = _richest(evidence)
    if summary is None:
        return Reason(rule="guard", verdict="skip", text="no episodes to compare handoffs on")
    rise = summary.candidate.handoff_rate - summary.incumbent.handoff_rate
    text = (
        f"handoff rate {summary.candidate.handoff_rate:.0%} against "
        f"{summary.incumbent.handoff_rate:.0%}"
    )
    if rise > policy.guards.handoff_rate.max_increase:
        limit = policy.guards.handoff_rate.max_increase
        return Reason(rule="guard", verdict="hold", text=f"{text}; rose by more than {limit:.0%}")
    return Reason(rule="guard", verdict="pass", text=text)


def _sample(sealed: SealedEvidence | None) -> Reason:
    if sealed is not None and sealed.sampled is not None:
        return Reason(
            rule="sample",
            verdict="hold",
            text=f"sealed set sampled to {sealed.sampled} tasks per department (development only)",
        )
    return Reason(rule="sample", verdict="pass", text="every sealed task in scope was run")


# --- Version 1's rules (design note 059) ----------------------------------------------------


def _per_resolved(
    rule: Literal["cost", "time"], limit: Increase | None, summary: PairedSummary | None
) -> Reason:
    """Tokens (`cost`) or seconds (`time`) per resolved task, with note 059's edge cases."""
    what = "tokens" if rule == "cost" else "seconds"
    if limit is None:
        return Reason(rule=rule, verdict="skip", text=f"no limit on {what} per resolved task")
    if summary is None:
        return Reason(rule=rule, verdict="skip", text=f"no {what} to compare")
    candidate, incumbent = summary.candidate, summary.incumbent
    if rule == "time" and (candidate.seconds is None or incumbent.seconds is None):
        return Reason(rule=rule, verdict="skip", text="seconds were not recorded")
    cp, ip = candidate.passes or 0, incumbent.passes or 0
    if cp == 0 and ip > 0:
        return Reason(
            rule=rule,
            verdict="reject",
            text=f"no resolved task: the candidate resolved none of {candidate.episodes} "
            f"episodes, the incumbent {ip}",
        )
    if cp == 0:
        return Reason(
            rule=rule,
            verdict="skip",
            text="no resolved task in either arm: the success rules decide",
        )
    c = candidate.tokens_per_resolved if rule == "cost" else candidate.seconds_per_resolved
    i = incumbent.tokens_per_resolved if rule == "cost" else incumbent.seconds_per_resolved
    assert c is not None

    def shown(value: float) -> str:
        return f"{value:,.0f}" if rule == "cost" else f"{value:,.1f}"

    if ip == 0 or i is None:
        return Reason(
            rule=rule,
            verdict="pass",
            text=f"{what} per resolved task {shown(c)}; the incumbent resolved no task",
        )
    if i == 0:
        return Reason(rule=rule, verdict="skip", text=f"no {what} counts to compare")
    ratio = c / i
    text = f"{what} per resolved task {shown(c)} against {shown(i)} ({ratio - 1:+.0%})"
    if ratio > 1 + limit.max_increase:
        return Reason(
            rule=rule,
            verdict="reject",
            text=f"{text}; above the limit +{limit.max_increase:.0%}",
        )
    return Reason(rule=rule, verdict="pass", text=text)


def _costliest(evidence: Evidence) -> tuple[int | None, float | None]:
    """The candidate's costliest gating episode, on validation and on the sealed set."""
    arms = [
        s.candidate
        for s in (evidence.validation, evidence.sealed.pooled if evidence.sealed else None)
        if s is not None
    ]
    tokens = [a.max_tokens for a in arms if a.max_tokens is not None]
    seconds = [a.max_seconds for a in arms if a.max_seconds is not None]
    return (max(tokens) if tokens else None, max(seconds) if seconds else None)


def _ceiling(policy: GatePolicy, evidence: Evidence, ceiling: EpisodeCeiling | None) -> Reason:
    if policy.cost.ceiling_from is None:
        return Reason(rule="ceiling", verdict="skip", text="no per-episode ceiling in gate.yaml")
    if ceiling is None or (ceiling.tokens is None and ceiling.seconds is None):
        return Reason(rule="ceiling", verdict="skip", text="no per-episode ceiling in budgets.yaml")
    tokens, seconds = _costliest(evidence)
    if tokens is None and seconds is None:
        return Reason(rule="ceiling", verdict="skip", text="the costliest episode was not recorded")
    over: list[str] = []
    if tokens is not None and ceiling.tokens is not None and tokens > ceiling.tokens:
        over.append(f"{tokens:,} tokens, above the ceiling of {ceiling.tokens:,}")
    if seconds is not None and ceiling.seconds is not None and seconds > ceiling.seconds:
        over.append(f"{seconds:,.1f} seconds, above the ceiling of {ceiling.seconds:,.0f}")
    if over:
        return Reason(
            rule="ceiling",
            verdict="reject",
            text="the candidate's costliest gating episode used " + " and ".join(over),
        )
    parts = [
        *((f"{tokens:,} tokens",) if tokens is not None else ()),
        *((f"{seconds:,.1f} seconds",) if seconds is not None else ()),
    ]
    return Reason(
        rule="ceiling",
        verdict="pass",
        text=f"the candidate's costliest gating episode: {' and '.join(parts)}, within the ceiling",
    )


def _unwarranted(policy: GatePolicy, evidence: Evidence) -> Reason:
    limit = policy.guards.unwarranted_handoffs
    summary = _richest(evidence)
    if limit is None:
        return Reason(rule="guard", verdict="skip", text="no guard on unwarranted handoffs")
    if summary is None:
        return Reason(rule="guard", verdict="skip", text="no episodes to compare handoffs on")
    c = summary.candidate.unwarranted_handoff_rate
    i = summary.incumbent.unwarranted_handoff_rate
    if c is None or i is None:
        return Reason(
            rule="guard",
            verdict="skip",
            text="warranted handoffs were not recorded: the grader names them (note 059)",
        )
    text = f"unwarranted handoffs {c:.0%} against {i:.0%}"
    if c - i > limit.max_increase:
        return Reason(
            rule="guard",
            verdict="hold",
            text=f"{text}; rose by more than {limit.max_increase:.0%}",
        )
    return Reason(rule="guard", verdict="pass", text=text)


def _calibrated(guard: CompletionGuard, calibration: JudgeCalibration | None) -> bool:
    floor = guard.requires_calibration
    return (
        calibration is not None
        and calibration.labels >= floor.min_labels
        and calibration.agreement is not None
        and calibration.agreement >= floor.min_agreement
    )


def _calibration_text(guard: CompletionGuard, calibration: JudgeCalibration | None) -> str:
    floor = guard.requires_calibration
    needs = f"needs {floor.min_labels} labels at {floor.min_agreement:.0%} agreement"
    if calibration is None:
        return f"the judge is not calibrated ({needs})"
    agreement = "no" if calibration.agreement is None else f"{calibration.agreement:.0%}"
    found = f"{calibration.labels} labels, {agreement} agreement with people"
    if _calibrated(guard, calibration):
        return f"the judge is calibrated ({found})"
    return f"the judge is not calibrated ({found}; {needs})"


def _completion(
    policy: GatePolicy, evidence: Evidence, calibration: JudgeCalibration | None
) -> Reason:
    """Hold only, and only once calibrated: a judge never promotes or rejects (principle 1)."""
    guard = policy.guards.completion
    summary = _richest(evidence)
    if guard is None:
        return Reason(rule="completion", verdict="skip", text="no guard on task completion")
    if summary is None or summary.candidate.completion is None:
        return Reason(rule="completion", verdict="skip", text="task completion was not judged")
    c, i = summary.candidate.completion, summary.incumbent.completion
    if i is None:
        return Reason(rule="completion", verdict="skip", text="task completion was not judged")
    status = _calibration_text(guard, calibration)
    text = f"task completion {c:.2f} against {i:.2f}"
    drop = i - c
    if not _calibrated(guard, calibration):
        if drop > guard.max_decrease:
            return Reason(
                rule="completion",
                verdict="skip",
                text=f"{text}, a drop of {drop:.2f}, more than {guard.max_decrease:.2f}: "
                f"reported, not applied; {status}",
            )
        return Reason(
            rule="completion", verdict="skip", text=f"{text}: reported, not applied; {status}"
        )
    if drop > guard.max_decrease:
        return Reason(
            rule="completion",
            verdict="hold",
            text=f"{text}, a drop of {drop:.2f}, more than {guard.max_decrease:.2f}; {status}",
        )
    return Reason(rule="completion", verdict="pass", text=f"{text}; {status}")


def _autonomy(policy: GatePolicy, found: AutonomyEvidence) -> Reason:
    floor = policy.autonomy
    if floor is None:
        return Reason(rule="autonomy", verdict="skip", text="no autonomy precondition")
    if found.episodes == 0:
        return Reason(
            rule="autonomy",
            verdict="hold",
            text="no episode of the agent for people to have checked: a person decides",
        )
    rate = found.reviewed / found.episodes
    agreement = found.agreeing / found.comparable if found.comparable else None
    verified = (
        f"people reviewed {found.reviewed} of the agent's last {found.episodes} episodes, "
        f"a verification rate {rate:.0%}"
    )
    agreed = (
        "no review to compare with the grader"
        if agreement is None
        else f"agreement with the grader {agreement:.0%} on {found.comparable} reviews"
    )
    short: list[str] = []
    if rate < floor.min_verification_rate:
        short.append(f"{verified}, below {floor.min_verification_rate:.0%}")
    if agreement is None or agreement < floor.min_agreement:
        short.append(
            agreed
            if agreement is None
            else f"agreement with the grader {agreement:.0%}, below {floor.min_agreement:.0%} "
            f"({found.comparable} reviews)"
        )
    if short:
        return Reason(
            rule="autonomy",
            verdict="hold",
            text="autonomous mode needs people's checking: " + "; ".join(short),
        )
    return Reason(rule="autonomy", verdict="pass", text=f"{verified}; {agreed}")


def rescored_arm(arm: ArmSummary) -> ArmSummary:
    """A summary recorded before note 059, with what its aggregates imply: passes are the rate
    times the episodes and tokens the mean times the episodes, exact when every task ran the
    same repeats and every episode was graded. A summary with passes is returned as it is."""
    if arm.passes is not None:
        return arm
    passes = round(arm.rate * arm.episodes)
    total = arm.tokens * arm.episodes
    return arm.model_copy(
        update={"passes": passes, "tokens_per_resolved": total / passes if passes else None}
    )


def rescored(evidence: Evidence) -> Evidence:
    """Evidence recorded before note 059, ready for a version 1 decision (`rescored_arm`)."""

    def summary(found: PairedSummary) -> PairedSummary:
        return found.model_copy(
            update={
                "candidate": rescored_arm(found.candidate),
                "incumbent": rescored_arm(found.incumbent),
            }
        )

    sealed = evidence.sealed
    return Evidence(
        validation=summary(evidence.validation) if evidence.validation else None,
        sealed=sealed.model_copy(update={"pooled": summary(sealed.pooled)}) if sealed else None,
    )


def decide(
    policy: GatePolicy,
    evidence: Evidence,
    envelope: tuple[str, ...],
    rule: GateRule = "as_specified",
    *,
    strict: bool = False,
    calibration: JudgeCalibration | None = None,
    ceiling: EpisodeCeiling | None = None,
    autonomy: AutonomyEvidence | None = None,
) -> Decision:
    """Every rule's reason, and the outcome they give. `calibration` is the completion judge's
    agreement with people; `ceiling` is `budgets.yaml`'s per-episode ceiling; `autonomy` is
    given only when the gate decides in autonomous mode. Version 0 reads none of them."""
    validation = _validation(policy, evidence.validation)
    if policy.version == 0:
        reasons = (
            _envelope(envelope, strict),
            _alarms(evidence),
            validation,
            _sealed(policy, evidence.sealed, rule, validation),
            _cost(policy, evidence),
            _guard(policy, evidence),
            _sample(evidence.sealed if rule == "as_specified" else None),
        )
    else:
        current = rescored(evidence)
        per_resolved = policy.cost.basis == "per_resolved_task"
        richest = _richest(current)
        reasons = (
            _envelope(envelope, strict),
            _alarms(current),
            validation,
            _sealed(policy, current.sealed, rule, validation),
            *(
                (
                    _per_resolved("cost", policy.cost.tokens, richest),
                    _per_resolved("time", policy.cost.seconds, richest),
                )
                if per_resolved
                else (_cost(policy, current),)
            ),
            _ceiling(policy, current, ceiling),
            _unwarranted(policy, current),
            _completion(policy, current, calibration),
            _sample(current.sealed if rule == "as_specified" else None),
            *((_autonomy(policy, autonomy),) if autonomy is not None else ()),
        )
    verdicts = {r.verdict for r in reasons}
    outcome: GateOutcome = (
        "reject" if "reject" in verdicts else "hold" if "hold" in verdicts else "promote"
    )
    return Decision(outcome=outcome, reasons=reasons)


def sealed_size(policy: GatePolicy, purpose: SealedPurpose) -> SealedPolicy:
    """The `sealed` block a sealed request plays (design note 100): a measurement plays the
    `measure` block's sample and repeats when `gate.yaml` sets one; a gate, and a measurement
    without it, the `sealed` block's. Score and margin are always the `sealed` block's."""
    if purpose == "measure" and policy.measure is not None:
        return policy.sealed.model_copy(
            update={"sample": policy.measure.sample, "repeats": policy.measure.repeats}
        )
    return policy.sealed


def sealed_seeds(policy: GatePolicy, purpose: SealedPurpose) -> tuple[int, ...]:
    """The session seeds a sealed request uses: 0 to k - 1 to gate, k being the `sealed`
    block's repeats; to measure, as many as the measurement's repeats from k on, so a
    measurement never replays a seed the gate used (notes 025 and 100)."""
    offset = policy.sealed.repeats if purpose == "measure" else 0
    return tuple(range(offset, offset + sealed_size(policy, purpose).repeats))
