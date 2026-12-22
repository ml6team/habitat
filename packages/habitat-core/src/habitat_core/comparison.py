"""The layer comparison (design note 105): its spec, the calibrated threshold, the block's rule
(graduation, futility, the cap), the simulation that calibrates the rule, and the claims (exact
paired tests with Holm, "as good, cheaper", drift tolerance). Then the run's pure pieces, which
control's runner (`habitat_control.shell.comparison`) asks what to do next: the registration
and its digest (B105.2), the fold over the run's events, each block's stop (B105.7), the
claims and the utility per candidate, the hand-over (B105.13), the factorial's cells and
estimates (B105.12), and the report (B105.14). Pure.

Each layer's frozen candidate plays the held-out draw block by block, paired task by task with
the baseline condition's first episode (note 119). Only discordant pairs carry information
about which arm is better: a candidate *wins* a pair when it passes a task the baseline failed
and *loses* one when it fails a task the baseline passed. After each block:
- it **graduates** when P(it wins a discordant pair with probability above 1/2), under a
  uniform prior, reaches the calibrated threshold;
- it **stops for futility** when the predictive probability of graduating at a later look,
  by the cap, falls below the futility bound;
- it **ends inconclusive** at the cap.

Statistical choices, each documented where it is made:
- `p_better` and `mcnemar_exact` are exact binomial sums, not approximations.
- The predictive probability is a Monte Carlo estimate (`futility_probability`) whose draws
  are seeded by the calibration, so the futility rule a run applies is the one the threshold
  was calibrated for. The discordance rate's posterior starts from a Beta prior worth
  `PRIOR_TASKS` tasks centred on the baseline condition's disagreement of identical arms; the
  win share's prior is uniform.
- The calibration counts its own simulation error: the threshold is the smallest whose
  simulated false graduation plus two standard errors is at most the target.
- Null worlds are exact for one candidate: whatever the tasks' difficulties, two identical arms
  disagree on a task with the probability the baseline condition measures, and each arm wins a
  disagreement with probability 1/2. So a candidate's path is a sequence of draws with three
  outcomes, and the simulation needs no model of task difficulty.
- Tango's (1998) score bound for paired proportions; Student's t bound on paired log costs.
"""

import bisect
import functools
import itertools
import math
import random
import statistics
from array import array
from collections.abc import Collection, Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Final, Literal, Self, cast

from pydantic import Field, JsonValue, ValidationError, model_validator

from .baseline import CandidateEpisode, ConditionReading, RunShare
from .canonical import canonical_json, sha256_hex
from .domain import Value
from .episodes import GradeReport
from .events import (
    CandidateFrozen,
    CandidateProposed,
    ComparisonArmStopped,
    ComparisonBlockPlayed,
    ComparisonClaimed,
    ComparisonRegistered,
    Envelope,
    EpisodeCompleted,
    EpisodeStarted,
    ExperimentStarted,
    HandOverRecorded,
)
from .factorial import Candidate as FactorialCandidate
from .factorial import Cell, cells, interactions, main_effects, shapley
from .frontier_spec import role_runs
from .gate import t_quantile
from .handover import (
    CurvePoint,
    DepartmentEffect,
    FrontierRecord,
    HandOver,
    RoundRecord,
    hand_over,
)
from .lab_types import LabConfig, SpendTotal
from .model_arms import ResolvedArm

# Moved to `paired_stats` (design note 170) and kept importable from here.
from .paired_stats import Holm as Holm
from .paired_stats import holm as holm
from .paired_stats import mcnemar_exact as mcnemar_exact
from .paired_stats import tango_lower as tango_lower
from .paired_stats import tango_score as tango_score
from .pools import PoolDraw
from .prices import TOKENS_PRICED_AS_HOSTED
from .problems import Problem, Problems
from .simulators import (
    Customers,
    MemberCounts,
    Sensitivity,
    condition_repeat,
    draw_digest,
    draw_members,
    simulator_sensitivity,
)
from .study_types import ArmDecision as StoppedAs
from .study_types import ClaimKind, ComparisonClaim, ComparisonPair
from .utility import ArmOutcome as ArmEstimate
from .utility import ArmUtility, UtilityManifest, pick

ComparisonLayer = Literal["model", "prompt", "harness"]
COMPARISON_LAYERS: tuple[ComparisonLayer, ...] = ("model", "prompt", "harness")
# Design note 145 (B145.1), after the configuration frontier's axis (note 123 §4).
CostAxis = Literal["tokens_priced_as_hosted"]

# --- The spec (B105.1) -----------------------------------------------------------------------


class ComparisonBudget(Value):
    """The run's cap in euros and its parts beside the layers' (note 103): the evaluation of the
    candidates on held-out tasks, and the reserve for infrastructure re-runs."""

    eur: float = Field(gt=0)
    evaluation_eur: float = Field(gt=0)
    reserve_eur: float = Field(ge=0)
    usd_per_eur: float = Field(default=1.10, gt=0)
    rate_date: str | None = None


class ModelLayer(Value):
    """The model layer's optimiser, the frontier (note 106): its roles in order and the batch of
    selection tasks every surviving arm plays."""

    eur: float = Field(gt=0)
    roles: tuple[str, ...] = Field(default=("resolve",), min_length=1)
    batch: int = Field(default=6, ge=1)
    # Design note 123: the options its file's models and reasoning levels resolved to; none
    # (a spec built in code): every option of the profile, as before.
    options: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)


class RoundLayer(Value):
    """A prompt or harness round (note 102): the train minibatch each iteration reflects on and
    the selection tasks it chooses on."""

    eur: float = Field(gt=0)
    minibatch: int = Field(default=2, ge=1)
    validation_limit: int = Field(default=1, ge=1)


class ComparisonLayers(Value):
    """The layers the run optimises, each from the frozen baseline, each with its budget."""

    model: ModelLayer | None = None
    prompt: RoundLayer | None = None
    harness: RoundLayer | None = None

    def chosen(self) -> tuple[ComparisonLayer, ...]:
        return tuple(layer for layer in COMPARISON_LAYERS if getattr(self, layer) is not None)

    @property
    def eur(self) -> float:
        layers = (self.model, self.prompt, self.harness)
        return sum(layer.eur for layer in layers if layer is not None)


class HeldOut(Value):
    """Where the held-out tasks come from (note 104): a pool, or the department's split
    `evaluation`. Never a split an optimiser learns or chooses on."""

    pool: str | None = None
    split: str | None = None

    @model_validator(mode="after")
    def _fresh(self) -> Self:
        if (self.pool is None) == (self.split is None):
            raise ValueError("a held-out source is either a pool or the split 'evaluation'")
        if self.split is not None and self.split != "evaluation":
            raise ValueError(
                f"held-out tasks come from the split 'evaluation' or a pool; {self.split!r} is "
                "a split an optimiser learns or chooses on (design note 104)"
            )
        return self


class ComparisonStatistics(Value):
    """The pre-registered statistical rule (note 105 §2). The family is every layer under Holm,
    unless one primary layer is named."""

    primary: ComparisonLayer | None = None
    alpha: float = Field(default=0.05, gt=0, lt=0.5)
    margin: float = Field(default=0.10, gt=0, lt=1)
    futility: float = Field(default=0.1, ge=0, lt=1)
    block: int = Field(default=10, ge=1)
    cap: int = Field(default=200, ge=1)

    @model_validator(mode="after")
    def _whole_blocks(self) -> Self:
        if self.cap % self.block:
            raise ValueError(
                f"the cap of {self.cap} tasks is not a whole number of blocks of {self.block}"
            )
        return self


class ComparisonSpec(Value):
    """`constitution/experiments/<name>.yaml` with `kind: comparison` (design note 105)."""

    version: Literal[0]
    kind: Literal["comparison"]
    agent: str
    department: str
    # The baseline lineage (note 119); `--plan` pins its current version.
    baseline: str
    held_out: HeldOut
    budget: ComparisonBudget
    layers: ComparisonLayers
    statistics: ComparisonStatistics = ComparisonStatistics()
    # The constitution file holding the threshold calibrated for this design (B105.3):
    # `constitution/<calibration>.yaml`; the standard design's is `comparison`.
    calibration: str = Field(default="comparison", pattern=r"^[a-z0-9][a-z0-9-]*$")
    # Design note 123 (plan decision 27): the profile the file names and its arms resolved by
    # model and reasoning level (`habitat_core.model_arms`); omitted when unset, so a spec
    # built in code keeps its digest.
    profile: str | None = Field(default=None, exclude_if=lambda v: v is None)
    arms: tuple[ResolvedArm, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 122 §2: the customer simulators, the baseline lineage's own; omitted without
    # a pool, so a spec without one keeps its digest.
    customers: Customers = Field(default_factory=Customers, exclude_if=lambda v: not v.pooled)
    # Design note 145 (B145.2): the lab runner model every learner of the run's rounds calls,
    # a name of the profile's `lab_runners` (note 142); none: the profile's own `reflect.*`
    # routes. Omitted when unset, so a recorded spec keeps its digest.
    lab_runner: str | None = Field(default=None, min_length=1, exclude_if=lambda v: v is None)
    # Design note 145 (B145.1): what the budgets are checked and metered in on a profile whose
    # models carry no price: each local model's tokens at its hosted equivalent's price
    # (`prices.yaml`, note 123 §4). A cost axis, never spend. Omitted when unset.
    cost_axis: CostAxis | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 145 (default 6): the seeds the experiment declares, each its own registered
    # run; none declared: any seed, 0 by default, as before. Omitted when empty.
    seeds: tuple[int, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 145 (B145.3): the calibration ladder that chose the profile's agent model
    # (`constitution/experiments/<ladder>.yaml`, `kind: ladder`): the run registers only on
    # the rung its record picks. Omitted when unset.
    ladder: str | None = Field(
        default=None, pattern=r"^[a-z0-9][a-z0-9-]*$", exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def _some_layer(self) -> Self:
        if not self.layers.chosen():
            raise ValueError("a comparison optimises at least one layer")
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("a seed is declared once")
        return self


def _validation_problems(error: ValidationError, file: str, code: str) -> Problems:
    return tuple(
        Problem(
            code=code,
            message=item["msg"],
            file=file,
            path=".".join(str(part) for part in item["loc"]) or None,
        )
        for item in error.errors(include_input=False, include_url=False)
    )


def _spec_problems(spec: ComparisonSpec, file: str) -> Problems:
    found: list[Problem] = []
    budget = spec.budget
    planned = spec.layers.eur + budget.evaluation_eur + budget.reserve_eur
    if planned > budget.eur + 1e-9:
        found.append(
            Problem(
                code="invalid_experiment",
                message=(
                    f"the layers' budgets ({spec.layers.eur:g} euros), the evaluation "
                    f"({budget.evaluation_eur:g}) and the reserve ({budget.reserve_eur:g}) come "
                    f"to {planned:g} euros, above the budget's cap of {budget.eur:g}"
                ),
                file=file,
                path="budget",
            )
        )
    primary = spec.statistics.primary
    if primary is not None and primary not in spec.layers.chosen():
        found.append(
            Problem(
                code="invalid_experiment",
                message=(
                    f"the primary layer {primary!r} is not among the layers the run optimises "
                    f"({', '.join(spec.layers.chosen())})"
                ),
                file=file,
                path="statistics.primary",
            )
        )
    return tuple(found)


def load_comparison_spec(data: object, file: str) -> ComparisonSpec | Problems:
    """The spec, or every problem naming its field (B105.1)."""
    try:
        spec = ComparisonSpec.model_validate(data)
    except ValidationError as error:
        return _validation_problems(error, file, "invalid_experiment")
    return _spec_problems(spec, file) or spec


# --- The spec on its profile (design note 145: B145.1, B145.2) -------------------------------


class RoleCost(Value):
    """A role the run calls on its profile: its model, whether the price table prices it, the
    hosted model its tokens are priced as on the cost axis (none: no hosted equivalent), and
    what serves it: a model (priced, or local), a local agent harness (the lab runner through
    the bridge, note 142: no price per token), or an API called by key (spend, whatever the
    axis)."""

    role: str
    model: str
    priced: bool
    hosted: str | None = None
    kind: Literal["model", "harness", "api"] = "model"


def _named(costs: Iterable[RoleCost]) -> str:
    """Each model once, with the roles that run on it."""
    by_model: dict[str, list[str]] = {}
    for cost in costs:
        by_model.setdefault(cost.model, []).append(cost.role)
    return "; ".join(f"{model} ({', '.join(roles)})" for model, roles in by_model.items())


def profile_problems(
    spec: ComparisonSpec,
    file: str,
    *,
    profile: str,
    lab_runners: Collection[str],
    roles: Sequence[RoleCost],
) -> Problems:
    """What the run's profile refuses (design note 145), each naming its field:
    - a lab runner the profile does not declare, naming those it declares (B145.2);
    - an API lab runner without a price: its calls are spend, so euros need its price (note
      142);
    - roles without a price and no cost axis: the budgets in euros would never bind (B145.1);
    - on the cost axis, a model with neither a price nor a hosted equivalent.
    A local agent harness is none of these: its tokens are counted, never priced."""

    def problem(message: str, path: str) -> Problem:
        return Problem(code="invalid_experiment", message=message, file=file, path=path)

    found: list[Problem] = []
    if spec.lab_runner is not None and spec.lab_runner not in lab_runners:
        declared = ", ".join(sorted(lab_runners)) or "none"
        found.append(
            problem(
                f"the profile {profile!r} declares no lab runner {spec.lab_runner!r} (it "
                f"declares {declared})",
                "lab_runner",
            )
        )
    unpriced = [r for r in roles if not r.priced]
    apis = [r for r in unpriced if r.kind == "api"]
    if apis:
        found.append(
            problem(
                f"the lab runner {spec.lab_runner!r} has no price in prices.yaml for "
                f"{_named(apis)}: its calls are spend, so a budget in euros needs its price "
                "(design note 142)",
                "lab_runner",
            )
        )
    local = [r for r in unpriced if r.kind == "model"]
    if local and spec.cost_axis is None:
        found.append(
            problem(
                f"the profile {profile!r} has no price for {_named(local)}, so the run's "
                f"budgets in euros would never bind: name `cost_axis: {TOKENS_PRICED_AS_HOSTED}` "
                "to check and meter them in hosted-equivalent euros (design note 145, B145.1)",
                "cost_axis",
            )
        )
    bare = [r for r in local if r.hosted is None]
    if bare and spec.cost_axis is not None:
        found.append(
            problem(
                f"the cost axis {spec.cost_axis} needs a hosted equivalent for {_named(bare)}: "
                "prices.yaml names none under `hosted_equivalents` (design note 123 §4)",
                "cost_axis",
            )
        )
    return tuple(found)


def cost_axis_lines(
    spec: ComparisonSpec, *, profile: str, roles: Sequence[RoleCost]
) -> tuple[str, ...]:
    """What the plan says, in words, of how the run's budgets are metered (B145.1): nothing on
    a priced profile without the axis; on the axis, each local model's hosted equivalent, that
    the euros are a cost axis and nothing is paid, and how a harness lab runner counts."""
    if spec.cost_axis is None:
        return ()
    equivalents = dict.fromkeys(
        f"{r.model} as {r.hosted}" for r in roles if not r.priced and r.hosted is not None
    )
    lines = [
        f"Cost axis: {spec.cost_axis} (design note 145, B145.1). "
        + (
            f"The `{profile}` profile's models carry no price, so every budget below is checked "
            "and metered in hosted-equivalent euros: each model's tokens at its hosted "
            f"equivalent's price in prices.yaml ({', '.join(equivalents)}). The euros are a "
            "cost axis, not spend: nothing is paid for these tokens."
            if equivalents
            else f"Every model of the `{profile}` profile carries its own price, so the axis "
            "changes nothing."
        )
    ]
    harnesses = dict.fromkeys(r.model for r in roles if r.kind == "harness")
    if harnesses and spec.lab_runner is not None:
        lines.append(
            f"Lab runner {spec.lab_runner} ({', '.join(harnesses)}): a local agent harness "
            "without a price per token. Its calls are counted in tokens and reported, never "
            "charged to a layer's euros; a round's allowance of episodes bounds how often it is "
            "called."
        )
    return tuple(lines)


# --- The calibration (B105.3) ----------------------------------------------------------------

CALIBRATION_TARGET = 0.025
FUTILITY_SAMPLES = 200
SIMULATION_METHOD = "design note 105, v1"


class Calibrated(Value):
    """A threshold calibrated in simulation (note 105 §4), with the design it holds for and the
    simulation that produced it: false graduation per candidate in null worlds at most `target`."""

    version: Literal[0] = 0
    block: int = Field(ge=1)
    cap: int = Field(ge=1)
    futility: float = Field(ge=0, lt=1)
    candidates: int = Field(ge=1)
    # The disagreement of identical arms the null worlds and the futility prior assume.
    discordance: float = Field(gt=0, lt=1)
    threshold: float = Field(gt=0.5, lt=1)
    target: float = Field(default=CALIBRATION_TARGET, gt=0, lt=1)
    null_worlds: int = Field(ge=1)
    # Seeds the null worlds and the futility estimate's draws, which a run reuses.
    seed: int
    # Monte Carlo draws of each futility estimate; the run uses the same number.
    samples: int = Field(default=FUTILITY_SAMPLES, ge=1)
    # Per candidate, in the calibration's own worlds, with its standard error.
    false_graduation: float = Field(ge=0, le=1)
    error: float = Field(ge=0)
    method: str = SIMULATION_METHOD


class Calibration(Calibrated):
    """`constitution/comparison.yaml`: human-owned; a person reviews and commits it."""

    digest: str


def calibration_digest(calibrated: Calibrated) -> str:
    """The digest of everything a calibration says but its digest."""
    return sha256_hex(canonical_json(calibrated.model_dump(mode="json", exclude={"digest"})))


def seal(calibrated: Calibrated) -> Calibration:
    """The calibration with its digest, as `comparison.yaml` records it."""
    fields = calibrated.model_dump(exclude={"digest"})
    return Calibration(**fields, digest=calibration_digest(calibrated))


def load_calibration(data: object, file: str) -> Calibration | Problems:
    """The calibration, or its problems; a file whose content no longer matches its digest (a
    threshold edited by hand, for example) is refused naming the digest."""
    try:
        calibration = Calibration.model_validate(data)
    except ValidationError as error:
        return _validation_problems(error, file, "invalid_calibration")
    if calibration.digest != calibration_digest(calibration):
        return (
            Problem(
                code="invalid_calibration",
                message=(
                    "the digest does not match the calibration's settings and threshold; run "
                    "scripts/calibrate_comparison.py again instead of editing them"
                ),
                file=file,
                path="digest",
            ),
        )
    return calibration


def check_calibration(
    calibration: Calibrated, *, block: int, cap: int, futility: float, candidates: int
) -> Problems:
    """Refuses a threshold calibrated for another design, naming each field that differs."""
    run = {"block": block, "cap": cap, "futility": futility, "candidates": candidates}
    return tuple(
        Problem(
            code="calibration_mismatch",
            message=(
                f"the threshold was calibrated for {field} {getattr(calibration, field)!r} and "
                f"the run has {field} {value!r}; calibrate this design with "
                "scripts/calibrate_comparison.py"
            ),
            path=field,
        )
        for field, value in run.items()
        if getattr(calibration, field) != value
    )


class Rule(Value):
    """The block's rule (note 105 §4): graduation at the threshold, futility below the bound,
    a look every block, the cap. The futility estimate's draws are seeded by the calibration's
    seed, so a run applies exactly the rule the threshold was calibrated for, and no one can
    draw again for a kinder answer."""

    threshold: float = Field(gt=0.5, lt=1)
    block: int = Field(ge=1)
    cap: int = Field(ge=1)
    futility: float = Field(ge=0, lt=1)
    seed: int
    samples: int = Field(default=FUTILITY_SAMPLES, ge=1)


def calibrated_rule(calibration: Calibrated) -> Rule:
    """The rule a calibration holds for: its design, threshold and futility draws."""
    return Rule(
        threshold=calibration.threshold,
        block=calibration.block,
        cap=calibration.cap,
        futility=calibration.futility,
        seed=calibration.seed,
        samples=calibration.samples,
    )


def rule_for(spec: ComparisonSpec, calibration: Calibration) -> Rule | Problems:
    """The run's rule: the calibration's, when it was calibrated for the spec's design with one
    candidate per layer (B105.3)."""
    stats = spec.statistics
    found = check_calibration(
        calibration,
        block=stats.block,
        cap=stats.cap,
        futility=stats.futility,
        candidates=len(spec.layers.chosen()),
    )
    return found or calibrated_rule(calibration)


# --- The draw's order (B105.6) ---------------------------------------------------------------


def next_block(order: Sequence[str], played: Sequence[str]) -> str | None:
    """The next block in the recorded order, none when the draw is used up. Blocks played out
    of that order are an error: no one picks tasks after seeing results."""
    if tuple(played) != tuple(order[: len(played)]):
        raise ValueError("blocks were played out of the recorded order")
    return order[len(played)] if len(played) < len(order) else None


# --- The block's rule (B105.7) ---------------------------------------------------------------


class Discordant(Value):
    """A candidate's pairs with the baseline condition's first episode of each task."""

    wins: int = Field(ge=0)
    losses: int = Field(ge=0)
    tasks: int = Field(ge=0)


def discordant(pairs: Iterable[tuple[bool, bool]]) -> Discordant:
    """Counts (candidate passed, baseline passed) pairs: wins, losses and tasks."""
    found = tuple(pairs)
    return Discordant(
        wins=sum(c and not b for c, b in found),
        losses=sum(b and not c for c, b in found),
        tasks=len(found),
    )


@functools.cache
def _p_better_row(discordant_pairs: int) -> tuple[float, ...]:
    """P(better) for every number of wins out of `discordant_pairs`, as exact binomial sums."""
    n = discordant_pairs + 1
    sums = itertools.accumulate(math.comb(n, k) for k in range(discordant_pairs + 1))
    return tuple(s / 2**n for s in sums)


def p_better(wins: int, losses: int) -> float:
    """P(p > 1/2) for p ~ Beta(1 + wins, 1 + losses), the share of discordant pairs the
    candidate wins under a uniform prior. For whole a, b, P(Beta(a, b) <= x) is
    P(Binomial(a + b - 1, x) >= a), so this is P(Binomial(wins + losses + 1, 1/2) <= wins),
    summed exactly (6 wins and none lost give 1 - 1/128)."""
    if wins < 0 or losses < 0:
        raise ValueError("wins and losses are counts")
    return _p_better_row(wins + losses)[wins]


def _looks(tasks_played: int, block: int, cap: int) -> tuple[int, ...]:
    """The sizes of the blocks still to play, the last one ending at the cap."""
    return tuple(min(block, cap - n) for n in range(tasks_played, cap, block))


def _derived(seed: int, *coordinates: object) -> int:
    """A seed for one stream of draws, fixed by the seed and what the stream is for."""
    return int(sha256_hex(canonical_json([seed, *(str(c) for c in coordinates)]))[:16], 16)


# The futility estimate's prior on the discordance rate is worth this many tasks, centred on
# the baseline condition's disagreement of identical arms: the weight of research 03's
# Dirichlet(1, 1, 1, 1) prior on the four cells of a pair.
PRIOR_TASKS = 4.0


@functools.lru_cache(maxsize=2**15)
def _predictive_maxima(
    wins: int,
    losses: int,
    tasks_played: int,
    discordance: float,
    cap: int,
    block: int,
    seed: int,
    samples: int,
) -> Sequence[float]:
    """For each of `samples` paths drawn from the posterior predictive, the highest P(better)
    it reaches at a later look by the cap, sorted. A path draws a discordance rate and a win
    share from their posteriors, then each remaining block's discordant pairs and wins. A path
    graduates under a threshold exactly when its highest P(better) reaches it, so one set of
    draws serves every threshold. The draws are seeded by the seed and the state."""
    if not 0 < discordance < 1:
        raise ValueError("the discordance estimate is a rate strictly between 0 and 1")
    if wins + losses > tasks_played:
        raise ValueError("a candidate has at most one discordant pair per task")
    rng = random.Random(_derived(seed, "futility", tasks_played, wins, losses))
    looks = _looks(tasks_played, block, cap)
    pairs = wins + losses
    a = PRIOR_TASKS * discordance + pairs
    b = PRIOR_TASKS * (1 - discordance) + tasks_played - pairs
    maxima: list[float] = []
    for _ in range(samples):
        rate, share = rng.betavariate(a, b), rng.betavariate(1 + wins, 1 + losses)
        won, seen, best = wins, pairs, 0.0
        for size in looks:
            new = rng.binomialvariate(size, rate)
            if new:
                won += rng.binomialvariate(new, share)
                seen += new
            best = max(best, _p_better_row(seen)[won])
        maxima.append(best)
    return array("d", sorted(maxima))  # read only: the cache shares it


def futility_probability(
    wins: int,
    losses: int,
    tasks_played: int,
    discordance: float,
    cap: int,
    threshold: float,
    *,
    block: int,
    seed: int,
    samples: int = FUTILITY_SAMPLES,
) -> float:
    """The predictive probability of graduating at any later look by the cap (looks every
    block): the share of `samples` paths from the posterior predictive that reach the
    threshold. Deterministic for a seed; with 200 draws its Monte Carlo error is at most 0.021
    near a bound of 0.1. The discordance rate's posterior is Beta(PRIOR_TASKS * d + pairs,
    PRIOR_TASKS * (1 - d) + concordant tasks) for the baseline condition's estimate d; the win
    share's is Beta(1 + wins, 1 + losses). With the same seed the draws do not depend on the
    threshold, so the estimate can only fall as the threshold rises."""
    maxima = _predictive_maxima(wins, losses, tasks_played, discordance, cap, block, seed, samples)
    return (samples - bisect.bisect_left(maxima, threshold)) / samples


ArmOutcome = Literal["graduate", "futile", "inconclusive", "continue"]


class ArmDecision(Value):
    """What the block's rule decided for a candidate and the numbers it rests on (B105.7): the
    predictive probability is none when the rule did not need it."""

    outcome: ArmOutcome
    tasks: int
    wins: int
    losses: int
    p_better: float
    predictive: float | None = None


def _decide(
    rule: Rule, wins: int, losses: int, tasks: int, discordance: float
) -> tuple[ArmOutcome, float, float | None]:
    """The block's rule: the outcome, P(better), and the predictive probability when needed.
    Runs, the simulation and the exact computation all decide with it."""
    posterior = p_better(wins, losses)
    if posterior >= rule.threshold:
        return "graduate", posterior, None
    if tasks >= rule.cap:
        return "inconclusive", posterior, None
    predictive = futility_probability(
        wins,
        losses,
        tasks,
        discordance,
        rule.cap,
        rule.threshold,
        block=rule.block,
        seed=rule.seed,
        samples=rule.samples,
    )
    return ("futile" if predictive < rule.futility else "continue"), posterior, predictive


def decide_arm(
    rule: Rule, wins: int, losses: int, tasks: int, *, discordance: float
) -> ArmDecision:
    """After a block: graduate when P(better) reaches the threshold; otherwise inconclusive at
    the cap; otherwise futile when the predictive probability of graduating by the cap, drawn
    with the rule's seed, is below the bound; otherwise continue."""
    if wins + losses > tasks:
        raise ValueError("a candidate has at most one discordant pair per task")
    outcome, posterior, predictive = _decide(rule, wins, losses, tasks, discordance)
    return ArmDecision(
        outcome=outcome,
        tasks=tasks,
        wins=wins,
        losses=losses,
        p_better=posterior,
        predictive=predictive,
    )


# --- Simulation and calibration (B105.8) -----------------------------------------------------

Path = tuple[tuple[int, int], ...]

# The simulation error a calibration and its check allow: two standard errors of a rate.
ERRORS_ALLOWED = 2.0


class Simulated(Value):
    """A design's operating characteristics in simulated worlds, per candidate: the share of
    candidate paths that graduated (false graduation when the effect is zero), stopped for
    futility or ended at the cap, the mean tasks a candidate played, and the standard error of
    the graduation rate."""

    rule: Rule
    discordance: float
    effect: float
    candidates: int
    worlds: int
    seed: int
    paths: int
    graduated: float
    futile: float
    inconclusive: float
    mean_tasks: float
    error: float


def _win_share(discordance: float, effect: float) -> float:
    """The probability that a candidate wins a discordant pair when it gains `effect` in success
    over a baseline it disagrees with on a share `discordance` of tasks: (d + effect) / 2d."""
    if not 0 < discordance < 1 or abs(effect) > discordance:
        raise ValueError("a world needs 0 < discordance < 1 and |effect| <= discordance")
    return (discordance + effect) / (2 * discordance)


def _paths(
    block: int, cap: int, discordance: float, effect: float, count: int, seed: int
) -> tuple[Path, ...]:
    """Candidate paths: the wins and losses after every look. A task is discordant with the
    disagreement of identical arms; the candidate wins a discordant pair with probability
    (d + effect) / 2d, so `effect` is its gain in success over the baseline."""
    rng = random.Random(_derived(seed, "worlds"))
    share = _win_share(discordance, effect)
    looks = _looks(0, block, cap)

    def path() -> Path:
        won = lost = 0
        found: list[tuple[int, int]] = []
        for size in looks:
            new = rng.binomialvariate(size, discordance)
            wins = rng.binomialvariate(new, share) if new else 0
            won, lost = won + wins, lost + new - wins
            found.append((won, lost))
        return tuple(found)

    return tuple(path() for _ in range(count))


class _Tally(Value):
    graduated: int
    futile: int
    inconclusive: int
    tasks: int


def _play(paths: Sequence[Path], rule: Rule, discordance: float) -> _Tally:
    """Every path under the block's rule, decided as a run decides."""
    ends = tuple(itertools.accumulate(_looks(0, rule.block, rule.cap)))
    found = {"graduate": 0, "futile": 0, "inconclusive": 0}
    tasks_played = 0
    for path in paths:
        for tasks, (wins, losses) in zip(ends, path, strict=True):
            outcome, _, _ = _decide(rule, wins, losses, tasks, discordance)
            if outcome != "continue":
                found[outcome] += 1
                tasks_played += tasks
                break
    return _Tally(
        graduated=found["graduate"],
        futile=found["futile"],
        inconclusive=found["inconclusive"],
        tasks=tasks_played,
    )


def _standard_error(rate: float, count: int) -> float:
    return math.sqrt(rate * (1 - rate) / count)


def simulate_design(
    threshold: float,
    *,
    block: int,
    cap: int,
    futility: float,
    discordance: float,
    worlds: int,
    seed: int,
    futility_seed: int | None = None,
    effect: float = 0.0,
    candidates: int = 1,
    samples: int = FUTILITY_SAMPLES,
) -> Simulated:
    """The design's operating characteristics over `worlds` worlds of `candidates` candidates
    each, every candidate with the same `effect` (0: null worlds, where any graduation is
    false). The worlds are drawn with `seed`, the futility draws with `futility_seed` (by
    default the same), so a calibration's rule can be checked on fresh worlds. Candidates are
    simulated apart: each one's decisions rest on its own pairs only, so the rate per candidate
    does not depend on how candidates sharing a baseline correlate."""
    rule = Rule(
        threshold=threshold,
        block=block,
        cap=cap,
        futility=futility,
        seed=seed if futility_seed is None else futility_seed,
        samples=samples,
    )
    paths = _paths(block, cap, discordance, effect, worlds * candidates, seed)
    tally = _play(paths, rule, discordance)
    count = len(paths)
    rate = tally.graduated / count
    return Simulated(
        rule=rule,
        discordance=discordance,
        effect=effect,
        candidates=candidates,
        worlds=worlds,
        seed=seed,
        paths=count,
        graduated=rate,
        futile=tally.futile / count,
        inconclusive=tally.inconclusive / count,
        mean_tasks=tally.tasks / count,
        error=_standard_error(rate, count),
    )


class Exact(Value):
    """A design's operating characteristics for one candidate, computed over the states a
    candidate can reach rather than sampled: exact for the rule, whose futility draws the seed
    fixes, except for the probability of states below a floor (`pruned`)."""

    rule: Rule
    discordance: float
    effect: float
    graduated: float
    futile: float
    inconclusive: float
    mean_tasks: float
    pruned: float


def _binomial(n: int, k: int, p: float) -> float:
    return math.comb(n, k) * p**k * (1 - p) ** (n - k)


@functools.cache
def _block_outcomes(
    size: int, discordance: float, share: float
) -> tuple[tuple[int, int, float], ...]:
    """Every (wins, losses) a block of `size` tasks can add, with its probability."""
    return tuple(
        (wins, new - wins, _binomial(size, new, discordance) * _binomial(new, wins, share))
        for new in range(size + 1)
        for wins in range(new + 1)
    )


def exact_design(
    rule: Rule, *, discordance: float, effect: float = 0.0, floor: float = 1e-12
) -> Exact:
    """The probability of each end for one candidate in the worlds `simulate_design` samples,
    carried forward look by look over (wins, losses) and decided as a run decides: a check on
    a calibration with no simulation error of its own."""
    share = _win_share(discordance, effect)
    looks = _looks(0, rule.block, rule.cap)
    alive: dict[tuple[int, int], float] = {(0, 0): 1.0}
    ends = {"graduate": 0.0, "futile": 0.0, "inconclusive": 0.0}
    pruned = tasks_played = 0.0
    for size, tasks in zip(looks, itertools.accumulate(looks), strict=True):
        reached: dict[tuple[int, int], float] = {}
        for (won, lost), mass in alive.items():
            for wins, losses, chance in _block_outcomes(size, discordance, share):
                key = (won + wins, lost + losses)
                reached[key] = reached.get(key, 0.0) + mass * chance
        alive = {}
        for (won, lost), mass in reached.items():
            if mass < floor:
                pruned += mass
                continue
            outcome, _, _ = _decide(rule, won, lost, tasks, discordance)
            if outcome == "continue":
                alive[(won, lost)] = mass
            else:
                ends[outcome] += mass
                tasks_played += mass * tasks
    return Exact(
        rule=rule,
        discordance=discordance,
        effect=effect,
        graduated=ends["graduate"],
        futile=ends["futile"],
        inconclusive=ends["inconclusive"],
        mean_tasks=tasks_played,
        pruned=pruned,
    )


def thresholds(cap: int, low: float, high: float) -> tuple[float, ...]:
    """Every threshold in [low, high] at which the rule changes: the distinct values P(better)
    takes on up to `cap` discordant pairs. Between two of them every threshold decides alike."""
    found = {p for d in range(cap + 1) for p in _p_better_row(d) if low <= p <= high}
    return tuple(sorted(found))


def calibrate(
    *,
    block: int,
    cap: int,
    futility: float,
    candidates: int,
    discordance: float,
    worlds: int,
    seed: int,
    target: float = CALIBRATION_TARGET,
    samples: int = FUTILITY_SAMPLES,
    low: float = 0.95,
    high: float = 0.9999,
) -> Calibration:
    """The smallest threshold in [low, high] whose false graduation per candidate in null worlds
    is at most `target`, its simulation error included: the simulated rate plus ERRORS_ALLOWED
    standard errors (B105.8). Without the error the threshold fits the worlds' luck: 2000
    worlds can read two standard errors low, and the threshold that holds 2.5% on them gives
    3.3% on fresh ones. The worlds and the futility draws are seeded by `seed`; a run applies
    the same futility draws (`Rule.seed`). On one set of worlds false graduation can only fall
    as the threshold rises (a higher threshold graduates less at every look, and with the same
    draws stops for futility at least as early), so a bisection over `thresholds` finds it."""
    paths = _paths(block, cap, discordance, 0.0, worlds * candidates, seed)
    grid = thresholds(cap, low, high)

    @functools.cache
    def rate(index: int) -> float:
        rule = Rule(
            threshold=grid[index],
            block=block,
            cap=cap,
            futility=futility,
            seed=seed,
            samples=samples,
        )
        return _play(paths, rule, discordance).graduated / len(paths)

    def holds(index: int) -> bool:
        found = rate(index)
        return found + ERRORS_ALLOWED * _standard_error(found, len(paths)) <= target

    if not grid or not holds(len(grid) - 1):
        raise ValueError(f"no threshold up to {high} holds false graduation at {target}")
    first, last = 0, len(grid) - 1
    while first < last:
        middle = (first + last) // 2
        first, last = (first, middle) if holds(middle) else (middle + 1, last)
    return seal(
        Calibrated(
            block=block,
            cap=cap,
            futility=futility,
            candidates=candidates,
            discordance=discordance,
            threshold=grid[first],
            target=target,
            null_worlds=worlds,
            seed=seed,
            samples=samples,
            false_graduation=rate(first),
            error=_standard_error(rate(first), len(paths)),
        )
    )


# --- Claims (B105.9 to B105.11) --------------------------------------------------------------


class FinalArm(Value):
    """A candidate's final discordant pairs, and whether it graduated."""

    graduated: bool
    wins: int = Field(ge=0)
    losses: int = Field(ge=0)


class GainClaim(Value):
    """'The layer's candidate resolves more cases': graduation, and the exact McNemar test at
    alpha after Holm over the family. Layers outside the family claim nothing."""

    layer: str
    graduated: bool
    p_value: float
    adjusted: float | None
    claimed: bool


def gain_claims(
    arms: Mapping[str, FinalArm], *, alpha: float, primary: str | None = None
) -> tuple[GainClaim, ...]:
    """B105.9: the family is every layer, or the primary layer alone."""
    family = [name for name in arms if primary is None or name == primary]
    raw = {name: mcnemar_exact(arm.wins, arm.losses) for name, arm in arms.items()}
    adjusted = holm({name: raw[name] for name in family}, alpha).adjusted
    return tuple(
        GainClaim(
            layer=name,
            graduated=arm.graduated,
            p_value=raw[name],
            adjusted=adjusted.get(name),
            claimed=arm.graduated and name in adjusted and adjusted[name] <= alpha,
        )
        for name, arm in arms.items()
    )


def cost_upper(log_cost_diffs: Sequence[float], alpha: float) -> float:
    """The one-sided (1 - alpha) upper bound on the mean paired log-cost difference, candidate
    minus baseline: mean + t(1 - alpha, n - 1) * sd / sqrt(n), with the gate's Student t
    quantile (bisection on the regularised incomplete beta, accurate to 1e-9). Infinite with
    fewer than two tasks."""
    if len(log_cost_diffs) < 2:
        return math.inf
    n = len(log_cost_diffs)
    spread = statistics.stdev(log_cost_diffs) / math.sqrt(n)
    return statistics.fmean(log_cost_diffs) + t_quantile(1 - alpha, n - 1) * spread


CheaperPart = Literal["success", "cost"]


class CheaperClaim(Value):
    """'As good, and cheaper' (B105.10) for a candidate that did not graduate: an
    intersection-union test, both parts at alpha; `failing` names the parts that do not hold."""

    claimed: bool
    success_lower: float
    cost_upper: float
    margin: float
    alpha: float
    failing: tuple[CheaperPart, ...]


def as_good_cheaper(
    wins: int,
    losses: int,
    tasks: int,
    log_cost_diffs: Sequence[float],
    *,
    margin: float,
    alpha: float,
) -> CheaperClaim:
    """Success non-inferior by `margin` (Tango's lower bound above -margin) and cost per case
    lower (the t bound on paired log-cost differences below 0)."""
    lower = tango_lower(wins, losses, tasks, alpha)
    upper = cost_upper(log_cost_diffs, alpha)
    holds: tuple[tuple[CheaperPart, bool], ...] = (
        ("success", lower > -margin),
        ("cost", upper < 0),
    )
    failing: tuple[CheaperPart, ...] = tuple(part for part, held in holds if not held)
    return CheaperClaim(
        claimed=not failing,
        success_lower=lower,
        cost_upper=upper,
        margin=margin,
        alpha=alpha,
        failing=failing,
    )


# Note 119: a claim that does not survive a drift of 3 points is confirmed concurrently.
DRIFT_REQUIRED = 0.03
CONFIRM_CONCURRENTLY = "confirm concurrently"


class Drift(Value):
    """A claim's drift tolerance (B105.11): the largest shift of the baseline's success, either
    way, under which the gain's one-sided lower bound stays above zero."""

    tolerance: float
    mark: Literal["confirm concurrently"] | None


def drift_tolerance(lower_bound: float, required: float = DRIFT_REQUIRED) -> Drift:
    """An upward drift of the baseline inflates every gain by the drift, so the bound survives
    any drift below itself; a downward drift only deflates gains. A claim that does not survive
    `required` is marked "confirm concurrently" and is not quoted until the factorial
    confirms it."""
    tolerance = max(0.0, lower_bound)
    return Drift(tolerance=tolerance, mark=CONFIRM_CONCURRENTLY if tolerance <= required else None)


# --- The run: its name, the model layer's candidate, its registration (B105.2) ---------------

# The experiment's arm in the run's name: `exp-<name>-comparison-s<seed>` (note 025).
COMPARISON_ARM: Final = "comparison"
# The meter's work units of phase 3's held-out blocks and of the sentinel's replays: both are
# evaluation (note 103 §3, `meter.EVALUATION_WORK`).
HELD_OUT_WORK: Final = "held-out"
SENTINEL_WORK: Final = "sentinel"
# A factorial cell's label on its pairs (note 105 §6): `cell:baseline`, `cell:model+prompt`.
CELL_PREFIX: Final = "cell:"
BASELINE_CELL: Final = "baseline"
# A model choice in `LabConfig.option` and a factorial candidate's field per module.
MODEL_FIELD: Final = "model_options."
# The points U is read at (note 106): the registered values, then each sensitivity value with
# the other weight at its registered value.
UTILITY_POINTS: Final = ("registered", "h_low", "h_high", "w_low", "w_high")
STOPPED_AS: Final[Mapping[ArmOutcome, StoppedAs | None]] = {
    "graduate": "graduated",
    "futile": "futile",
    "inconclusive": "inconclusive",
    "continue": None,
}


def comparison_run_name(name: str, seed: int, *, simulated: bool = False) -> str:
    """The quarantined run of one seed, named as an experiment's arm; a synthetic world's run
    is named apart, as note 098's are."""
    return f"{'sim' if simulated else 'exp'}-{name}-{COMPARISON_ARM}-s{seed}"


class PinnedBaseline(Value):
    """The baseline version a run is pinned to, and the condition it reads (note 119)."""

    name: str
    version: int = Field(ge=1)
    content_id: str
    behaviour_id: str
    condition: str
    profile: str


class RegisteredDraw(Value):
    """The held-out draw (note 104 §4): its digest, where it is drawn from, and its blocks in
    the order they are consumed."""

    digest: str
    pool: str
    blocks: tuple[tuple[str, ...], ...] = Field(min_length=1)

    @property
    def order(self) -> tuple[int, ...]:
        return tuple(range(len(self.blocks)))


class RegisteredLayer(Value):
    """A layer the run optimises from the frozen baseline: its budget and its optimiser."""

    layer: ComparisonLayer
    eur: float
    optimiser: dict[str, JsonValue]


class RegisteredRule(Value):
    """The statistical rule (note 105 §2): the family, alpha, the margin, the block's rule
    with the calibrated threshold and its calibration, and the disagreement of identical arms
    the futility estimate is centred on (the calibration's, so the run applies exactly the
    rule the threshold was calibrated for)."""

    family: tuple[ComparisonLayer, ...]
    primary: ComparisonLayer | None = None
    alpha: float
    margin: float
    futility: float
    block: int
    cap: int
    threshold: float
    seed: int
    samples: int
    discordance: float
    calibration: str
    calibration_digest: str

    def rule(self) -> Rule:
        return Rule(
            threshold=self.threshold,
            block=self.block,
            cap=self.cap,
            futility=self.futility,
            seed=self.seed,
            samples=self.samples,
        )


class Registration(Value):
    """Everything a claim depends on, recorded before any episode (B105.2). A run never
    changes any of it: a resumed run whose registration differs is refused."""

    experiment: str
    seed: int
    spec_digest: str
    spec: dict[str, JsonValue]
    baseline: PinnedBaseline
    # The frozen baseline's configuration every layer starts from (B105.4): the version's
    # context and harness profile on the profile's own routes.
    start: LabConfig
    split_lock: str
    draw: RegisteredDraw
    layers: tuple[RegisteredLayer, ...]
    rule: RegisteredRule
    utility: dict[str, JsonValue]
    condition: dict[str, JsonValue]
    # Design note 122 §2: the pool, each held-out task's drawn member and the draw's digest;
    # omitted without a pool.
    customers: Customers = Field(default_factory=Customers, exclude_if=lambda v: not v.pooled)
    members: dict[str, str] = Field(default_factory=dict[str, str], exclude_if=lambda v: not v)
    customer_draw: str | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def usd_per_eur(self) -> float:
        return ComparisonSpec.model_validate(self.spec).budget.usd_per_eur


def _optimiser(
    layer: ComparisonLayer, spec: ComparisonLayers, options: Mapping[str, tuple[str, ...]]
) -> dict[str, JsonValue]:
    match layer:
        case "model":
            assert spec.model is not None
            return {
                "optimiser": "frontier",
                "roles": list(spec.model.roles),
                "batch": spec.model.batch,
                "options": {role: list(options.get(role, ())) for role in spec.model.roles},
            }
        case "prompt" | "harness":
            found = spec.prompt if layer == "prompt" else spec.harness
            assert found is not None
            return {
                "optimiser": "gepa" if layer == "prompt" else "optimize_anything",
                "minibatch": found.minibatch,
                "validation_limit": found.validation_limit,
            }


def _registration_problems(
    spec: ComparisonSpec, draw: PoolDraw, department: str, lineage_customers: Customers
) -> Problems:
    source = spec.held_out.pool or f"{spec.department}:evaluation"
    tasks = sum(len(block) for block in draw.blocks)
    found: list[tuple[str, str]] = []
    if spec.customers != lineage_customers:
        found.append(
            (
                "customers",
                f"the baseline's condition is measured on {_pool_text(lineage_customers)}, the "
                f"spec names {_pool_text(spec.customers)}: a pair exists only in that condition "
                "(note 122 §2)",
            )
        )
    if department != spec.department:
        found.append(
            ("department", f"the baseline measures {department}, the spec {spec.department}")
        )
    if draw.pool != source:
        found.append(
            (
                "held_out",
                f"the baseline's held-out draw is from {draw.pool!r}, the spec's from {source!r}",
            )
        )
    if draw.spec.block != spec.statistics.block:
        found.append(
            (
                "statistics.block",
                f"the baseline's draw is cut into blocks of {draw.spec.block}, the rule's "
                f"blocks are of {spec.statistics.block}",
            )
        )
    if tasks < spec.statistics.cap:
        found.append(
            (
                "statistics.cap",
                f"the baseline's draw holds {tasks} tasks, fewer than the cap of "
                f"{spec.statistics.cap}",
            )
        )
    return tuple(Problem(code="invalid_experiment", message=m, path=p) for p, m in found)


def _pool_text(customers: Customers) -> str:
    if not customers.pooled:
        return "the profile's own customer route"
    return f"the {customers.mode} pool {', '.join(customers.pool)}"


def register(
    spec: ComparisonSpec,
    *,
    experiment: str,
    seed: int,
    spec_digest: str,
    baseline: PinnedBaseline,
    start: LabConfig,
    lock: str,
    draw: PoolDraw,
    department: str,
    calibration: Calibration,
    utility: UtilityManifest,
    condition: Mapping[str, JsonValue],
    options: Mapping[str, tuple[str, ...]],
    lineage_customers: Customers | None = None,
) -> Registration | Problems:
    """The registration (note 105 §2), or what refuses it: a threshold calibrated for another
    design (B105.3), a baseline that measures another department or draws its held-out tasks
    elsewhere, a draw cut into other blocks or holding fewer tasks than the cap, a pool other
    than the baseline lineage's (note 122 §2). Under a pool each held-out task's member is a
    rotation of the pool along the draw's blocks, so every block is balanced."""
    rule = rule_for(spec, calibration)
    pool = lineage_customers if lineage_customers is not None else Customers()
    found = (
        *(rule if isinstance(rule, tuple) else ()),
        *_registration_problems(spec, draw, department, pool),
    )
    if found or isinstance(rule, tuple):
        return found
    stats = spec.statistics
    chosen = spec.layers.chosen()
    order = tuple(t for block in draw.blocks for t in block)
    return Registration(
        experiment=experiment,
        seed=seed,
        spec_digest=spec_digest,
        spec=spec.model_dump(mode="json"),
        baseline=baseline,
        start=start,
        split_lock=lock,
        draw=RegisteredDraw(digest=draw.digest, pool=draw.pool, blocks=draw.blocks),
        layers=tuple(
            RegisteredLayer(
                layer=layer,
                eur=getattr(spec.layers, layer).eur,
                optimiser=_optimiser(layer, spec.layers, options),
            )
            for layer in chosen
        ),
        rule=RegisteredRule(
            family=(stats.primary,) if stats.primary is not None else chosen,
            primary=stats.primary,
            alpha=stats.alpha,
            margin=stats.margin,
            futility=rule.futility,
            block=rule.block,
            cap=rule.cap,
            threshold=rule.threshold,
            seed=rule.seed,
            samples=rule.samples,
            discordance=calibration.discordance,
            calibration=spec.calibration,
            calibration_digest=calibration.digest,
        ),
        utility=utility.model_dump(mode="json"),
        condition=dict(condition),
        customers=spec.customers,
        members=dict(
            zip(
                order,
                draw_members(spec.customers, seed, order, department=department),
                strict=False,
            )
        ),
        customer_draw=(
            draw_digest(spec.customers, seed, {department: order})
            if spec.customers.pooled
            else None
        ),
    )


class Pairing(Value):
    """How a candidate plays a held-out task and which condition episode it is paired with:
    its drawn member (none without a pool), the seed it plays with and the condition's repeat,
    the one played on that member (note 122 §2)."""

    member: str | None
    repeat: int
    seed: int


def pairing(registration: Registration, task: str) -> Pairing:
    """B122.15: the condition's repeat on the task's member, r with member r mod k; repeat 0
    without a pool, as before."""
    member = registration.members.get(task)
    repeat = condition_repeat(registration.customers, member)
    return Pairing(member=member, repeat=repeat, seed=repeat)


def changed_registration_text(run: str, digest: str, paths: Sequence[str]) -> str:
    """Why a resumed run is refused: its registration changed in `paths` (B105.2)."""
    shown = ", ".join(paths[:12]) + (f" and {len(paths) - 12} more" if len(paths) > 12 else "")
    return (
        f"run {run} was registered as {digest}, and its registration has changed since in "
        f"{shown}. A run never changes its registration: start a new run (another seed with "
        "--seed, or the spec under a new name) (design note 105, B105.2). Nothing was played."
    )


def registration_digest(registration: Registration) -> str:
    return "sha256:" + sha256_hex(canonical_json(registration.model_dump(mode="json")))


def _leaves(value: object, path: str = "") -> dict[str, object]:
    if not isinstance(value, dict) or not value:
        return {path: value}
    children = cast("dict[str, object]", value)
    found: dict[str, object] = {}
    for key, child in children.items():
        found |= _leaves(child, f"{path}.{key}" if path else key)
    return found


def registration_changes(
    recorded: Mapping[str, object], current: Mapping[str, object]
) -> tuple[str, ...]:
    """The paths at which two registrations differ, such as `spec.budget.evaluation_eur` or
    `rule.threshold`, so a refusal names what changed (B105.2)."""
    before, after = _leaves(dict(recorded)), _leaves(dict(current))
    missing = object()
    return tuple(
        sorted(
            path
            for path in before.keys() | after.keys()
            if before.get(path, missing) != after.get(path, missing)
        )
    )


# --- The run's log --------------------------------------------------------------------------


def is_cell(label: str) -> bool:
    return label.startswith(CELL_PREFIX)


def cell_label(layers: Sequence[str]) -> str:
    """A factorial cell's label: the layers whose candidates it applies, or the baseline."""
    return CELL_PREFIX + ("+".join(layers) or BASELINE_CELL)


def cell_layers(label: str) -> frozenset[str]:
    body = label.removeprefix(CELL_PREFIX)
    return frozenset() if body == BASELINE_CELL else frozenset(body.split("+"))


class ComparisonState(Value):
    """A comparison run as its log holds it: the registration, each layer's frozen candidate,
    phase 3's blocks and the factorial's, the arms' stops, the claims and the hand-over."""

    registered: ComparisonRegistered | None = None
    registration: Registration | None = None
    started: bool = False
    frozen: dict[str, CandidateFrozen] = Field(default_factory=dict[str, CandidateFrozen])
    blocks: tuple[ComparisonBlockPlayed, ...] = ()
    cells: tuple[ComparisonBlockPlayed, ...] = ()
    # Every block played, phase 3's and the factorial's, in the order the log recorded them.
    played: tuple[int, ...] = ()
    stops: dict[str, ComparisonArmStopped] = Field(default_factory=dict[str, ComparisonArmStopped])
    claimed: ComparisonClaimed | None = None
    handover: HandOverRecorded | None = None


def fold_comparison(log: Iterable[Envelope]) -> ComparisonState:
    """The run's comparison record; a block whose pairs are all a factorial cell's is the
    factorial's, and a second record of a layer, a stop or the claims keeps the first."""
    registered: ComparisonRegistered | None = None
    started = False
    frozen: dict[str, CandidateFrozen] = {}
    blocks: list[ComparisonBlockPlayed] = []
    cells: list[ComparisonBlockPlayed] = []
    stops: dict[str, ComparisonArmStopped] = {}
    claimed: ComparisonClaimed | None = None
    handover: HandOverRecorded | None = None
    played: list[int] = []
    for envelope in log:
        match envelope.payload:
            case ComparisonRegistered() as found if registered is None:
                registered = found
            case ExperimentStarted():
                started = True
            case CandidateFrozen() as found:
                frozen.setdefault(found.layer, found)
            case ComparisonBlockPlayed() as found:
                factorial = bool(found.pairs) and all(is_cell(p.layer) for p in found.pairs)
                (cells if factorial else blocks).append(found)
                played.append(found.block)
            case ComparisonArmStopped() as found:
                stops.setdefault(found.layer, found)
            case ComparisonClaimed() as found if claimed is None:
                claimed = found
            case HandOverRecorded() as found if handover is None:
                handover = found
            case _:
                pass
    return ComparisonState(
        registered=registered,
        registration=(Registration.model_validate(registered.registration) if registered else None),
        started=started,
        frozen=frozen,
        blocks=tuple(blocks),
        cells=tuple(cells),
        played=tuple(played),
        stops=stops,
        claimed=claimed,
        handover=handover,
    )


def arm_pairs(blocks: Iterable[ComparisonBlockPlayed], layer: str) -> tuple[ComparisonPair, ...]:
    return tuple(p for block in blocks for p in block.pairs if p.layer == layer)


def arm_counts(blocks: Iterable[ComparisonBlockPlayed], layer: str) -> Discordant:
    """A candidate's discordant pairs over the blocks it played (B105.7)."""
    return discordant((p.candidate_passed, p.condition_passed) for p in arm_pairs(blocks, layer))


def running(state: ComparisonState) -> tuple[ComparisonLayer, ...]:
    """The layers whose frozen candidate still plays phase 3, in the registered order."""
    registration = state.registration
    layers: list[ComparisonLayer] = (
        [r.layer for r in registration.layers] if registration is not None else []
    )
    return tuple(
        layer
        for layer in layers
        if (found := state.frozen.get(layer)) is not None
        and found.candidate is not None
        and layer not in state.stops
    )


def next_block_number(registration: Registration, played: Sequence[int]) -> int | None:
    """The next block in the recorded order (B105.6), none when the draw is used up."""
    order = [str(b) for b in registration.draw.order]
    found = next_block(order, [str(b) for b in played])
    return None if found is None else int(found)


def arm_stop(
    registration: Registration, layer: ComparisonLayer, block: int, counts: Discordant
) -> ComparisonArmStopped | None:
    """The block's rule on a candidate's pairs so far (B105.7): its stop, with the numbers it
    rests on, or none while it plays on."""
    rule = registration.rule
    decided = decide_arm(
        rule.rule(), counts.wins, counts.losses, counts.tasks, discordance=rule.discordance
    )
    stopped = STOPPED_AS[decided.outcome]
    if stopped is None:
        return None
    return ComparisonArmStopped(
        layer=layer,
        block=block,
        decision=stopped,
        tasks=decided.tasks,
        wins=decided.wins,
        losses=decided.losses,
        p_better=decided.p_better,
        futility=decided.predictive,
    )


def candidate_episodes(log: Iterable[Envelope]) -> tuple[CandidateEpisode, ...]:
    """Every phase-3 candidate episode with when its run recorded its start, else its block
    (a synthetic world records no episode), for B119.5's order check."""
    envelopes = tuple(log)
    starts = {
        e.payload.episode_id: e.at
        for e in envelopes
        if isinstance(e.payload, EpisodeStarted) and e.payload.episode_id is not None
    }
    return tuple(
        CandidateEpisode(
            department=pair.department,
            task_id=pair.task_id,
            episode_id=pair.candidate_episode,
            at=starts.get(pair.candidate_episode, envelope.at),
        )
        for envelope in envelopes
        if isinstance(envelope.payload, ComparisonBlockPlayed)
        for pair in envelope.payload.pairs
    )


# --- Claims (B105.9 to B105.11) and the utility (note 106) ------------------------------------


def _estimate(
    name: str,
    pairs: Sequence[ComparisonPair],
    *,
    candidate: bool,
    usd_per_eur: float,
    handoffs: Mapping[str, bool],
) -> ArmEstimate:
    """An arm's estimates per case on paired tasks (note 106 §3): the posterior mean success
    under a uniform prior, the mean cost in euros, the mean handoffs."""
    passes = [p.candidate_passed if candidate else p.condition_passed for p in pairs]
    costs = [(p.candidate_usd if candidate else p.condition_usd) or 0.0 for p in pairs]
    episodes = [p.candidate_episode if candidate else p.condition_episode for p in pairs]
    return ArmEstimate(
        arm=name,
        success=(1 + sum(passes)) / (2 + len(pairs)),
        cost=statistics.fmean(costs) / usd_per_eur if costs else 0.0,
        handoffs=statistics.fmean(handoffs.get(e, False) for e in episodes) if episodes else 0.0,
    )


def _points(found: ArmUtility) -> dict[str, float]:
    values = (found.expected, found.at_h_low, found.at_h_high, found.at_w_low, found.at_w_high)
    return {name: round(value, 9) for name, value in zip(UTILITY_POINTS, values, strict=True)}


def utilities(
    pairs: Sequence[ComparisonPair],
    utility: UtilityManifest,
    *,
    usd_per_eur: float,
    handoffs: Mapping[str, bool],
) -> tuple[dict[str, float], dict[str, float]]:
    """A candidate's U and the baseline condition's on the same tasks, at the registered values
    and the sensitivity values (note 105 §5)."""
    if not pairs:
        return {}, {}
    arms = (
        _estimate("candidate", pairs, candidate=True, usd_per_eur=usd_per_eur, handoffs=handoffs),
        _estimate("baseline", pairs, candidate=False, usd_per_eur=usd_per_eur, handoffs=handoffs),
    )
    found = {a.arm: _points(a) for a in pick(arms, utility).arms}
    return found["candidate"], found["baseline"]


def flips(candidate: Mapping[str, float], baseline: Mapping[str, float]) -> tuple[str, ...]:
    """The sensitivity points at which the candidate's U ranks against the baseline's otherwise
    than at the registered values."""
    if not candidate or not baseline:
        return ()
    side = candidate["registered"] < baseline["registered"]
    return tuple(
        point for point in UTILITY_POINTS[1:] if (candidate[point] < baseline[point]) != side
    )


def _log_costs(pairs: Sequence[ComparisonPair]) -> tuple[float, ...]:
    return tuple(
        math.log(p.candidate_usd) - math.log(p.condition_usd)
        for p in pairs
        if p.candidate_usd and p.condition_usd and p.candidate_usd > 0 and p.condition_usd > 0
    )


def _upper(wins: int, losses: int, tasks: int, alpha: float) -> float:
    """The one-sided upper bound on the paired difference: the lower bound of the reverse."""
    return -tango_lower(losses, wins, tasks, alpha)


def _claim(
    state: ComparisonState,
    registration: Registration,
    layer: str,
    gain: GainClaim,
    *,
    refused: Problems,
    utility: UtilityManifest,
    handoffs: Mapping[str, bool],
) -> ComparisonClaim:
    rule, rate = registration.rule, registration.usd_per_eur
    frozen = state.frozen.get(layer)
    spent = (frozen.spend.usd if frozen is not None else 0.0) / rate
    if frozen is None or frozen.candidate is None:
        return ComparisonClaim(
            layer=layer, kind="none", gain=0.0,
            text=f"proposed nothing: zero gain at €{spent:.4f} (note 105 §3)",
        )  # fmt: skip
    pairs = arm_pairs(state.blocks, layer)
    counts = arm_counts(state.blocks, layer)
    stop = state.stops.get(layer)
    decision = stop.decision if stop is not None else None
    if not counts.tasks:
        return ComparisonClaim(
            layer=layer, kind="none", decision=decision,
            text="played no held-out task: no estimate",
        )  # fmt: skip
    wins, losses, tasks = counts.wins, counts.losses, counts.tasks
    low = tango_lower(wins, losses, tasks, rule.alpha)
    high = _upper(wins, losses, tasks, rule.alpha)
    mine, base = utilities(pairs, utility, usd_per_eur=rate, handoffs=handoffs)
    cheaper = (
        as_good_cheaper(
            wins, losses, tasks, _log_costs(pairs), margin=rule.margin, alpha=rule.alpha
        )
        if decision != "graduated"
        else None
    )
    kind: ClaimKind = (
        "none"
        if refused
        else "gain"
        if gain.claimed
        else "as_good_cheaper"
        if cheaper is not None and cheaper.claimed
        else "none"
    )
    drift = (
        drift_tolerance(low + rule.margin) if kind == "as_good_cheaper" else drift_tolerance(low)
    )
    turned = flips(mine, base)
    sensitivity = _simulator_sensitivity(pairs) if registration.customers.pooled else None
    text = "; ".join(
        part
        for part in (
            _claim_text(kind, gain, cheaper, refused),
            f"U flips against the baseline at {', '.join(turned)}" if turned else "",
        )
        if part
    )
    return ComparisonClaim(
        layer=layer,
        kind=kind,
        decision=decision,
        tasks=tasks,
        wins=wins,
        losses=losses,
        gain=round((wins - losses) / tasks, 9),
        low=round(low, 9),
        high=round(high, 9),
        p_raw=round(gain.p_value, 12),
        p_adjusted=None if gain.adjusted is None else round(gain.adjusted, 12),
        drift_tolerance=round(drift.tolerance, 9),
        confirm_concurrently=kind != "none" and drift.mark is not None,
        utility=mine,
        text=text,
        per_simulator=dict(sensitivity.effects) if sensitivity is not None else {},
        simulator_p=sensitivity.p if sensitivity is not None else None,
        simulator_sensitive=sensitivity.sensitive if sensitivity is not None else False,
    )


def _simulator_sensitivity(pairs: Sequence[ComparisonPair]) -> Sensitivity:
    """B122.5: the candidate's paired effect over the condition per simulator member."""
    members = sorted({p.member for p in pairs if p.member is not None})

    def counts(member: str) -> MemberCounts:
        mine = [(p.candidate_passed, p.condition_passed) for p in pairs if p.member == member]
        return MemberCounts(
            member=member,
            wins=sum(1 for a, b in mine if a and not b),
            losses=sum(1 for a, b in mine if b and not a),
            pairs=len(mine),
        )

    return simulator_sensitivity(tuple(counts(m) for m in members))


def _claim_text(
    kind: ClaimKind, gain: GainClaim, cheaper: CheaperClaim | None, refused: Problems
) -> str:
    if refused:
        return "claims refused: " + "; ".join(p.message for p in refused) + "; an estimate only"
    if kind == "gain":
        return "the layer's candidate resolves more cases"
    if kind == "as_good_cheaper":
        return "as good, and cheaper"
    why = (
        "it did not graduate"
        if not gain.graduated
        else "its Holm-adjusted p-value is above alpha"
        if gain.adjusted is not None
        else "it is outside the family"
    )
    if cheaper is not None and cheaper.failing:
        why += f"; as good and cheaper fails on {', '.join(cheaper.failing)}"
    return f"an estimate, not a finding: {why}"


def claims(
    state: ComparisonState,
    *,
    refused: Problems = (),
    utility: UtilityManifest,
    handoffs: Mapping[str, bool] = MappingProxyType({}),
) -> ComparisonClaimed:
    """Phase 4 (note 105 §5): for every registered layer, its claim or its estimate. The
    family is every layer in the run (a layer that froze nothing is in it, with no
    discordant pair), or the registered primary layer. `refused` names why claims are refused
    (a flagged condition, B119.3; candidates played before the condition, B119.5): every
    layer is then an estimate."""
    registration = state.registration
    if registration is None:
        raise ValueError("claims need a registered run")
    layers: list[str] = [r.layer for r in registration.layers]
    arms: dict[str, FinalArm] = {
        layer: FinalArm(
            graduated=(stop := state.stops.get(layer)) is not None and stop.decision == "graduated",
            wins=arm_counts(state.blocks, layer).wins,
            losses=arm_counts(state.blocks, layer).losses,
        )
        for layer in layers
    }
    gains = {
        g.layer: g
        for g in gain_claims(arms, alpha=registration.rule.alpha, primary=registration.rule.primary)
    }
    return ComparisonClaimed(
        claims=tuple(
            _claim(
                state,
                registration,
                layer,
                gains[layer],
                refused=refused,
                utility=utility,
                handoffs=handoffs,
            )
            for layer in layers
        )
    )


# --- The hand-over (note 105 §7, B105.13) ---------------------------------------------------


def department_effects(state: ComparisonState) -> tuple[DepartmentEffect, ...]:
    """Each candidate's gain in success over the baseline condition per department, on the
    held-out tasks it played there."""
    found: list[DepartmentEffect] = []
    for layer in dict.fromkeys(p.layer for b in state.blocks for p in b.pairs):
        pairs = arm_pairs(state.blocks, layer)
        for department in sorted({p.department for p in pairs}):
            mine = [p for p in pairs if p.department == department]
            gain = sum(p.candidate_passed for p in mine) - sum(p.condition_passed for p in mine)
            found.append(
                DepartmentEffect(
                    layer=layer, department=department, gain=gain / len(mine), tasks=len(mine)
                )
            )
    return tuple(found)


def frontier_records(log: Iterable[Envelope], *, usd_per_eur: float) -> tuple[FrontierRecord, ...]:
    """The model layer's frontier per role: the arms that played, those kept (not dropped),
    its spend in euros and its episodes (note 106)."""
    return tuple(
        FrontierRecord(
            role=role,
            played=len(played := {o.arm for b in run.batches for o in b.outcomes}),
            kept=len(played - run.dropped),
            spend_eur=sum(b.spend.usd for b in run.batches) / usd_per_eur,
            episodes=sum(len(b.outcomes) for b in run.batches),
        )
        for role, run in role_runs(log).items()
        if run.batches
    )


def round_records(
    log: Iterable[Envelope], state: ComparisonState, *, usd_per_eur: float
) -> tuple[RoundRecord, ...]:
    """The prompt and harness layers' rounds (note 102): the children each registered, the one
    it put forward (the learner's rejected proposals are not in the run's log), whether it froze
    a candidate, its spend and its episodes."""
    envelopes = tuple(log)
    found: list[RoundRecord] = []
    for layer, frozen in state.frozen.items():
        if layer == "model" or frozen.round is None:
            continue
        children = {
            e.payload.candidate
            for e in envelopes
            if isinstance(e.payload, CandidateProposed) and e.payload.round == frozen.round
        }
        chosen = frozen.candidate
        put = chosen is not None and (chosen.context in children or chosen.harness in children)
        found.append(
            RoundRecord(
                layer=layer,
                proposed=len(children),
                accepted=int(put),
                candidate=chosen is not None,
                spend_eur=frozen.spend.usd / usd_per_eur,
                episodes=sum(
                    1
                    for e in envelopes
                    if isinstance(e.payload, EpisodeStarted) and e.payload.round == frozen.round
                ),
            )
        )
    return tuple(found)


def comparison_handover(log: Iterable[Envelope], state: ComparisonState) -> HandOver:
    """What the run hands the next one (B105.13): the yields, every department's effect, and
    one curve point per layer the run optimised; a layer that froze nothing is a point at zero
    gain at its spend (B105.5)."""
    registration = state.registration
    if registration is None:
        raise ValueError("a hand-over needs a registered run")
    envelopes = tuple(log)
    rate = registration.usd_per_eur
    rounds = round_records(envelopes, state, usd_per_eur=rate)
    frontiers = frontier_records(envelopes, usd_per_eur=rate)
    effects = department_effects(state)
    found = hand_over(rounds, frontiers, effects)
    points = {p.layer: p for p in found.curve}
    curve: list[CurvePoint] = []
    for layer in (r.layer for r in registration.layers):
        frozen = state.frozen.get(layer)
        spend = (frozen.spend.usd if frozen is not None else 0.0) / rate
        none = frozen is None or frozen.candidate is None
        mine = [e for e in effects if e.layer == layer]
        tasks = sum(e.tasks for e in mine)
        gain = sum(e.gain * e.tasks for e in mine) / tasks if tasks else None
        point = points.get(layer) or CurvePoint(layer=layer, spend_eur=spend, gain=gain, episodes=0)
        curve.append(point.model_copy(update={"gain": 0.0}) if none else point)
    return found.model_copy(update={"curve": tuple(curve)})


# --- The factorial (note 105 §6, B105.12) ----------------------------------------------------


def candidate_changes(candidate: LabConfig, baseline: LabConfig) -> dict[str, str]:
    """A frozen candidate as the fields it changes on the baseline: its context, its harness
    profile, and its model choice per module."""
    found: dict[str, str] = {}
    if candidate.context != baseline.context:
        found["context"] = candidate.context
    if candidate.harness is not None and candidate.harness != baseline.harness:
        found["harness"] = candidate.harness
    found |= {
        f"{MODEL_FIELD}{module}": option
        for module, option in candidate.options.items()
        if baseline.options.get(module) != option
    }
    return found


def cell_config(baseline: LabConfig, changes: Mapping[str, str]) -> LabConfig:
    """A cell's configuration: the baseline with the cell's changes applied."""
    choice = dict(baseline.options) | {
        field.removeprefix(MODEL_FIELD): value
        for field, value in changes.items()
        if field.startswith(MODEL_FIELD)
    }
    return baseline.model_copy(
        update={
            "context": changes.get("context", baseline.context),
            "harness": changes.get("harness", baseline.harness),
            "options": choice,
        }
    )


def factorial_cells(state: ComparisonState) -> tuple[Cell, ...] | Problems:
    """The 2^k cells of the run's frozen candidates (B105.12), refused when two of them change
    the same field or when no layer froze a candidate."""
    registration = state.registration
    if registration is None:
        raise ValueError("a factorial needs a registered run")
    baseline = _baseline_config(state)
    chosen = [
        FactorialCandidate(layer=layer, changes=candidate_changes(found.candidate, baseline))
        for layer in (r.layer for r in registration.layers)
        if (found := state.frozen.get(layer)) is not None
        and found.candidate is not None
        and candidate_changes(found.candidate, baseline)
    ]
    if not chosen:
        return (
            Problem(
                code="invalid_factorial",
                message="no layer froze a candidate that changes the baseline: nothing to compose",
            ),
        )
    return cells(chosen)


def _baseline_config(state: ComparisonState) -> LabConfig:
    """The frozen baseline every layer started from, as registered."""
    if state.registration is None:
        raise ValueError("a registered run")
    return state.registration.start


class FactorialResult(Value):
    """The factorial's cells on its blocks (note 105 §6): each cell's mean success and
    episodes, the main effects, the two-way interactions and the exact Shapley values."""

    layers: tuple[str, ...]
    blocks: tuple[int, ...]
    cells: dict[str, tuple[float, int]]
    main: dict[str, float]
    interactions: dict[str, float]
    shapley: dict[str, float]


def factorial_result(state: ComparisonState) -> FactorialResult | None:
    """The factorial's estimates from its recorded cells; none until every cell has played."""
    if not state.cells:
        return None
    by_cell: dict[str, list[bool]] = {}
    for block in state.cells:
        for pair in block.pairs:
            by_cell.setdefault(pair.layer, []).append(pair.candidate_passed)
    layers = tuple(sorted({layer for label in by_cell for layer in cell_layers(label)}))
    means = {cell_layers(label): statistics.fmean(found) for label, found in by_cell.items()}
    if len(means) != 2 ** len(layers):
        return None
    return FactorialResult(
        layers=layers,
        blocks=tuple(b.block for b in state.cells),
        cells={label: (statistics.fmean(found), len(found)) for label, found in by_cell.items()},
        main=main_effects(layers, means),
        interactions={f"{a}x{b}": v for (a, b), v in interactions(layers, means).items()},
        shapley=shapley(layers, means),
    )


# --- The report (note 105, B105.14; note 119, B119.10, B119.15, B119.16) --------------------


class EpisodeMeasure(Value):
    """What one episode took (design note 145): its wall-clock seconds and the agent's tokens,
    input and output; none where its record holds none."""

    seconds: float | None = None
    tokens: int | None = None


def gold_writes(grade: GradeReport) -> bool | None:
    """Whether the task's gold makes a write (B145.4), which only the grader knows: its gold
    state differs from the state the episode started in. None when the grade holds no gold
    state, never a guess."""
    return None if grade.gold is None else grade.gold != grade.initial


def episode_measures(log: Iterable[Envelope]) -> dict[str, EpisodeMeasure]:
    """Each finished episode's seconds and tokens as a run's log records them."""
    return {
        done.episode_id: EpisodeMeasure(
            seconds=done.seconds, tokens=done.usage.tokens if done.usage is not None else None
        )
        for envelope in log
        if isinstance(done := envelope.payload, EpisodeCompleted) and done.episode_id is not None
    }


class ReportContext(Value):
    """What a comparison's report adds to its run's log: who may read it, the condition as the
    run read it (none when it was not read again), the baseline's newer versions, the run's
    own spend, the condition's spend and the run's amortised share of it, the experiment's
    other registrations, the baseline condition's U on the tasks played, and why phase 3
    ended before its arms did, if it did."""

    run: str
    profile: str
    synthetic: bool = False
    publishable: bool = False
    reading: ConditionReading | None = None
    # Whether the reading compared the fingerprint now; a report read from the logs alone
    # does not.
    fingerprint: bool = True
    newer: tuple[int, ...] = ()
    spend: SpendTotal = SpendTotal()
    condition_usd: float = 0.0
    share: RunShare | None = None
    registrations: tuple[tuple[str, str], ...] = ()
    baseline_utility: dict[str, float] = Field(default_factory=dict[str, float])
    stopped: str = ""
    # Design note 107 §8: each context's estimated tokens per section, for the baseline's
    # context and each frozen candidate whose context differs from it, by layer.
    context_tokens: dict[str, dict[str, int]] = Field(default_factory=dict[str, dict[str, int]])
    # Design note 145 (the claim's companions): each episode's wall-clock seconds and the
    # agent's tokens, by episode id, from the logs of the runs that played them; an episode
    # the logs do not hold is absent, and reads "not known".
    episodes: dict[str, EpisodeMeasure] = Field(default_factory=dict[str, EpisodeMeasure])


def _eur(usd: float, rate: float) -> str:
    return f"€{usd / rate:.4f}"


def _purposes(spend: SpendTotal, rate: float) -> str:
    found = ", ".join(f"{p} {_eur(usd, rate)}" for p, usd in sorted(spend.by_purpose.items()))
    return found or "nothing on the meter"


def _utility_text(points: Mapping[str, float]) -> str:
    if not points:
        return "U not estimated"
    return (
        f"U €{points['registered']:.3f} (h low/high €{points['h_low']:.3f}/"
        f"{points['h_high']:.3f}, w low/high €{points['w_low']:.3f}/{points['w_high']:.3f})"
    )


def _candidate_text(layer: str, candidate: LabConfig, baseline: LabConfig) -> str:
    changes = candidate_changes(candidate, baseline)
    if layer == "model":
        choice = candidate.options
        return "model choice " + (
            ", ".join(f"{module} on {option}" for module, option in sorted(choice.items()))
            or "the profile's routes"
        )
    return (
        ", ".join(f"{field} `{value}`" for field, value in sorted(changes.items())) or "unchanged"
    )


def _registration_lines(state: ComparisonState, context: ReportContext) -> list[str]:
    registration, registered = state.registration, state.registered
    assert registration is not None
    assert registered is not None
    pinned, rule, draw = registration.baseline, registration.rule, registration.draw
    utility = UtilityManifest.model_validate(registration.utility)
    h, w = utility.h, utility.w
    lines = [
        f"- Registered `{registered.digest}` before any episode; seed {registration.seed}; "
        f"spec `{registration.spec_digest}`.",
        f"- Baseline `{pinned.name}`, version {pinned.version}, content id "
        f"`{pinned.content_id}`; condition `{pinned.condition}` on profile `{pinned.profile}`.",
        *(
            f"- A newer version exists: version {number} of `{pinned.name}` exists; this run "
            f"stays on version {pinned.version} (design note 119)."
            for number in context.newer
        ),
        f"- Split lock `{registration.split_lock}`; held-out draw `{draw.digest}` from "
        f"`{draw.pool}`: {len(draw.blocks)} blocks of {rule.block}, consumed in the order "
        f"{', '.join(str(b) for b in draw.order)}.",
        f"- Rule: graduation at P(better) >= {rule.threshold:.6g} (calibration "
        f"`{rule.calibration}`, `{rule.calibration_digest}`), blocks of {rule.block}, a cap of "
        f"{rule.cap} tasks, futility below {rule.futility:g}; family "
        f"{', '.join(rule.family)} under Holm at alpha {rule.alpha:g}; margin "
        f"{rule.margin * 100:g} points.",
        f"- Utility: h €{h.eur:g} per failed case (€{h.low:g} to €{h.high:g}), w €{w.eur:g} per "
        f"person-minute (€{w.low:g} to €{w.high:g}), {utility.handoff_minutes:g} minutes per "
        "handoff.",
    ]
    lines.extend(
        f"- Also registered for this experiment: run `{run}`, `{digest}`."
        for run, digest in context.registrations
    )
    return lines


def _condition_lines(context: ReportContext, rate: float) -> list[str]:
    reading = context.reading
    lines: list[str] = []
    if reading is None:
        lines.append("- The condition was not read for this report.")
    else:
        changes = reading.changes
        lines.extend(
            (
                "- Fingerprint: not compared again for this report; the run's start did."
                if not context.fingerprint
                else "- Fingerprint: unchanged."
                if not changes
                else "- Fingerprint changes: "
                + ", ".join(f"{field} ({change})" for field, change in sorted(changes.items()))
                + ".",
                f"- Flagged: {', '.join(reading.flagged) or 'none'}.",
                f"- Waivers: {', '.join(reading.waived) or 'none'}.",
            )
        )
        drift = reading.drift
        runs = len(drift.runs)
        lines.append(
            f"- Sentinel: drift {'none estimated' if drift.mean is None else f'{drift.mean:+.3f}'} "
            f"[{drift.low:+.3f}, {drift.high:+.3f}] over {drift.episodes} replays from {runs} "
            f"run{'' if runs == 1 else 's'}, tolerance {drift.tolerance * 100:g} points: "
            f"{'ALARM, a person decides' if drift.alarm else 'quiet'}."
        )
    share = context.share
    lines.append(
        f"- Spend: ${context.condition_usd:.4f} recorded once against the condition"
        + (
            f"; this run's amortised share ${share.amortised:.4f}, apart from its own spend "
            f"(${share.own:.4f} = {_eur(share.own, rate)}) and never against its cap."
            if share is not None
            else "."
        )
    )
    return lines


def _layer_lines(state: ComparisonState, registration: Registration) -> list[str]:
    rate = registration.usd_per_eur
    runner = ComparisonSpec.model_validate(registration.spec).lab_runner
    lines: list[str] = []
    for layer in (r.layer for r in registration.layers):
        frozen = state.frozen.get(layer)
        if frozen is None:
            lines.append(f"- {layer}: not optimised yet.")
            continue
        spend = f"spend {_eur(frozen.spend.usd, rate)} ({_purposes(frozen.spend, rate)})"
        if runner is not None and layer != "model":
            # Design notes 142 and 145: who wrote the change, and what it used.
            unpriced = frozen.spend.unpriced_tokens
            spend += f"; written by the lab runner {runner}" + (
                f", {unpriced:,} tokens without a price, counted and not charged"
                if unpriced
                else ""
            )
        if frozen.candidate is None:
            why = frozen.note or "proposed nothing"
            lines.append(
                f"- {layer}: none; {why}: zero gain at {_eur(frozen.spend.usd, rate)}; {spend}."
            )
            continue
        text = _candidate_text(layer, frozen.candidate, registration.start)
        lines.append(f"- {layer}: candidate {text}; {spend}.")
    return lines


def _claim_line(claim: ComparisonClaim, stop: ComparisonArmStopped | None) -> str:
    if claim.gain is None or claim.low is None or claim.high is None:
        return f"- {claim.layer} candidate: {claim.text}."
    if claim.tasks == 0:
        return f"- {claim.layer} candidate: {claim.text}; {_utility_text(claim.utility)}."
    decided = (
        f"{stop.decision} after block {stop.block}, {stop.tasks} tasks (P(better) "
        f"{stop.p_better:.4f}"
        + (f", predictive {stop.futility:.3f}" if stop.futility is not None else "")
        + ")"
        if stop is not None
        else f"not stopped after {claim.tasks} tasks"
    )
    holm = "-" if claim.p_adjusted is None else f"{claim.p_adjusted:.4g}"
    kind = {"gain": "CLAIM", "as_good_cheaper": "CLAIM", "none": "estimate"}[claim.kind]
    tolerance = claim.drift_tolerance or 0.0
    return (
        f"- {claim.layer} candidate: {decided}; wins {claim.wins}, losses {claim.losses}; gain "
        f"{claim.gain:+.3f} [{claim.low:+.3f}, {claim.high:+.3f}]; McNemar p "
        f"{claim.p_raw if claim.p_raw is not None else 1.0:.4g}, Holm {holm}; {kind}: "
        f"{claim.text}; drift tolerance {tolerance * 100:.1f} points"
        + ("; confirm concurrently" if claim.confirm_concurrently else "")
        + f"; {_utility_text(claim.utility)}"
        + _simulator_text(claim)
        + "."
    )


def _simulator_text(claim: ComparisonClaim) -> str:
    """B122.5: the effect per simulator, and the label when it is simulator-sensitive."""
    if not claim.per_simulator:
        return ""
    effects = ", ".join(f"{m} {e:+.0%}" for m, e in sorted(claim.per_simulator.items()))
    label = "; simulator-sensitive" if claim.simulator_sensitive else ""
    return f"; per simulator {effects} (homogeneity p {claim.simulator_p or 1.0:.3f}){label}"


# --- How the run ended, and the claim with its companions (design note 145) ------------------

# The words a person reads first, the same as the stage's verdict (`VERDICT_WORDS`, B145.26).
ENDING_WORDS: Final[Mapping[StoppedAs, str]] = MappingProxyType(
    {"graduated": "Graduated", "futile": "No better", "inconclusive": "Not settled"}
)
ENDED_AS: Final[Mapping[StoppedAs, str]] = MappingProxyType(
    {
        "graduated": "graduated",
        "futile": "stopped for futility",
        "inconclusive": "ended inconclusive at the cap",
    }
)
NOT_KNOWN: Final = "not known"


class Ending(Value):
    """How one layer's candidate ended (B145.5): the word, and the sentence behind it with the
    numbers it rests on. Every ending is one of these, a graduation and the others alike."""

    layer: str
    word: str
    text: str


def ending(state: ComparisonState, layer: str, stopped: str = "") -> Ending:
    """The layer's ending from the run's log; `stopped` is why its blocks ended before the rule
    did, when the run knows it."""
    registration = state.registration
    assert registration is not None
    frozen, stop = state.frozen.get(layer), state.stops.get(layer)
    counts = arm_counts(state.blocks, layer)
    played = f"{counts.tasks} held-out tasks (wins {counts.wins}, losses {counts.losses})"
    if frozen is None:
        return Ending(
            layer=layer, word="Not finished", text=f"the {layer} layer is not optimised yet"
        )
    if frozen.candidate is None:
        return Ending(
            layer=layer, word="No candidate",
            text=f"the {layer} layer proposed nothing to measure",
        )  # fmt: skip
    if stop is None:
        if state.claimed is None:
            return Ending(
                layer=layer, word="Not finished",
                text=f"the {layer} candidate is still playing, {played} so far",
            )  # fmt: skip
        why = stopped or "its blocks ended before the rule did"
        return Ending(
            layer=layer, word="Not settled",
            text=f"the {layer} candidate's blocks ended early after {played}: {why}",
        )  # fmt: skip
    word = ENDING_WORDS[stop.decision]
    match stop.decision:
        case "graduated":
            claim = next(
                (c for c in (state.claimed.claims if state.claimed else ()) if c.layer == layer),
                None,
            )
            text = f"the {layer} candidate graduated after {played}"
            if claim is not None and claim.kind != "gain":
                word, text = f"{word}, not claimed", f"{text}; {claim.text}"
        case "futile":
            text = f"the {layer} candidate stopped for futility after {played}"
        case "inconclusive":
            text = (
                f"the {layer} candidate is inconclusive at the cap of {registration.rule.cap} "
                f"held-out tasks (wins {counts.wins}, losses {counts.losses})"
            )
    return Ending(layer=layer, word=word, text=text)


def headline(state: ComparisonState, stopped: str = "") -> str:
    """The report's first line (B145.5): how the run ended, in the same place and with the
    same weight whether it graduated, stopped for futility or ended at the cap."""
    registration = state.registration
    assert registration is not None
    found = [ending(state, r.layer, stopped) for r in registration.layers]
    return "# " + "; ".join(f"{e.word}: {e.text}" for e in found)


def replication_lines(
    name: str, seeds: Sequence[int], states: Mapping[int, ComparisonState]
) -> tuple[str, ...]:
    """The experiment over the seeds it declares (design note 145 §1, replication): how many
    of them graduated, per layer, in the first line ("k of 3 graduated"), then every declared
    seed's ending, a seed without a registered run as not run. A seed graduated when its
    candidate graduated and the claim stands; one registered run is one result."""
    ran = {seed: s for seed in seeds if (s := states.get(seed)) and s.registration is not None}
    layers = tuple(
        dict.fromkeys(
            planned.layer
            for state in ran.values()
            if state.registration is not None
            for planned in state.registration.layers
        )
    )
    counts = "; ".join(
        f"{layer}: "
        f"{sum(1 for s in ran.values() if ending(s, layer).word == ENDING_WORDS['graduated'])}"
        f" of {len(seeds)} graduated"
        for layer in layers
    )
    finished = sum(1 for s in ran.values() if s.claimed is not None)
    lines = [
        f"# {counts}" if counts else f"# No seed of {len(seeds)} has run",
        "",
        f"Layer comparison `{name}`: seeds {', '.join(str(s) for s in seeds)} declared, "
        f"{finished} finished. One registered run is one result; every ending is reported.",
    ]
    for seed in seeds:
        state = ran.get(seed)
        lines.append(
            f"- seed {seed}: not run."
            if state is None
            else f"- seed {seed}: {headline(state).removeprefix('# ')}"
        )
    return tuple(lines)


def _rate(passed: int, total: int) -> str:
    return f"{passed} of {total} ({passed / total:.1%})" if total else "0 of 0"


def _arms(pairs: Sequence[ComparisonPair]) -> str:
    return (
        f"candidate {_rate(sum(p.candidate_passed for p in pairs), len(pairs))}, baseline "
        f"condition {_rate(sum(p.condition_passed for p in pairs), len(pairs))}"
    )


def _split_line(layer: str, pairs: Sequence[ComparisonPair]) -> str:
    """B145.4: pass rates where the gold makes a write and where it does not, apart. Grading on
    the database alone rewards doing nothing on the second kind, so the first is the harder
    evidence. A pair whose record does not say is never guessed."""
    writes = [p for p in pairs if p.write_required is True]
    others = [p for p in pairs if p.write_required is False]
    unknown = len(pairs) - len(writes) - len(others)
    if not writes and not others:
        return (
            f"- {layer}, write-required tasks and the others apart: {NOT_KNOWN} (the record "
            "does not say which tasks' gold makes a write)."
        )
    return (
        f"- {layer}, write-required tasks: {_arms(writes)}; other tasks: {_arms(others)}"
        + (f"; {NOT_KNOWN} for {unknown} tasks" if unknown else "")
        + "."
    )


def _per_resolved(
    episodes: Sequence[str], resolved: int, measures: Mapping[str, EpisodeMeasure]
) -> str:
    """An arm's seconds and tokens per resolved task: everything its episodes took, failed
    ones included, over the tasks it resolved; "not known" unless every episode is on record."""
    found = [measures.get(e) for e in episodes]
    seconds = [m.seconds for m in found if m is not None and m.seconds is not None]
    tokens = [m.tokens for m in found if m is not None and m.tokens is not None]
    if not episodes or len(seconds) < len(episodes) or len(tokens) < len(episodes):
        return NOT_KNOWN
    if not resolved:
        return (
            f"no task resolved ({sum(seconds):.1f} s and {sum(tokens):,} tokens over "
            f"{len(episodes)} episodes)"
        )
    return (
        f"{sum(seconds) / resolved:.1f} s and {round(sum(tokens) / resolved):,} tokens "
        f"({resolved} resolved of {len(episodes)})"
    )


def _claim_section(state: ComparisonState, context: ReportContext) -> list[str]:
    """The claim as it was registered and its companions (design note 145 §1): the estimate
    with its interval, pass rates on write-required tasks apart, seconds and tokens per
    resolved task, and how the run ended."""
    registration, registered = state.registration, state.registered
    assert registration is not None
    assert registered is not None
    alpha = registration.rule.alpha
    lines = [
        "- Registered: each layer's candidate against the baseline condition on the held-out "
        f"draw, verified pass rate, paired by task (`{registered.digest}`, before any episode).",
    ]
    claimed = {c.layer: c for c in (state.claimed.claims if state.claimed else ())}
    for layer in (r.layer for r in registration.layers):
        found = ending(state, layer, context.stopped)
        pairs = arm_pairs(state.blocks, layer)
        claim = claimed.get(layer)
        if not pairs or claim is None or claim.gain is None:
            lines.append(
                f"- {layer} result: {found.word}. {found.text[0].upper()}{found.text[1:]}."
            )
            continue
        kind = "CLAIM" if claim.kind != "none" else "estimate"
        interval = (
            f" [{claim.low:+.3f}, {claim.high:+.3f}] (each a one-sided {1 - alpha:.0%} bound)"
            if claim.low is not None and claim.high is not None
            else ""
        )
        lines.append(
            f"- {layer} result: {found.word}. Verified pass rate: {_arms(pairs)}; estimate "
            f"{claim.gain:+.3f}{interval}; {kind}: {claim.text}."
        )
        lines.append(_split_line(layer, pairs))
        mine = _per_resolved(
            [p.candidate_episode for p in pairs],
            sum(p.candidate_passed for p in pairs),
            context.episodes,
        )
        theirs = _per_resolved(
            [p.condition_episode for p in pairs],
            sum(p.condition_passed for p in pairs),
            context.episodes,
        )
        lines.append(
            f"- {layer}, per resolved task: "
            + (
                f"{NOT_KNOWN} (the logs hold no seconds or tokens for these episodes)"
                if mine == theirs == NOT_KNOWN
                else f"candidate {mine}; baseline condition {theirs}"
            )
            + "."
        )
    for layer in (r.layer for r in registration.layers):
        stop = state.stops.get(layer)
        found = ending(state, layer, context.stopped)
        lines.append(
            f"- Ended: {layer} {ENDED_AS[stop.decision]} after block {stop.block}, "
            f"{stop.tasks} held-out tasks (P(better) {stop.p_better:.4f}"
            + (f", predictive {stop.futility:.3f}" if stop.futility is not None else "")
            + f"). {found.word}."
            if stop is not None
            else f"- Ended: {found.text}. {found.word}."
        )
    return lines


def _factorial_lines(found: FactorialResult) -> list[str]:
    lines = [
        f"- Blocks {', '.join(str(b) for b in found.blocks)}, every cell in one window; cells: "
        + "; ".join(
            f"{label.removeprefix(CELL_PREFIX)} {mean:.3f} ({n} episodes)"
            for label, (mean, n) in sorted(found.cells.items())
        )
        + ".",
        "- Main effects: "
        + ", ".join(f"{layer} {value:+.3f}" for layer, value in found.main.items())
        + ".",
        "- Shapley values: "
        + ", ".join(f"{layer} {value:+.3f}" for layer, value in found.shapley.items())
        + f" (they sum to {sum(found.shapley.values()):+.3f}, the full configuration's gain).",
    ]
    if found.interactions:
        lines.append(
            "- Two-way interactions: "
            + ", ".join(f"{pair} {value:+.3f}" for pair, value in found.interactions.items())
            + "."
        )
    return lines


def _context_lines(context: ReportContext) -> list[str]:
    """Each context's tokens per section (design note 107 §8): a candidate that wins by
    growing its prompt shows it."""
    if not context.context_tokens:
        return []
    return [
        "",
        "## Context sections",
        "",
        *(
            f"- {owner}: "
            + ", ".join(f"{section} {n}" for section, n in tokens.items())
            + f" (about {sum(tokens.values())} tokens)."
            for owner, tokens in context.context_tokens.items()
        ),
    ]


def render_comparison(state: ComparisonState, context: ReportContext) -> str:
    """The run's report (B105.14, B119.10, B119.15, B119.16): its registration with the pinned
    baseline version, its digests and its rule; the condition as read, with the sentinel's
    drift and the amortised share; each layer's candidate or none with its spend by purpose;
    each candidate's phase-3 result and claim or estimate with its interval, drift tolerance
    and U; the run's own spend; the factorial and the hand-over, when recorded. Design note
    145: its first line is how the run ended (B145.5), and the claim's section, first after
    the head, gives the claim with its companions (B145.4)."""
    registration = state.registration
    if registration is None or state.registered is None:
        raise ValueError("a report needs a registered run")
    rate = registration.usd_per_eur
    spec = ComparisonSpec.model_validate(registration.spec)
    budget = spec.budget
    lines = [
        headline(state, context.stopped),
        "",
        f"Layer comparison `{registration.experiment}`, run `{context.run}`.",
        "Synthetic world: never for the post."
        if context.synthetic
        else f"Profile `{context.profile}`: "
        + ("may reach the post." if context.publishable else "offline, not for the post."),
        "Only runs on the `fast` profile may reach the post (design note 103); claims come only "
        "from this comparison (ADR-019), and selection results are never findings.",
        *(
            (
                f"Cost axis `{spec.cost_axis}`: every euro below is a hosted-equivalent euro, "
                "each local model's tokens at its hosted equivalent's price (design note 145). "
                "Nothing was paid for them.",
            )
            if spec.cost_axis is not None
            else ()
        ),
        "",
        "## The claim",
        "",
        *_claim_section(state, context),
        "",
        "## Registration",
        "",
        *_registration_lines(state, context),
        "",
        "## Baseline condition",
        "",
        *_condition_lines(context, rate),
        "",
        "## Layers, each optimised from the frozen baseline",
        "",
        *_layer_lines(state, registration),
        *_context_lines(context),
        "",
        "## Held-out blocks and claims",
        "",
    ]
    lines.append(
        f"- Blocks played: {', '.join(str(b.block) for b in state.blocks) or 'none'}"
        + (f"; phase 3 ended early: {context.stopped}" if context.stopped else "")
        + "."
    )
    if state.claimed is not None:
        lines.extend(_claim_line(c, state.stops.get(c.layer)) for c in state.claimed.claims)
    else:
        lines.append("- No claims recorded yet.")
    lines.append(
        f"- Baseline condition on the tasks played: {_utility_text(context.baseline_utility)}."
    )
    lines.extend(
        (
            "",
            "## Spend",
            "",
            f"- This run: ${context.spend.usd:.4f} = {_eur(context.spend.usd, rate)} "
            f"({_purposes(context.spend, rate)}), against its cap of €{budget.eur:g} (layers "
            f"€{sum(r.eur for r in registration.layers):g}, evaluation €{budget.evaluation_eur:g}, "
            f"reserve €{budget.reserve_eur:g}); dollars at {rate:g} per euro.",
        )
    )
    found = factorial_result(state)
    if found is not None:
        lines.extend(("", "## Factorial", "", *_factorial_lines(found)))
    if state.handover is not None:
        handed = HandOver.model_validate(state.handover.handover)
        yields = handed.yields
        lines.extend(
            (
                "",
                "## Hand-over",
                "",
                f"- Yields: GEPA children Beta({yields.children.a}, {yields.children.b}), "
                f"frontier arms Beta({yields.arms.a}, {yields.arms.b}), rounds with a candidate "
                f"Beta({yields.rounds.a}, {yields.rounds.b}).",
                *(
                    f"- Curve point {p.layer}: €{p.spend_eur:.4f}, gain "
                    f"{'not measured' if p.gain is None else f'{p.gain:+.3f}'}, {p.episodes} "
                    "episodes."
                    for p in handed.curve
                ),
                *(
                    f"- Effect of {e.layer} on {e.department}: {e.gain:+.3f} over {e.tasks} tasks."
                    for e in handed.effects
                ),
            )
        )
    return "\n".join(lines) + "\n"
