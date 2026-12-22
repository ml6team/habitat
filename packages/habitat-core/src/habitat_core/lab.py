"""The layer experiment (design note 098): its spec, the panel, the decision on a step, the
choice of the next step, the budget's arithmetic, the scorecard and the synthetic world. Pure.

A run spends a token budget across four layers (model, prompt, harness, environment): it
plays every configuration on a fixed validation panel, promotes a candidate when its paired
gain is worth it, steps the layer whose next step promises the most gain per dollar
(Thompson sampling on a normal posterior), and stops a layer, and the run, when learning
stalls or the money runs out. Everything here is a function of the spec, the seed and what
was observed, so a run's decisions replay exactly from its log.
"""

import math
import statistics
from collections.abc import Collection, Mapping, Sequence
from statistics import NormalDist
from typing import Literal, Self, cast

from pydantic import ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic_core import InitErrorDetails, PydanticCustomError

from .baseline import BASELINE_NAME
from .context import MODULES
from .domain import Value
from .draws import uniform
from .environment import BAND
from .events import (
    ChainResumed,
    LabInterrupted,
    LabMeasured,
    LabPlanned,
    LabStepped,
    LabStopped,
    Log,
    ScenariosRan,
)
from .harness_records import AgentCaps, HeldOutSpec, ScreenSizes, TrialSpec
from .lab_types import (
    LAB_LAYERS,
    PHASE_ORDER,
    SPEND_FAMILIES,
    SPEND_PURPOSES,
    ArmStats,
    Confirmation,
    Curtailed,
    Draw,
    LabConfig,
    LabLayer,
    Paired,
    PanelItem,
    PanelRun,
    Prior,
    Schedule,
    SpendFamily,
    SpendPurpose,
    SpendTotal,
    StepOutcome,
    StopReason,
    lab_config_id,
)
from .learning import LEARNER_SECTIONS
from .mechanism import MechanismSpec
from .membership import Clause, Predicate, predicate_problems
from .model_arms import ResolvedArm
from .plays import can_read_broken, smallest_reference
from .problems import Problem, Problems

_NORMAL = NormalDist()
PROMOTED: frozenset[StepOutcome] = frozenset({"promoted", "promoted_efficiency"})

# --- The spec --------------------------------------------------------------------------------


class LabBudget(Value):
    """The token budget: all model spend of a run, every role. At least one cap is set."""

    eur: float | None = Field(default=None, gt=0)
    tokens: int | None = Field(default=None, ge=1)
    usd_per_eur: float = Field(default=1.10, gt=0)
    rate_date: str | None = None
    # Estimates are means; work starts only when they fit with this much to spare.
    headroom: float = Field(default=0.1, ge=0, le=1)

    @model_validator(mode="after")
    def _a_cap(self) -> Self:
        if self.eur is None and self.tokens is None:
            raise ValueError("a budget caps euros, tokens or both")
        return self

    @property
    def usd(self) -> float | None:
        return self.eur * self.usd_per_eur if self.eur is not None else None


class PanelSpec(Value):
    tasks: int = Field(default=10, ge=1)
    repeats: int = Field(default=1, ge=1, le=5)
    # Design note 132 §4: validation tasks the panel leaves out (broken as data), omitted
    # when empty, so specs without it keep their digests.
    exclude: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)


class ExperimentBaseline(Value):
    """Design note 134: the baseline lineage an experiment's submission brings up to date,
    and the euros its condition's measurement may spend."""

    lineage: str = Field(pattern=BASELINE_NAME)
    budget_eur: float = Field(gt=0)


# Design note 144 §3: the shortlist's default size.
DEFAULT_SHORTLIST = 2


class ModelLayerSpec(Value):
    """The model layer: the options it screens. Design note 144 §3: `catalogue: profile`
    makes its options every option the profile declares (but those `leave_out` names), of
    which the planner shortlists at most `shortlist` in an agent's first loop; the three
    omitted when unset, so specs keep their digests."""

    options: tuple[str, ...] = ()
    catalogue: Literal["profile"] | None = Field(default=None, exclude_if=lambda v: v is None)
    shortlist: int | None = Field(default=None, ge=0, le=8, exclude_if=lambda v: v is None)
    leave_out: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)

    @property
    def from_profile(self) -> bool:
        """Design note 144 §3: whether the options are the profile's catalogue."""
        return self.catalogue == "profile"

    @property
    def shortlist_size(self) -> int:
        return self.shortlist if self.shortlist is not None else DEFAULT_SHORTLIST

    @model_validator(mode="after")
    def _some_option(self) -> Self:
        if not self.options and not self.from_profile:
            raise ValueError("the model layer names at least one option, or catalogue: profile")
        if (self.shortlist is not None or self.leave_out) and not self.from_profile:
            raise ValueError("shortlist and leave_out go with catalogue: profile")
        return self


def round_minimum(minibatch: int, validation: int) -> int:
    """The least allowance of a round that can propose anything (design note 102): the seed
    on its validation tasks, then one whole iteration, which reserves the parent's and the
    child's minibatches and the child's validation."""
    return 2 * validation + 2 * minibatch


# Design note 138 §4: "try a couple of times and if not move on" (24 Oct 2026).
DEFAULT_ATTEMPTS = 3
DEFAULT_ENVIRONMENT_ATTEMPTS = 2
MAX_ATTEMPTS = 5
# Design note 138 §4: the train tasks a phase's start is diagnosed on.
DEFAULT_DIAGNOSE = 10


class RoundLayerSpec(Value):
    """A learning round per step: its episodes, the train minibatch each iteration reflects on,
    and the validation tasks it selects on. One iteration costs `2 x minibatch` episodes plus
    the validation subset, so small rounds keep both small."""

    budget: int = Field(default=10, ge=1)
    minibatch: int = Field(default=2, ge=1)
    validation_limit: int = Field(default=1, ge=1)
    # Design note 131: what the round searches, in order (a prompt round: modules and learner
    # sections; a harness round: settings and bundle); omitted when unset, so a spec without
    # it keeps its digest and its rounds search what they did before.
    components: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)
    # Design note 132 §9: where the round's validation tasks come from: the validation split
    # (note 023), or train tasks the round's minibatches then leave out, so a round never
    # selects on the panel's tasks. Omitted when default.
    validation: Literal["validation", "train"] = Field(
        default="validation", exclude_if=lambda value: value == "validation"
    )
    # Design note 138 §4: the attempts a phase of this layer makes under the phased schedule;
    # omitted at the default, so specs without it keep their digests.
    attempts: int = Field(
        default=DEFAULT_ATTEMPTS, ge=1, le=MAX_ATTEMPTS, exclude_if=lambda v: v == DEFAULT_ATTEMPTS
    )

    @model_validator(mode="after")
    def _proposes(self) -> Self:
        least = round_minimum(self.minibatch, self.validation_limit)
        if self.budget < least:
            raise ValueError(
                f"a round of {self.budget} episodes cannot propose anything: it needs at least "
                f"{least} (design note 102)"
            )
        return self


# Design note 131: the components a context round may search, and the orders a harness round
# may search its settings and its code in.
PROMPT_COMPONENTS: tuple[str, ...] = (*MODULES, *LEARNER_SECTIONS)
HARNESS_ORDERS: tuple[tuple[str, ...], ...] = (
    ("settings",),
    ("settings", "bundle"),
    ("bundle", "settings"),
)


class EnvironmentLayerSpec(Value):
    """A search per step over `targets` train tasks (a seeded draw), each with `rollouts`
    rollouts and `designs` designer calls and `k` rollouts per evaluation; then a GEPA round of
    `budget` episodes on the curriculum it found."""

    targets: int = Field(default=2, ge=1)
    rollouts: int = Field(default=3, ge=1)
    designs: int = Field(default=1, ge=0)
    k: int = Field(default=2, ge=1)
    budget: int = Field(default=10, ge=1)
    minibatch: int = Field(default=2, ge=1)
    validation_limit: int = Field(default=1, ge=1)
    search: Literal["designer", "abmcts"] = "designer"
    # Design note 132 §9: as a prompt round's; omitted when default.
    validation: Literal["validation", "train"] = Field(
        default="validation", exclude_if=lambda value: value == "validation"
    )
    # Design note 131: the band the search keeps variants in (none: note 027's), omitted
    # when unset.
    band: tuple[float, float] | None = Field(default=None, exclude_if=lambda value: value is None)
    # Design note 138 §4: an environment phase's attempts; omitted at the default.
    attempts: int = Field(
        default=DEFAULT_ENVIRONMENT_ATTEMPTS,
        ge=1,
        le=MAX_ATTEMPTS,
        exclude_if=lambda v: v == DEFAULT_ENVIRONMENT_ATTEMPTS,
    )

    @property
    def kept_band(self) -> tuple[float, float]:
        return self.band if self.band is not None else BAND

    @model_validator(mode="after")
    def _proposes(self) -> Self:
        if self.band is not None and not 0 <= self.band[0] < self.band[1] <= 1:
            raise ValueError("a band is two pass rates with 0 <= low < high <= 1")
        least = round_minimum(self.minibatch, self.validation_limit)
        if self.budget < least:
            raise ValueError(
                f"a round of {self.budget} episodes cannot propose anything: it needs at least "
                f"{least} (design note 102)"
            )
        return self


class LayerSpecs(Value):
    model: ModelLayerSpec | None = None
    prompt: RoundLayerSpec | None = None
    harness: RoundLayerSpec | None = None
    environment: EnvironmentLayerSpec | None = None

    def chosen(self) -> tuple[LabLayer, ...]:
        return tuple(layer for layer in LAB_LAYERS if getattr(self, layer) is not None)

    @model_validator(mode="after")
    def _components(self) -> Self:
        """B131.1: a prompt round names modules and learner sections, each once; a harness
        round searches settings, alone or with its code, in either order."""
        if self.prompt is not None and self.prompt.components:
            named = self.prompt.components
            unknown = [c for c in named if c not in PROMPT_COMPONENTS]
            if unknown or len(set(named)) != len(named):
                raise ValueError(
                    "prompt components are distinct modules or learner sections ("
                    + ", ".join(PROMPT_COMPONENTS)
                    + ")"
                )
        if (
            self.harness is not None
            and self.harness.components
            and self.harness.components not in HARNESS_ORDERS
        ):
            raise ValueError(
                "harness components are [settings], [settings, bundle] or [bundle, settings]"
            )
        return self


class CostPolicy(Value):
    max_increase: float = Field(default=0.25, ge=0)


# Design note 139 §2a: the layers whose interventions a self-hosted profile reads on time to
# successful resolution (25 Oct 2026: models and harness).
RESOLUTION_LAYERS: tuple[LabLayer, ...] = ("model", "harness")


class EfficiencyPolicy(Value):
    margin: float = Field(default=0.05, ge=0, le=1)
    min_saving: float = Field(default=0.2, gt=0, le=1)
    # Design note 138 §2a: the route needs P(gain > -margin) at least this (none: the gain
    # itself at least -margin, note 098's rule); omitted when unset, so specs keep digests.
    confidence: float | None = Field(default=None, gt=0.5, lt=1, exclude_if=lambda v: v is None)
    # Design note 139 §2a: on an unpriced comparison, what the route's saving is read on for
    # `layers`: seconds an episode (note 098), or time to successful resolution (the arm's
    # seconds over its passed episodes). Both omitted at their defaults, so specs keep digests.
    cost: Literal["episode", "resolution"] = Field(
        default="episode", exclude_if=lambda v: v == "episode"
    )
    layers: tuple[LabLayer, ...] = Field(
        default=RESOLUTION_LAYERS, exclude_if=lambda v: v == RESOLUTION_LAYERS
    )
    # B139.21: for `layers` read on time to successful resolution, "as good" is a tie, the gain
    # within `margin`, whatever `confidence` (the tie-breaker of note 139 §2a); omitted when
    # off, so older specs and records keep their meaning.
    tie: bool = Field(default=False, exclude_if=lambda v: not v)

    def resolution(self, layer: str | None) -> bool:
        """Whether a `layer` candidate's saving is read on time to successful resolution."""
        return self.cost == "resolution" and layer in self.layers


class CarryPolicy(Value):
    """Design note 131 §7: what a chained iteration takes from the one before it. A piece is
    carried when its frontier gain, discounted by the measured optimism (or `optimism` without
    a sealed measurement), reaches `min_gain`; layers' priors widen by `widen`."""

    optimism: float = Field(default=0.5, ge=0, le=1)
    min_gain: float = Field(default=0.05, ge=0)
    widen: float = Field(default=0.05, ge=0)


class LabPolicy(Value):
    model_config = ConfigDict(
        frozen=True, extra="forbid", validate_by_name=True, serialize_by_alias=True
    )

    min_gain: float = Field(default=0.05, gt=0, le=1)
    promote_probability: float = Field(default=0.8, gt=0.5, lt=1)
    stop_probability: float = Field(default=0.25, ge=0, lt=1)
    patience: int = Field(default=2, ge=1)
    max_steps: int = Field(default=4, ge=1)
    cost: CostPolicy = CostPolicy()
    efficiency: EfficiencyPolicy = EfficiencyPolicy()
    # The normal prior on a layer's next-step gain, and how much steps vary beyond panel noise.
    prior_sd: float = Field(default=0.10, gt=0)
    step_sd: float = Field(default=0.05, ge=0)
    # Design note 131: `frontier` adopts only the largest outward move on the Pareto frontier
    # of pass rate against cost; `stepwise` is note 098's rule. Both omitted when default, so
    # specs without them keep their digests.
    adoption: Literal["stepwise", "frontier"] = Field(
        default="stepwise", exclude_if=lambda value: value == "stepwise"
    )
    carry: CarryPolicy = Field(
        default_factory=CarryPolicy, exclude_if=lambda value: value == CarryPolicy()
    )
    # Design note 137: confirm a quality promotion on fresh customers, and stop a candidate's
    # panel once it can no longer be adopted; both omitted when false, so specs without them
    # keep their digests.
    confirm: bool = Field(default=False, exclude_if=lambda value: not value)
    curtail: bool = Field(default=False, exclude_if=lambda value: not value)
    # Design note 138: one phase per learning loop instead of the Thompson draw, and the train
    # tasks a generating phase's start is diagnosed on; both omitted at their defaults.
    schedule: Schedule = Field(default="thompson", exclude_if=lambda value: value == "thompson")
    diagnose: int = Field(
        default=DEFAULT_DIAGNOSE, ge=1, le=40, exclude_if=lambda v: v == DEFAULT_DIAGNOSE
    )
    # Design note 139 §3: two or more positive branches of a loop are combined and validated
    # together (false: the best is confirmed alone); `validate` in a spec, named apart here
    # because pydantic's models own `validate`; omitted when false.
    validate_together: bool = Field(
        default=False, alias="validate", exclude_if=lambda value: not value
    )


class Priors(Value):
    """Costs assumed before the run has measured any (dollars and tokens); M2b's estimate."""

    episode_usd: float = Field(default=0.10, gt=0)
    episode_tokens: int = Field(default=150_000, ge=1)
    round_usd: float = Field(default=0.05, ge=0)
    round_tokens: int = Field(default=40_000, ge=0)
    search_usd: float = Field(default=0.05, ge=0)


class ScreenSpec(Value):
    """Design note 141 §2: how many variants a settings or playbook attempt proposes for the
    replay screen, and how often each arm is asked at a point."""

    variants: int = Field(default=3, ge=1, le=5)
    # Design note 143 §4: an intervention's screen asks ten times per arm; up to twenty.
    asks: int = Field(default=3, ge=1, le=20)
    # Design note 154 §4: ask in rounds of five and stop by the sequential test (`asks` is
    # then not read).
    sequential: bool = False
    # Design note 156 §3: a positive step is replayed on the visits it targets, this many times
    # with the change and as many without, and adopted when its visits pass more often; none:
    # adopted on the screen, as before. Omitted when none, so specs keep their digests.
    # Design note 157 §1 (B157.1): up to twenty, the sign test's `k`.
    visit_replays: int = Field(default=0, ge=0, le=20, exclude_if=lambda v: v == 0)


class PinnedSpec(Value):
    """Design note 159 §6 (B159.1): the pinned set: how often each task an agent's survey passed
    is played at the start, the least passes that pin it, each pinned task's replays a side
    beside a change's held-out tasks, and how far the set's pass rate may fall with the change
    below the arm without it."""

    plays: int = Field(default=4, ge=2, le=6)
    least: int = Field(default=3, ge=2)
    replays: int = Field(default=2, ge=1, le=6)
    margin: float = Field(default=0.15, ge=0, le=0.5)

    @model_validator(mode="after")
    def _least_fits(self) -> Self:
        if self.least > self.plays:
            raise _field_error("least", "a task cannot pass more plays than it is played")
        return self


class ClassSpec(Value):
    """Design note 158 §1 to §4, §8 (B158.1, B158.2): learning loops that each learn one failure
    class of one agent: the agents surveyed, in the order loops take them; the survey's size an
    agent; a class's least distinct tasks and its most learning tasks; each held-out task's
    replays a side and the least pairs pooled; the canaries and their replays a side; and
    whether the run only plays the survey, or copies a named run's."""

    agents: tuple[str, ...] = Field(min_length=1, max_length=4)
    survey: int = Field(default=24, ge=4, le=60)
    least: int = Field(default=5, ge=4, le=12)
    learning: int = Field(default=3, ge=1, le=5)
    replays: int = Field(default=6, ge=2, le=20)
    pairs: int = Field(default=18, ge=1, le=60)
    canaries: int = Field(default=2, ge=0, le=4)
    canary_replays: int = Field(default=4, ge=2, le=10)
    survey_only: bool = Field(default=False, exclude_if=lambda v: not v)
    survey_from: str | None = Field(default=None, min_length=1, exclude_if=lambda v: v is None)
    # Design note 159 §6: the pinned set, which replaces the canary tasks' replays; and a run
    # whose class and proposed change the loop measures again instead of asking its learners
    # (B159.16). Both omitted when unset.
    pinned: PinnedSpec | None = Field(default=None, exclude_if=lambda v: v is None)
    change_from: str | None = Field(default=None, min_length=1, exclude_if=lambda v: v is None)

    @field_validator("agents")
    @classmethod
    def _once(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("classes names each agent once")
        return value

    @model_validator(mode="after")
    def _pinned_replaces_canaries(self) -> Self:
        """B159.1: a pinned set is replayed in the canary tasks' place."""
        if self.pinned is not None and "canary_replays" in self.model_fields_set:
            raise _field_error(
                "canary_replays", "a pinned set is replayed in the canary tasks' place"
            )
        return self


def _lab_caps() -> AgentCaps:
    """The lab agent decides from what is in hand and may read; it does not diagnose."""
    return AgentCaps(iterations=6)


class LabAgentSpec(Value):
    """Design note 159, "How steps 4 and 5 are built" (B159.80): the lab agent chooses a
    loop's moves: the most learning loops one experiment run may take, how often the lab
    agent may start again within the experiment, the most moves one loop may take before its
    `run_loop`, and the lab agent's caps (six iterations unless written)."""

    max_loops: int = Field(default=3, ge=1, le=6)
    max_experiment_runs: int = Field(default=3, ge=1, le=6)
    moves: int = Field(default=12, ge=4, le=30)
    caps: AgentCaps = Field(default_factory=_lab_caps)

    @property
    def loops(self) -> int:
        """The most loops the chain has: `max_loops x max_experiment_runs`."""
        return self.max_loops * self.max_experiment_runs


class EarlySpec(Value):
    """Design note 162 §3 (B162.1): when a loop's own measurements call for a check at once:
    at least `lost` held-out pairs went against the change, the changed arm handed at least
    `handed` more held-out cases to a person, or (`stacked`) the agent already has an
    unchecked adoption. A dip of the pinned set always calls for one."""

    lost: int = Field(default=2, ge=1)
    handed: int = Field(default=3, ge=1)
    stacked: bool = False


class CheckSpec(Value):
    """Design note 162 (B162.1): the check of the processes once an experiment run: `plays`
    plays of the configuration in effect against the spec's `reference_plays`, and the early
    check's signals."""

    plays: int = Field(default=5, ge=3, le=10)
    early: EarlySpec = EarlySpec()
    # B162.27: every play in one batch; omitted when unset, so an earlier spec keeps its digest.
    at_once: bool = Field(default=False, exclude_if=lambda v: not v)


class HarnessCheckpoint(Value):
    """Design note 169, part 8 (B169.14): a start that continues the configuration in effect
    at the end of an earlier experiment, accepted only when its adoptions are verified."""

    checkpoint: str = Field(min_length=1)


class ConfirmSpec(Value):
    """Design note 170 (B170.9, B170.19): one registered confirmation an experiment run, of
    the configuration in effect at its end against its start, on fresh held-out groups: at
    most `groups` of them, `plays` replicates a group, designed for a change that wins
    `effect` of untied groups, each required slice's `tolerance`, and the membership's
    clauses (none: every fresh held-out group of the agents with an adoption in effect)."""

    groups: int = Field(default=12, ge=5, le=24)
    plays: int = Field(default=1, ge=1, le=3)
    effect: float = Field(default=0.8, gt=0.5, lt=1.0)
    tolerance: float = Field(default=0.10, ge=0.0, le=0.5)
    predicate: tuple[Clause, ...] = ()


class HarnessSpec(Value):
    """Design note 159, "How step 3 is built" (B159.50): learning loops driven by the harness:
    the agents that may be changed, each seated alone at a store; the survey's size an agent;
    the pinned set; a trial's size; a class's held-out measurement; and the caps of the
    diagnostic, the performance and the tracker agent. With `lab` (steps 4 and 5, B159.80)
    the lab agent chooses each loop's moves; without it they are made in step 3's fixed
    order. Omitted when unset, so a step 3 spec keeps its digest."""

    agents: tuple[str, ...] = Field(min_length=1, max_length=4)
    survey: int = Field(default=24, ge=4, le=60)
    pinned: PinnedSpec = PinnedSpec()
    trial: TrialSpec = TrialSpec()
    held_out: HeldOutSpec = HeldOutSpec()
    diagnostic: AgentCaps = AgentCaps()
    performance: AgentCaps = AgentCaps()
    tracker: AgentCaps = AgentCaps()
    lab: LabAgentSpec | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 162: with `check`, no run of the processes after an adoption: one end check
    # an experiment run, and an early check on a signal. Omitted when unset, so a spec of
    # before the note keeps its digest and its run after every adoption (B162.20).
    check: CheckSpec | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 165: with `ahead`, the arm without the change of a loop's trial and of its
    # held-out replays starts playing when the plan is asked for, and the trial and the gate
    # play the changed arm alone. Omitted when unset, so a spec of before the note keeps its
    # digest and plays both arms in every replay (B165.6, B165.8).
    ahead: bool = Field(default=False, exclude_if=lambda v: not v)
    # Design note 166: with `screen`, a change set can be asked at recorded decisions before
    # it is played (the move `screen`), a measurement's arm without the change is read from
    # the record when it holds it, and a held-out reading counts one pair a task. Omitted
    # when unset, so a spec of before the note keeps its digest, its moves and its gate
    # (B166.9).
    screen: ScreenSizes | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 167: with `evidence`, the protocol's version, the record is read as four
    # records of evidence: a plan is continued only when its symptom is in the agent's
    # current observations, a continued plan plays nothing without an ask, and a later
    # observe is recorded as a batch of its own. Omitted when unset, so a spec of before the
    # note keeps its digest, its moves and its rules (B167.9).
    evidence: Literal[1, 2] | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 169, part 8 (B169.14): under version 2 the experiment names its start, a
    # fresh research baseline (`baseline`) or the configuration in effect at the end of a
    # verified experiment (`{checkpoint: <experiment>}`). Omitted when unset, so a spec of
    # before the note keeps its digest.
    start: Literal["baseline"] | HarnessCheckpoint | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # Design note 170 (B170.9): with `confirm`, an experiment run that ends with an adoption
    # in effect registers and plays one confirmation on fresh held-out groups. Omitted when
    # unset, so a spec of before the note keeps its digest.
    confirm: ConfirmSpec | None = Field(default=None, exclude_if=lambda v: v is None)

    @field_validator("agents")
    @classmethod
    def _once(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("harness names each agent once")
        return value


class LabSpec(Value):
    """`constitution/experiments/<name>.yaml` with `kind: layers`."""

    version: Literal[0]
    kind: Literal["layers"]
    # Design note 143: a spec over the environment's processes names no agent and no
    # departments (its stores are the environment's); empty then.
    agent: str = ""
    departments: tuple[str, ...] = ()
    seeds: tuple[int, ...] = Field(min_length=1)
    budget: LabBudget
    panel: PanelSpec = PanelSpec()
    layers: LayerSpecs
    policy: LabPolicy = LabPolicy()
    priors: Priors = Priors()
    measure: bool = True
    # Design note 123 (plan decision 27): the profile the file names and its arms resolved by
    # model and reasoning level (`habitat_core.model_arms`); omitted when unset, so a spec
    # built in code keeps its digest.
    profile: str | None = Field(default=None, exclude_if=lambda v: v is None)
    arms: tuple[ResolvedArm, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 131 §7: the seeds are iterations, each learning from the one before it;
    # omitted when false, so specs without it keep their digests.
    chain: bool = Field(default=False, exclude_if=lambda v: not v)
    # Design note 154 §2 (B154.3): how often each run of the processes a loop's pages read is
    # played (the first play decides); one: as before.
    # Design note 156, amendment of 7 Dec 2026 (B156.22): up to ten for a spec that only plays
    # the checkpoint, five for every other.
    plays: int = Field(default=1, ge=1, le=10, exclude_if=lambda v: v == 1)
    # Design note 134: the baseline its submission generates and measures before its runs;
    # omitted when unset.
    baseline: ExperimentBaseline | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 133: the departments' teams play every episode, `agent` being the role
    # whose artefacts the layers learn; omitted when false.
    team: bool = Field(default=False, exclude_if=lambda v: not v)
    # Design note 139 §1: under the phased schedule, the layer of each learning loop in order
    # (a layer may repeat); none runs the layers the spec configures in the order model,
    # prompt, harness, environment. Omitted when unset.
    loops: tuple[LabLayer, ...] | None = Field(
        default=None, min_length=1, exclude_if=lambda v: v is None
    )
    # Design note 142: the lab runner model every learner and the designer call, one of the
    # profile's `lab_runners` (none: the profile's own `reflect.*` and `design.*` routes).
    # Omitted when unset, so specs keep their digests.
    lab_runner: str | None = Field(default=None, min_length=1, exclude_if=lambda v: v is None)
    # Design note 141 §2: the replay screen before an attempt's panel (none: on, at its
    # defaults; false: off until it is reworked). Omitted when unset.
    screen: ScreenSpec | Literal[False] | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 143: the environment's processes as the subject (every scenario run once, a
    # learning loop per agent), and the checkpoint on the evaluation layout every fourth loop
    # (none: on; false: off). Both omitted when unset, so specs keep their digests.
    subject: Literal["scenarios"] | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 144 §6 (B144.19): `final` plays the evaluation layout once, after the chain
    # stops, instead of every fourth loop.
    # Design note 156, amendment of 7 Dec 2026 (B156.23): `only` plays the evaluation layout
    # `plays` times with the start's configuration, side by side, and nothing else.
    checkpoint: bool | Literal["final", "only"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # Design note 156, amendment of 7 Dec 2026 (B156.25): the run a spec starts from, instead
    # of its chain and baseline condition. Omitted when unset, so specs keep their digests.
    start: str | None = Field(default=None, min_length=1, exclude_if=lambda v: v is None)
    # Design note 156 §1: visits the experiment holds out of reach (`scenario/store`), each
    # with its reason in words: their failures are not ranked and no point of them is
    # screened; the tallies still count them. Omitted when empty, so specs keep their digests.
    out_of_reach: dict[str, str] = Field(default_factory=dict[str, str], exclude_if=lambda v: not v)
    # Design note 157 §3 (B157.2, B157.10): the experiment's start played this many times in
    # all, the missing plays at once, before its first loop ranks: the reference each run after
    # an adoption is checked against. Omitted when unset, so specs keep their digests.
    reference_plays: int | None = Field(default=None, ge=2, le=10, exclude_if=lambda v: v is None)
    # Design note 157 §3 (B157.12): the run whose starting checkpoint and plays the experiment
    # copies as its own instead of playing one. Omitted when unset.
    starting_checkpoint: str | None = Field(
        default=None, min_length=1, exclude_if=lambda v: v is None
    )
    # Design note 158 (B158.1): each learning loop learns one failure class of one agent, from a
    # survey of its train tasks, measured on held-out tasks; omitted when unset.
    classes: ClassSpec | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 158 §8 (B158.3, B158.11): the run whose reference plays of the same start
    # the experiment copies instead of playing them. Omitted when unset.
    reference_from: str | None = Field(default=None, min_length=1, exclude_if=lambda v: v is None)
    # Design note 159, step 3 (B159.50): each learning loop is the harness's: its agents
    # diagnose, plan, write a change set and remember, in control's fixed order of moves;
    # omitted when unset, so specs keep their digests.
    harness: HarnessSpec | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 173, experiment C (B173.9): one change's context package and setting played
    # alone, together and not at all on the agent's learning tasks; omitted when unset, so
    # specs keep their digests.
    mechanism: MechanismSpec | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="before")
    @classmethod
    def _seeds_from_the_ceilings(cls, data: object) -> object:
        """B159.80: a spec with `harness.lab` may leave `seeds` out: the chain then has
        `max_loops x max_experiment_runs` loops, seeds 0 onwards. What it wrote is checked
        once the spec is read (`_harness_fits`)."""
        if not isinstance(data, Mapping):
            return data
        given = cast(Mapping[str, object], data)
        harness = given.get("harness")
        lab = (
            cast(Mapping[str, object], harness).get("lab") if isinstance(harness, Mapping) else None
        )
        if lab is None or "seeds" in given:
            return given
        try:
            loops = LabAgentSpec.model_validate(lab).loops
        except ValidationError:
            # The field's own refusal names it; one seed lets the spec be read that far.
            loops = 1
        return {**given, "seeds": tuple(range(loops))}

    @model_validator(mode="after")
    def _mechanism_fits(self) -> Self:
        """B173.9: C over the processes from a named start, one seed, alone: no harness, no
        classes and no checkpoint."""
        if self.mechanism is None:
            return self
        if self.subject != "scenarios":
            raise _field_error("subject", "a mechanism only for a spec over the scenarios")
        if self.start is None:
            raise _field_error("start", "a mechanism names the run it starts from")
        if self.harness is not None or self.classes is not None:
            raise _field_error("mechanism", "a mechanism names no harness and no classes")
        if self.checkpoint is not None or len(self.seeds) != 1 or self.chain:
            raise _field_error("mechanism", "a mechanism is one unchained seed with no checkpoint")
        return self

    @model_validator(mode="after")
    def _harness_fits(self) -> Self:
        """B159.50: a harness only for a chained spec over the processes that names a lab
        runner model, without `classes` and without a models layer (a diagnosis whose lever
        is the model has no surface in step 3)."""
        if self.harness is None:
            return self
        if self.classes is not None:
            raise _field_error("classes", "a spec names `harness` or `classes`, not both")
        if self.subject != "scenarios":
            raise _field_error("subject", "a harness only for a spec over the scenarios")
        if not self.chain:
            raise _field_error("chain", "a harness only for a chained spec")
        if self.lab_runner is None:
            raise _field_error("lab_runner", "a harness names the lab runner model of its agents")
        if self.layers.model is not None:
            raise _field_error(
                "harness", "a harness loop names no models layer (design note 159, step 3)"
            )
        lab = self.harness.lab
        if lab is not None and len(self.seeds) != lab.loops:
            # B159.80: a spec that writes its seeds writes one a loop the ceilings allow.
            raise _field_error(
                "seeds",
                f"{len(self.seeds)} seeds, and `harness.lab` allows max_loops x "
                f"max_experiment_runs = {lab.loops} loops: write that many, or leave seeds out",
            )
        return self

    @model_validator(mode="after")
    def _classes_fit(self) -> Self:
        """B158.1: classes only for a chained spec over the processes, without a models layer."""
        if self.classes is None:
            return self
        if self.subject != "scenarios" or not self.chain:
            raise _field_error("classes", "classes only for a chained spec over the scenarios")
        if self.layers.model is not None:
            raise _field_error(
                "classes", "a class loop names no models layer (design note 158, not in it)"
            )
        if self.classes.change_from and len(self.seeds) != 1:
            # Design note 159 §6 (B159.2): one recorded change is measured again in one loop.
            raise _field_error("change_from", "a recorded change is measured in one loop: one seed")
        return self

    @field_validator("out_of_reach")
    @classmethod
    def _visits_named(cls, value: dict[str, str]) -> dict[str, str]:
        for visit, reason in value.items():
            scenario, _, store = visit.partition("/")
            if not scenario or not store or "/" in store:
                raise ValueError(f"out_of_reach names visits as scenario/store, not {visit!r}")
            if not reason.strip():
                raise ValueError(f"out_of_reach gives {visit!r} no reason")
        return value

    @property
    def visit_replays(self) -> int:
        """Design note 156 §3: how often a positive step is replayed on each visit it
        targets, in each arm (none: adopted on its screen)."""
        screen = self.screening()
        return screen.visit_replays if screen is not None else 0

    @property
    def scenarios(self) -> bool:
        """Design note 143: whether the experiment's subject is the environment's processes."""
        return self.subject == "scenarios"

    @property
    def checkpoint_on(self) -> bool:
        """B143.18: a scenarios experiment's checkpoint every fourth loop, on unless the spec
        turns it off or (design note 144) plays it once at the end, or (note 156, amendment of
        7 Dec 2026) plays only it."""
        return self.scenarios and self.checkpoint not in (False, "final", "only")

    @property
    def checkpoint_only(self) -> bool:
        """B156.23: the run plays the evaluation layout `plays` times and nothing else."""
        return self.scenarios and self.checkpoint == "only"

    @property
    def checkpoint_final(self) -> bool:
        """B144.19: the checkpoint plays once, after the chain stops."""
        return self.scenarios and self.checkpoint == "final"

    def screening(self) -> ScreenSpec | None:
        """The screen a phased loop runs, or none when the spec turns it off."""
        return None if self.screen is False else (self.screen or ScreenSpec())

    def panel_seed(self, seed: int) -> int:
        """The seed a run's panel is drawn with: a chain plays one panel throughout."""
        return self.seeds[0] if self.chain else seed

    def previous_seed(self, seed: int) -> int | None:
        """The iteration a chained run learns from; none for the first, or without a chain."""
        if not self.chain or seed not in self.seeds:
            return None
        index = self.seeds.index(seed)
        return self.seeds[index - 1] if index > 0 else None

    @model_validator(mode="after")
    def _reference_fits(self) -> Self:
        """B157.2: reference plays only for a spec over the environment's processes."""
        if self.reference_plays is not None and self.subject != "scenarios":
            raise _field_error(
                "reference_plays", "reference plays only for a spec whose subject is scenarios"
            )
        return self

    @model_validator(mode="after")
    def _screen_fits(self) -> Self:
        """B166.9: a screen only beside a check of the processes, and never beside the arm
        played ahead: under the screen that arm is read from the record."""
        harness = self.harness
        if harness is None or harness.screen is None:
            return self
        if harness.check is None:
            raise _field_error(
                "screen", "harness.screen needs harness.check: a gain is verified by a check"
            )
        if harness.ahead:
            raise _field_error(
                "ahead",
                "harness.screen and harness.ahead: under the screen the arm without the change "
                "is read from the record, and nothing is played ahead",
            )
        return self

    @model_validator(mode="after")
    def _evidence_fits(self) -> Self:
        """B167.9: the evidence protocol only where the lab agent chooses its moves and
        decides: it changes what `continue_plan` and `observe` do for it."""
        harness = self.harness
        if harness is None or harness.evidence is None:
            return self
        if harness.screen is None:
            raise _field_error(
                "evidence", "harness.evidence needs harness.screen: the lab agent decides"
            )
        if harness.lab is None:
            raise _field_error(
                "evidence", "harness.evidence needs harness.lab: the lab agent chooses moves"
            )
        if harness.evidence >= 2 and harness.start is None:
            # B169.14: a new experiment chooses between a fresh baseline and a checkpoint.
            raise _field_error(
                "evidence",
                "harness.evidence 2 needs harness.start: baseline, or a checkpoint's experiment",
            )
        return self

    @model_validator(mode="after")
    def _confirm_fits(self) -> Self:
        """B170.9, B170.2: a confirmation only under version 2 of the protocol and beside a
        check, and its membership only by clauses that cannot select on the outcome."""
        harness = self.harness
        if harness is None or harness.confirm is None:
            return self
        if (harness.evidence or 0) < 2:
            raise _field_error(
                "confirm",
                "harness.confirm needs harness.evidence 2: the register says which held-out "
                "groups are fresh",
            )
        if harness.check is None:
            raise _field_error(
                "confirm", "harness.confirm needs harness.check: a claim needs a covering check"
            )
        if harness.confirm.predicate:
            refused = predicate_problems(Predicate(clauses=harness.confirm.predicate))
            if refused:
                raise _field_error("confirm", "; ".join(refused))
        return self

    @model_validator(mode="after")
    def _check_reads(self) -> Self:
        """B162.1: a check that can read no visit broken is refused, naming both fields and
        the fewest reference plays that can."""
        check = self.harness.check if self.harness is not None else None
        if check is None:
            return self
        if self.reference_plays is None:
            raise _field_error(
                "reference_plays",
                "harness.check reads its plays against reference plays: write reference_plays "
                "(10 unless the spec has a reason)",
            )
        if not can_read_broken(self.reference_plays, self.reference_plays, check.plays):
            least = smallest_reference(check.plays)
            raise _field_error(
                "reference_plays",
                f"harness.check.plays {check.plays} against reference_plays "
                f"{self.reference_plays} can read no visit broken: reference_plays of at "
                f"least {least} can",
            )
        return self

    @model_validator(mode="after")
    def _plays_fit(self) -> Self:
        """B156.22: more than five plays only for a spec that only plays the checkpoint."""
        if self.plays > 5 and self.checkpoint != "only":
            raise _field_error(
                "plays", "more than five plays only for a spec whose checkpoint is `only`"
            )
        return self

    @model_validator(mode="after")
    def _some_layer(self) -> Self:
        if not self.layers.chosen():
            raise ValueError("a layer experiment names at least one layer")
        return self

    @model_validator(mode="after")
    def _subject_fits(self) -> Self:
        """B143.1: a spec over the scenarios names no agent and no team (its loops choose the
        agent); any other names an agent and at least one department."""
        if self.scenarios:
            if self.agent:
                raise _field_error(
                    "agent", "a spec over the scenarios names no agent: each loop takes one"
                )
            if self.team:
                raise _field_error(
                    "team",
                    "a spec over the scenarios plays every store as the constitution "
                    "lays it out: it names no team",
                )
            return self
        if not self.agent:
            raise _field_error("agent", "a layer experiment names the agent it learns")
        if not self.departments:
            raise _field_error("departments", "a layer experiment names at least one department")
        if self.checkpoint is not None:
            raise _field_error("checkpoint", "only a spec over the scenarios has a checkpoint")
        return self

    @model_validator(mode="after")
    def _loops_fit(self) -> Self:
        """B139.1: under the phased schedule, every listed loop's layer is configured, and
        there is one seed per loop."""
        if self.policy.schedule != "phases" or self.scenarios:
            return self
        chosen = self.layers.chosen()
        if self.loops is not None:
            missing = sorted({x for x in self.loops if x not in chosen})
            if missing:
                raise _field_error(
                    "loops",
                    f"the loops name {', '.join(missing)}, a layer the spec does not configure",
                )
        loops = loop_layers(self)
        if len(self.seeds) != len(loops):
            raise _field_error(
                "seeds",
                f"one seed per learning loop: {len(loops)} loops ({', '.join(loops)}) and "
                f"{len(self.seeds)} seeds",
            )
        return self


def _field_error(field: str, message: str) -> ValidationError:
    """A refusal that names its field (B139.1), for a check across fields."""
    return ValidationError.from_exception_data(
        "LabSpec",
        [
            InitErrorDetails(
                type=PydanticCustomError("invalid_experiment", "{message}", {"message": message}),
                loc=(field,),
                input=None,
            )
        ],
    )


def loop_layers(spec: LabSpec) -> tuple[LabLayer, ...]:
    """B139.6, B139.7: each learning loop's layer, in order: the spec's `loops`, else the layers
    it configures in the order model, prompt, harness, environment."""
    if spec.loops is not None:
        return spec.loops
    chosen = spec.layers.chosen()
    return tuple(layer for layer in PHASE_ORDER if layer in chosen)


class CampaignRun(Value):
    experiment: str
    seeds: tuple[int, ...] = Field(min_length=1)


# Design note 103 (decision 7): an experiment keeps 5% of its cap back by default.
DEFAULT_RESERVE_SHARE = 0.05


class CampaignBudget(Value):
    eur: float = Field(gt=0)
    usd_per_eur: float = Field(default=1.10, gt=0)
    # Design note 103: kept back for the overrun of admitted work (none: 5% of the cap).
    reserve_eur: float | None = Field(default=None, ge=0)

    @property
    def usd(self) -> float:
        return self.eur * self.usd_per_eur

    @property
    def reserve_share(self) -> float:
        return (
            self.reserve_eur / self.eur if self.reserve_eur is not None else DEFAULT_RESERVE_SHARE
        )


class CampaignSpec(Value):
    """`constitution/experiments/<name>.yaml` with `kind: campaign`: layer runs under one cap."""

    version: Literal[0]
    kind: Literal["campaign"]
    budget: CampaignBudget
    runs: tuple[CampaignRun, ...] = Field(min_length=1)


def _problems(error: ValidationError, file: str) -> Problems:
    return tuple(
        Problem(
            code="invalid_experiment",
            message=item["msg"],
            file=file,
            path=".".join(str(part) for part in item["loc"]) or None,
        )
        for item in error.errors(include_input=False, include_url=False)
    )


def load_lab_spec(data: object, file: str) -> LabSpec | Problems:
    try:
        return LabSpec.model_validate(data)
    except ValidationError as error:
        return _problems(error, file)


def load_campaign(data: object, file: str) -> CampaignSpec | Problems:
    try:
        return CampaignSpec.model_validate(data)
    except ValidationError as error:
        return _problems(error, file)


def lab_problems(
    spec: LabSpec,
    file: str,
    *,
    badges: Mapping[str, Collection[str]],
    options: Collection[str],
    priced: bool,
    validation: Mapping[str, Collection[str]],
    lab_runners: Collection[str] | None = None,
    seats: Mapping[str, str] | None = None,
) -> Problems:
    """What the workspace and profile refuse (B098.1): `badges` per agent, the profile's model
    options, whether every role the run uses has a price, validation tasks per department;
    design note 142 (B142.1): the profile's lab runners, when given; design note 174 (B174.1):
    with the environment's `seats` (agent to store), an agent a harness or classes spec names
    that does not serve a store alone."""

    def problem(message: str, path: str) -> Problem:
        return Problem(code="invalid_experiment", message=message, file=file, path=path)

    found: list[Problem] = []
    if spec.scenarios:
        # Design note 143: the loops choose their agents; the stores are the environment's.
        if seats is not None:
            found.extend(problem(m, path) for path, m in seating_problems(spec, seats))
    elif spec.agent not in badges:
        found.append(problem(f"no agent {spec.agent!r} in the workspace", "agent"))
    else:
        found.extend(
            problem(f"{spec.agent} has no badge for {d!r}", "departments")
            for d in spec.departments
            if d not in badges[spec.agent]
        )
        # Rounds train and select on every department the agent holds a badge for, so the
        # panel scores exactly those departments.
        extra = sorted(set(badges[spec.agent]) - set(spec.departments))
        if extra:
            found.append(
                problem(
                    f"{spec.agent} also holds badges for {', '.join(extra)}; a layer experiment "
                    "names every department of its agent, so its rounds and its panel agree",
                    "departments",
                )
            )
    if spec.budget.eur is not None and not priced:
        found.append(
            problem(
                "a budget in euros needs a price for every role the run uses; this profile "
                "has unpriced roles, so cap tokens instead",
                "budget.eur",
            )
        )
    if spec.layers.model is not None:
        found.extend(
            problem(f"the profile declares no model option {o!r}", "layers.model.options")
            for o in spec.layers.model.options
            if o not in options
        )
        found.extend(
            problem(f"the profile declares no model option {o!r}", "layers.model.leave_out")
            for o in spec.layers.model.leave_out
            if o not in options
        )
    if not spec.scenarios and not any(validation.get(d) for d in spec.departments):
        found.append(problem("the departments hold no validation task for a panel", "panel"))
    if (
        spec.lab_runner is not None
        and lab_runners is not None
        and spec.lab_runner not in lab_runners
    ):
        named = ", ".join(sorted(lab_runners)) or "none"
        found.append(
            problem(
                f"the profile declares no lab runner {spec.lab_runner!r} (it declares {named})",
                "lab_runner",
            )
        )
    return tuple(found)


def seating_problems(spec: LabSpec, seats: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    """B174.1: (path, message) for each agent a harness or classes spec names that the
    environment does not seat alone at a store: a harness changes one agent at a time."""
    named, path = (
        (spec.harness.agents, "harness.agents") if spec.harness is not None
        else (spec.classes.agents, "classes.agents") if spec.classes is not None
        else ((), "")
    )  # fmt: skip
    found: list[tuple[str, str]] = []
    for agent in named:
        store = seats.get(agent)
        if store is None:
            found.append((path, f"the environment seats {agent} at no store"))
            continue
        others = sorted(a for a, s in seats.items() if s == store and a != agent)
        if others:
            team = " and ".join((", ".join(others[:-1]), others[-1]) if len(others) > 1 else others)
            found.append(
                (path, f"{agent} serves {store} with {team}: a harness names only an agent "
                 "seated alone at a store (design notes 159 and 174)")
            )  # fmt: skip
    return tuple(found)


# --- The panel -------------------------------------------------------------------------------


def panel_items(
    validation: Mapping[str, Sequence[str]], spec: PanelSpec, departments: Sequence[str], seed: int
) -> tuple[PanelItem, ...]:
    """`spec.tasks` validation tasks of the departments but those it excludes, a seeded draw
    (all when fewer), each at seeds 0 to `repeats - 1`, in a fixed order."""
    pool = sorted(
        (d, t) for d in departments for t in validation.get(d, ()) if t not in spec.exclude
    )
    ranked = sorted(pool, key=lambda pair: uniform(seed, "panel", pair[0], pair[1]))
    chosen = sorted(ranked[: spec.tasks])
    return tuple(
        PanelItem(department=d, task_id=t, seed=s) for d, t in chosen for s in range(spec.repeats)
    )


def arm_stats(runs: Sequence[PanelRun]) -> ArmStats:
    graded = [r for r in runs if r.graded]
    passes = sum(r.passed for r in graded)
    priced = [r.spend_usd for r in runs]
    spend = sum(p for p in priced if p is not None) if all(p is not None for p in priced) else None
    if not runs:
        spend = None
    tokens = sum(r.tokens for r in runs)
    seconds = sum(r.seconds for r in runs)
    n = len(runs)
    team = [r.team_tokens for r in runs]
    return ArmStats(
        episodes=n,
        passes=passes,
        rate=passes / len(graded) if graded else 0.0,
        spend_usd=round(spend, 6) if spend is not None else None,
        tokens=tokens,
        seconds=round(seconds, 3),
        usd_per_episode=round(spend / n, 6) if spend is not None and n else None,
        usd_per_resolved=round(spend / passes, 6) if spend is not None and passes else None,
        tokens_per_episode=tokens / n if n else None,
        seconds_per_episode=seconds / n if n else None,
        team_tokens_per_episode=(
            sum(t for t in team if t is not None) / n
            if n and all(t is not None for t in team)
            else None
        ),
    )


def pair(candidate: Sequence[PanelRun], incumbent: Sequence[PanelRun]) -> Paired:
    """Paired by panel item: the gain, its standard error (at least 0.5/sqrt(n), so a panel
    with no discordant pair is not certain), P(gain > 0) and a 95% normal interval."""
    mine = {r.item: r for r in candidate if r.graded}
    theirs = {r.item: r for r in incumbent if r.graded}
    shared = sorted(mine.keys() & theirs.keys(), key=lambda i: (i.department, i.task_id, i.seed))
    diffs = [float(mine[i].passed) - float(theirs[i].passed) for i in shared]
    n = len(diffs)
    gain = statistics.fmean(diffs) if diffs else 0.0
    spread = statistics.stdev(diffs) / math.sqrt(n) if n > 1 else 1.0
    se = max(spread, 0.5 / math.sqrt(n)) if n else 1.0
    p_better = _NORMAL.cdf(gain / se)
    return Paired(
        n=n,
        candidate=arm_stats([mine[i] for i in shared]),
        incumbent=arm_stats([theirs[i] for i in shared]),
        gain=gain,
        se=se,
        p_better=p_better,
        low=max(-1.0, gain - 1.96 * se),
        high=min(1.0, gain + 1.96 * se),
    )


# --- The decision on a step ------------------------------------------------------------------


class StepDecision(Value):
    outcome: StepOutcome
    reasons: tuple[str, ...]


def _pct(value: float) -> str:
    return f"{value * 100:+.0f} pts"


def cost_ratio(candidate: float | None, incumbent: float | None) -> float | None:
    if candidate is None or incumbent is None or incumbent == 0:
        return None
    return candidate / incumbent


def unpriced(paired: Paired) -> bool:
    """Design note 131 §2: an arm without a price makes time to resolution the cost axis."""
    return paired.candidate.spend_usd is None or paired.incumbent.spend_usd is None


def _per_resolved_seconds(arm: ArmStats) -> float | None:
    return arm.seconds / arm.passes if arm.passes else None


def cost_ratios(paired: Paired) -> tuple[float | None, float | None, str]:
    """The cost per resolved task's and per episode's ratios, candidate to incumbent, and the
    axis's name: dollars on a priced comparison, seconds on an unpriced one (B131.5)."""
    if unpriced(paired):
        return (
            cost_ratio(
                _per_resolved_seconds(paired.candidate), _per_resolved_seconds(paired.incumbent)
            ),
            cost_ratio(paired.candidate.seconds_per_episode, paired.incumbent.seconds_per_episode),
            "seconds",
        )
    return (
        cost_ratio(paired.candidate.usd_per_resolved, paired.incumbent.usd_per_resolved),
        cost_ratio(paired.candidate.usd_per_episode, paired.incumbent.usd_per_episode),
        "cost",
    )


def saving_ratio(
    paired: Paired, policy: LabPolicy, layer: str | None = None
) -> tuple[float | None, str]:
    """The ratio the efficiency route reads, candidate to incumbent, and its name: the cost per
    episode (B098.5, seconds on an unpriced comparison, B131.5), or, for a model or harness
    candidate on an unpriced comparison under `efficiency.cost: resolution`, time to
    successful resolution (design note 139 §2a)."""
    cost, per_episode, axis = cost_ratios(paired)
    if axis == "seconds" and policy.efficiency.resolution(layer):
        return cost, "time to successful resolution"
    return per_episode, f"{axis} per episode"


def decide_step(paired: Paired | None, policy: LabPolicy, layer: str | None = None) -> StepDecision:
    """Promote, promote as cheaper at the same success, or not (B098.5); on an unpriced
    comparison the cost rules read seconds (B131.5), and a model or harness candidate's saving
    time to successful resolution under `efficiency.cost: resolution` (B139.17)."""
    if paired is None or paired.n == 0:
        return StepDecision(outcome="nothing_proposed", reasons=("no candidate to compare",))
    cost, _, axis = cost_ratios(paired)
    saving, saving_axis = saving_ratio(paired, policy, layer)
    gain = paired.gain
    said = (
        f"gain {_pct(gain)} on {paired.n} panel items "
        f"({paired.candidate.rate:.0%} against {paired.incumbent.rate:.0%}), "
        f"P(better) {paired.p_better:.2f}"
    )
    if cost is not None:
        cost_said = f"{axis} per resolved task x{cost:.2f}"
    elif axis == "seconds":
        cost_said = "no seconds per resolved task: an arm resolved nothing (unpriced)"
    else:
        cost_said = "no cost per resolved task: an arm resolved nothing"
    if gain >= policy.min_gain and paired.p_better >= policy.promote_probability:
        if cost is None or cost <= 1 + policy.cost.max_increase:
            return StepDecision(outcome="promoted", reasons=(said, cost_said))
        limit = f"{1 + policy.cost.max_increase:.2f}"
        return StepDecision(
            outcome="no_gain", reasons=(said, f"{cost_said}: above the limit of x{limit}")
        )
    # Cheaper per episode at the same success: per resolved task would count a small, noisy
    # success gain as a saving; for models and harness on a self-hosted profile the cost
    # is time to successful resolution (design note 139 §2a).
    if (
        as_good(paired, policy, layer)
        and saving is not None
        and saving <= 1 - policy.efficiency.min_saving
    ):
        return StepDecision(
            outcome="promoted_efficiency",
            reasons=(said, f"{saving_axis} x{saving:.2f}: {as_good_text(paired, policy, layer)}"),
        )
    if gain <= -policy.min_gain:
        return StepDecision(outcome="regressed", reasons=(said, cost_said))
    return StepDecision(outcome="no_gain", reasons=(said, cost_said))


def non_inferior_probability(paired: Paired, margin: float) -> float:
    """Design note 138 §2a: P(gain > -margin) under the paired normal approximation."""
    return _NORMAL.cdf((paired.gain + margin) / paired.se) if paired.se > 0 else 1.0


def tie_breaker(policy: LabPolicy, layer: str | None) -> bool:
    """B139.21: whether the efficiency route is the tie-breaker for `layer`: with
    `efficiency.tie`, a model or harness candidate read on time to successful resolution,
    whose "as good" is a tie."""
    return policy.efficiency.tie and policy.efficiency.resolution(layer)


def as_good(paired: Paired, policy: LabPolicy, layer: str | None = None) -> bool:
    """The efficiency route's "as good": the gain at least -margin (note 098), or, with
    `efficiency.confidence`, P(gain > -margin) at least that (design note 138 §2a). For the
    tie-breaker's layers under `efficiency.tie` it is a tie, the gain within the margin,
    whatever the confidence (B139.21: at 0.9 a 39-item panel needed about +5 pts, so speed
    never broke a tie)."""
    margin = policy.efficiency.margin
    confidence = policy.efficiency.confidence
    if confidence is None or tie_breaker(policy, layer):
        return paired.gain >= -margin
    return non_inferior_probability(paired, margin) >= confidence


def as_good_text(paired: Paired, policy: LabPolicy, layer: str | None = None) -> str:
    margin = f"{policy.efficiency.margin * 100:.0f} pts"
    if tie_breaker(policy, layer):
        return f"a tie, faster: the gain within {margin} of the start's"
    if policy.efficiency.confidence is None:
        return "as good, cheaper"
    found = non_inferior_probability(paired, policy.efficiency.margin)
    return f"as good, cheaper: P(gain > -{margin}) {found:.2f}"


def quality_route(paired: Paired, policy: LabPolicy) -> bool:
    """Whether the gain is one `decide_step` promotes on quality, its cost aside."""
    return paired.gain >= policy.min_gain and paired.p_better >= policy.promote_probability


# --- Design note 137: confirmation on fresh customers ----------------------------------------


def confirmation_items(items: Sequence[PanelItem], repeats: int) -> tuple[PanelItem, ...]:
    """The panel's items at their seed plus the panel's repeats: customers neither arm met on
    the panel, in the panel's order, so an item keeps its index."""
    return tuple(i.model_copy(update={"seed": i.seed + repeats}) for i in items)


def discordant(
    items: Sequence[PanelItem], candidate: Sequence[PanelRun], incumbent: Sequence[PanelRun]
) -> tuple[int, ...]:
    """The indices of the panel items both arms graded and only one passed."""
    mine = {r.item: r for r in candidate if r.graded}
    theirs = {r.item: r for r in incumbent if r.graded}
    return tuple(
        index
        for index, item in enumerate(items)
        if item in mine and item in theirs and mine[item].passed != theirs[item].passed
    )


def confirm(
    candidate: Sequence[PanelRun], incumbent: Sequence[PanelRun], *, ties: bool = False
) -> Confirmation:
    """B137.6: paired by item, the candidate's wins and losses on the fresh customers; held
    only when it wins more than it loses, or, with `ties` (an efficiency promotion, design note
    138 §2a), when it loses no more than it wins."""
    mine = {r.item: r for r in candidate if r.graded}
    theirs = {r.item: r for r in incumbent if r.graded}
    shared = mine.keys() & theirs.keys()
    wins = sum(mine[i].passed and not theirs[i].passed for i in shared)
    losses = sum(theirs[i].passed and not mine[i].passed for i in shared)
    return Confirmation(
        candidate=tuple(candidate),
        incumbent=tuple(incumbent),
        wins=wins,
        losses=losses,
        held=wins >= losses if ties else wins > losses,
    )


def confirmation_text(found: Confirmation) -> str:
    theirs = {r.item: r for r in found.incumbent}
    pairs = sum(r.item in theirs for r in found.candidate)
    verdict = "confirmed" if found.held else "not confirmed"
    return f"{verdict}: {found.wins} won, {found.losses} lost on {pairs} fresh pairs"


# --- Design note 137: a candidate's panel that stops when it can no longer be adopted --------

# B137.7: the efficiency route closes on seconds once the candidate is this much above the
# saving the route needs: an episode's seconds have no upper bound, so this is a prediction.
SECONDS_SLACK = 0.1


def curtail_order(items: Sequence[PanelItem], incumbent: Sequence[PanelRun]) -> tuple[int, ...]:
    """The panel's indices with the items the incumbent failed first, each group in panel
    order: those hold the candidate's possible wins."""
    failed = {r.item: r for r in incumbent if r.graded and not r.passed}
    return tuple(sorted(range(len(items)), key=lambda i: (items[i] not in failed, i)))


def best_case(finished: Sequence[PanelRun], incumbent: Sequence[PanelRun]) -> tuple[PanelRun, ...]:
    """The candidate's finished runs, and every other item the incumbent graded as the most it
    could be: a pass, a win where the incumbent failed and no loss where it passed."""
    done = {r.item: r for r in finished}
    rest = tuple(
        r.model_copy(update={"passed": True, "episode_id": ""})
        for r in incumbent
        if r.graded and r.item not in done
    )
    return (*finished, *rest)


def _seconds_closed(
    finished: Sequence[PanelRun], incumbent: Sequence[PanelRun], tasks: int, policy: LabPolicy
) -> bool:
    """The efficiency route's prediction on seconds: once each panel task has a finished item
    on average, the candidate's seconds over its finished items against the incumbent's on the
    same items are above what the saving allows, with `SECONDS_SLACK` to spare."""
    if len(finished) < tasks:
        return False
    theirs = {r.item: r.seconds for r in incumbent}
    mine = [r for r in finished if r.item in theirs]
    before = sum(theirs[r.item] for r in mine)
    if not mine or before <= 0:
        return False
    return sum(r.seconds for r in mine) / before > 1 - policy.efficiency.min_saving + SECONDS_SLACK


def curtail_check(
    finished: Sequence[PanelRun],
    incumbent: Sequence[PanelRun],
    tasks: int,
    policy: LabPolicy,
) -> Curtailed | None:
    """B137.2, B137.7: none while either route could still adopt the candidate; else what the
    stop records. `tasks` is the number of tasks on the panel."""
    graded = tuple(r for r in incumbent if r.graded)
    if len(finished) >= len(graded):
        return None
    best = pair(best_case(finished, incumbent), incumbent)
    if quality_route(best, policy):
        return None
    if best.gain >= -policy.efficiency.margin and not _seconds_closed(
        finished, incumbent, tasks, policy
    ):
        return None
    return Curtailed(played=len(finished), of=len(graded), bound=round(best.gain, 6))


def decide_curtailed(found: Curtailed, paired: Paired | None, policy: LabPolicy) -> StepDecision:
    """B137.7: a curtailed panel's outcome follows its best case, never the finished items'."""
    said = (
        f"stopped after {found.played} of {found.of} panel items: winning every remaining item "
        f"the incumbent failed would give a gain of {_pct(found.bound)}, which neither route adopts"
    )
    seen = (
        (f"on the finished items {paired.candidate.rate:.0%} against {paired.incumbent.rate:.0%}",)
        if paired is not None and paired.n > 0
        else ()
    )
    outcome: StepOutcome = "regressed" if found.bound <= -policy.min_gain else "no_gain"
    return StepDecision(outcome=outcome, reasons=(said, *seen))


# --- Layers' learning and the choice of the next step ---------------------------------------


class Observation(Value):
    gain: float
    se: float = Field(ge=0)


class LayerState(Value):
    """A layer's record in a run, folded from its steps and stops."""

    layer: LabLayer
    steps: int = 0
    promotions: int = 0
    since_promotion: int = 0
    nothing_in_a_row: int = 0
    observations: tuple[Observation, ...] = ()
    spend_usd: float = 0.0
    stopped: StopReason | None = None
    # Design note 131 §7b: the prior carried from the previous iteration (none: the policy's).
    prior: Prior | None = None


def observe(
    state: LayerState,
    outcome: StepOutcome,
    paired: Paired | None,
    spend: float,
    curtailed: Curtailed | None = None,
) -> LayerState:
    """The layer after one of its steps: a step that proposed nothing counts as no gain, with
    the prior's uncertainty, toward patience and toward exhaustion. An `eligible` probe
    (note 131) is learning, so it resets patience, though only its adoption counts as a
    promotion. A curtailed panel is observed at its best case (B137.7)."""
    promoted = outcome in PROMOTED
    seen = (
        Observation(gain=curtailed.bound if curtailed is not None else paired.gain, se=paired.se)
        if paired is not None and paired.n > 0
        else Observation(gain=0.0, se=0.5)
    )
    return state.model_copy(
        update={
            "steps": state.steps + 1,
            "promotions": state.promotions + int(promoted),
            "since_promotion": 0
            if promoted or outcome == "eligible"
            else state.since_promotion + 1,
            "nothing_in_a_row": state.nothing_in_a_row + 1 if outcome == "nothing_proposed" else 0,
            "observations": (*state.observations, seen),
            "spend_usd": state.spend_usd + spend,
        }
    )


def posterior(state: LayerState, policy: LabPolicy) -> tuple[float, float]:
    """Mean and standard deviation of the layer's next-step gain: prior N(min_gain, prior_sd^2),
    or the one carried from the previous iteration (note 131), each step an observation with
    variance se^2 + step_sd^2."""
    mean, sd = (
        (state.prior.mean, state.prior.sd)
        if state.prior is not None
        else (policy.min_gain, policy.prior_sd)
    )
    precision = 1 / sd**2
    weighted = mean * precision
    for seen in state.observations:
        var = seen.se**2 + policy.step_sd**2
        precision += 1 / var
        weighted += seen.gain / var
    return weighted / precision, math.sqrt(1 / precision)


def p_learning(state: LayerState, policy: LabPolicy) -> float:
    """P(theta >= min_gain) under the layer's posterior."""
    mean, sd = posterior(state, policy)
    return 1 - _NORMAL.cdf((policy.min_gain - mean) / sd)


def stop_reason(
    state: LayerState, policy: LabPolicy, *, exhausted: bool, affordable: bool
) -> StopReason | None:
    """Why the layer stops after its latest step, or none (B098.8). The model layer's options
    are a finite list of arms, not draws from one distribution: it stops when they run out or
    at `max_steps`, never for patience or its pooled posterior (B131.4)."""
    if exhausted or state.nothing_in_a_row >= 2:
        return "exhausted"
    if state.steps >= policy.max_steps:
        return "max_steps"
    if state.layer == "model":
        return None if affordable else "unaffordable"
    if state.steps > 0 and p_learning(state, policy) < policy.stop_probability:
        return "no_learning"
    if state.since_promotion >= policy.patience:
        return "patience"
    if not affordable:
        return "unaffordable"
    return None


def stop_text(reason: StopReason) -> str:
    return {
        "no_learning": "its posterior gave too little chance of the minimum gain",
        "patience": "steps in a row without a promotion",
        "max_steps": "the most steps a layer may take",
        "exhausted": "nothing left to try",
        "unaffordable": "its next step no longer fits the budget",
        "budget": "the budget is spent",
        "done": "every layer stopped",
    }[reason]


class Choice(Value):
    layer: LabLayer | None
    phase: Literal["probe", "thompson"]
    draws: tuple[Draw, ...]


def choose_step(
    states: Mapping[LabLayer, LayerState],
    costs: Mapping[LabLayer, float],
    affordable: Mapping[LabLayer, bool],
    *,
    seed: int,
    step: int,
    policy: LabPolicy,
) -> Choice:
    """Probe first, cheapest first (B098.7); then the highest Thompson draw per dollar, with
    hash draws on (seed, step, layer) so the same observations choose the same step (B098.6).
    Only layers that have not stopped and whose step fits the budget are eligible."""
    eligible = {
        layer
        for layer, state in states.items()
        if state.stopped is None and affordable.get(layer, False)
    }
    draws: list[Draw] = []
    for layer in LAB_LAYERS:
        if layer not in states:
            continue
        mean, sd = posterior(states[layer], policy)
        u = min(max(uniform(seed, "lab", step, layer), 1e-9), 1 - 1e-9)
        theta = mean + sd * _NORMAL.inv_cdf(u)
        cost = max(costs.get(layer, 0.0), 1e-6)
        draws.append(
            Draw(
                layer=layer,
                mean=round(mean, 6),
                sd=round(sd, 6),
                theta=round(theta, 6),
                cost_usd=round(cost, 6),
                value=round(theta / cost, 6),
                eligible=layer in eligible,
            )
        )
    unprobed = [d for d in draws if d.eligible and states[d.layer].steps == 0]
    if unprobed:
        first = min(unprobed, key=lambda d: (d.cost_usd, LAB_LAYERS.index(d.layer)))
        return Choice(layer=first.layer, phase="probe", draws=tuple(draws))
    candidates = [d for d in draws if d.eligible]
    if not candidates:
        return Choice(layer=None, phase="thompson", draws=tuple(draws))
    best = max(candidates, key=lambda d: (d.value, -LAB_LAYERS.index(d.layer)))
    return Choice(layer=best.layer, phase="thompson", draws=tuple(draws))


# --- The budget's arithmetic -----------------------------------------------------------------


class Measured(Value):
    """Episodes measured so far: (option, dollars, tokens) per episode."""

    option: str | None
    usd: float | None
    tokens: int


def episode_estimate(
    measured: Sequence[Measured],
    option: str | None,
    relative: Mapping[str | None, float],
    priors: Priors,
) -> tuple[float, int]:
    """An episode's dollars and tokens on `option`: the mean of three or more measured on it;
    else the mean measured on any option scaled by the price ratio; else the prior scaled."""
    ratio = relative.get(option, 1.0)
    own = [m for m in measured if m.option == option and m.usd is not None]
    if len(own) >= 3:
        return (
            statistics.fmean(m.usd for m in own if m.usd is not None),
            round(statistics.fmean(m.tokens for m in own)),
        )
    priced = [m for m in measured if m.usd is not None]
    if priced:
        scaled = [m.usd * ratio / relative.get(m.option, 1.0) for m in priced if m.usd is not None]
        return statistics.fmean(scaled), round(statistics.fmean(m.tokens for m in measured))
    tokens = (
        round(statistics.fmean(m.tokens for m in measured)) if measured else priors.episode_tokens
    )
    return priors.episode_usd * ratio, tokens


class StepCost(Value):
    usd: float = Field(ge=0)
    tokens: int = Field(ge=0)
    episodes: int = Field(ge=0)


def step_cost(
    layer: LabLayer,
    spec: LabSpec,
    *,
    panel: int,
    episode: tuple[float, int],
    option_episode: tuple[float, int] | None,
    round_usd: float,
    round_tokens: int,
) -> StepCost:
    """The estimate for one step of `layer` from the incumbent: its round's episodes and
    reflection, the search's, and the candidate's panel. A model step plays the panel on the
    next option (`option_episode`)."""
    usd, tokens = episode
    match layer:
        case "model":
            o_usd, o_tokens = option_episode or episode
            return StepCost(usd=panel * o_usd, tokens=panel * o_tokens, episodes=panel)
        case "prompt" | "harness":
            found = getattr(spec.layers, layer)
            assert isinstance(found, RoundLayerSpec)
            n = found.budget + panel
            return StepCost(usd=n * usd + round_usd, tokens=n * tokens + round_tokens, episodes=n)
        case "environment":
            env = spec.layers.environment
            assert env is not None
            # Design note 102 (B102.15): the search plays `k` baseline rollouts per target
            # beside its own rollouts.
            n = env.targets * (env.k + env.rollouts) + env.budget + panel
            return StepCost(
                usd=n * usd + round_usd + spec.priors.search_usd,
                tokens=n * tokens + 2 * round_tokens,
                episodes=n,
            )


def measurement_cost(
    spec: LabSpec,
    *,
    sample: int | None,
    repeats: int,
    sealed_tasks: Mapping[str, int],
    episode: tuple[float, int],
) -> StepCost:
    """Two arms on the sealed sample of each department, at `repeats` (note 100's block)."""
    if not spec.measure:
        return StepCost(usd=0, tokens=0, episodes=0)
    tasks = sum(
        min(sample, sealed_tasks.get(d, 0)) if sample is not None else sealed_tasks.get(d, 0)
        for d in spec.departments
    )
    n = 2 * tasks * repeats
    return StepCost(usd=n * episode[0], tokens=n * episode[1], episodes=n)


def fits(spent: SpendTotal, cost: StepCost, reserve: StepCost, budget: LabBudget) -> bool:
    """Whether work estimated at `cost` may start: spend so far, plus it and the reserve with
    the budget's headroom (estimates are means), within every cap (B098.2)."""
    scale = 1 + budget.headroom
    cap = budget.usd
    if cap is not None and spent.usd + (cost.usd + reserve.usd) * scale > cap + 1e-9:
        return False
    return (
        budget.tokens is None
        or spent.tokens + (cost.tokens + reserve.tokens) * scale <= budget.tokens
    )


def add_cost(*costs: StepCost) -> StepCost:
    return StepCost(
        usd=sum(c.usd for c in costs),
        tokens=sum(c.tokens for c in costs),
        episodes=sum(c.episodes for c in costs),
    )


def add_spend(*totals: SpendTotal) -> SpendTotal:
    families: dict[SpendFamily, float] = {}
    purposes: dict[SpendPurpose, float] = {}
    for total in totals:
        for family, usd in total.by_family.items():
            families[family] = families.get(family, 0.0) + usd
        for purpose, usd in total.by_purpose.items():
            purposes[purpose] = purposes.get(purpose, 0.0) + usd
    return SpendTotal(
        usd=round(sum(t.usd for t in totals), 6),
        tokens=sum(t.tokens for t in totals),
        unpriced_tokens=sum(t.unpriced_tokens for t in totals),
        by_family={f: round(families[f], 6) for f in SPEND_FAMILIES if f in families},
        by_purpose={p: round(purposes[p], 6) for p in SPEND_PURPOSES if p in purposes},
    )


def subtract_spend(after: SpendTotal, before: SpendTotal) -> SpendTotal:
    """What was spent between two readings of a meter."""
    families: dict[SpendFamily, float] = {
        f: round(after.by_family.get(f, 0.0) - before.by_family.get(f, 0.0), 6)
        for f in SPEND_FAMILIES
        if after.by_family.get(f, 0.0) - before.by_family.get(f, 0.0) > 1e-9
    }
    purposes: dict[SpendPurpose, float] = {
        p: round(after.by_purpose.get(p, 0.0) - before.by_purpose.get(p, 0.0), 6)
        for p in SPEND_PURPOSES
        if after.by_purpose.get(p, 0.0) - before.by_purpose.get(p, 0.0) > 1e-9
    }
    return SpendTotal(
        usd=round(max(after.usd - before.usd, 0.0), 6),
        tokens=max(after.tokens - before.tokens, 0),
        unpriced_tokens=max(after.unpriced_tokens - before.unpriced_tokens, 0),
        by_family=families,
        by_purpose=purposes,
    )


# --- The run's state, folded from its log ----------------------------------------------------


class LabState(Value):
    """Where a run stands: what resuming it needs (B098.16)."""

    planned: LabPlanned | None
    steps: tuple[LabStepped, ...]
    layers: dict[LabLayer, LayerState]
    incumbent: LabConfig | None
    runs: dict[str, tuple[PanelRun, ...]]
    finished: LabStopped | None
    measured: LabMeasured | None
    # Design note 102: the last interruption for a person, if any; the run is not finished.
    interrupted: LabInterrupted | None = None


def config_key(config: LabConfig) -> str:
    return lab_config_id(config)


def lab_state(log: Log) -> LabState:
    planned: LabPlanned | None = None
    steps: list[LabStepped] = []
    layers: dict[LabLayer, LayerState] = {}
    incumbent: LabConfig | None = None
    runs: dict[str, tuple[PanelRun, ...]] = {}
    finished: LabStopped | None = None
    measured: LabMeasured | None = None
    interrupted: LabInterrupted | None = None
    for envelope in log:
        match envelope.payload:
            case LabPlanned() as p:
                planned = p
                priors = p.carried.priors if p.carried is not None else {}
                layers = {
                    layer: LayerState(layer=layer, prior=priors.get(layer)) for layer in p.layers
                }
                incumbent = p.baseline
            case LabStepped() as s:
                steps.append(s)
                if s.candidate is not None and s.runs:
                    runs[config_key(s.candidate)] = s.runs
                if s.layer == "baseline":
                    continue
                if s.phase == "adopt":
                    # Design note 131: the sweep's adoption of an eligible probe; the layer
                    # stepped when it probed, so only its promotions count it.
                    if s.candidate is not None and s.outcome in PROMOTED:
                        incumbent = s.candidate
                        mine = layers[s.layer]
                        layers[s.layer] = mine.model_copy(
                            update={"promotions": mine.promotions + 1}
                        )
                    continue
                layers[s.layer] = observe(
                    layers[s.layer], s.outcome, s.paired, s.spend.usd, s.curtailed
                )
                if s.outcome in PROMOTED and s.candidate is not None:
                    incumbent = s.candidate
            case LabStopped() as stopped:
                if stopped.layer is None:
                    finished = stopped
                elif stopped.layer in layers:
                    layers[stopped.layer] = layers[stopped.layer].model_copy(
                        update={"stopped": stopped.reason}
                    )
            case ScenariosRan() as r if r.purpose in ("after", "repeat"):
                # Design note 143 §4: a loop's configuration in effect is the one its last
                # run of the processes played, a withdrawn intervention left out.
                incumbent = r.config
            case LabMeasured() as m:
                measured = m
            case LabInterrupted() as i:
                interrupted = i
            case ChainResumed():
                # Design note 159 (B159.47): a run resumed after its chain's stop is not
                # finished; what it recorded before stays.
                finished = None
            case _:
                pass
    return LabState(
        planned=planned,
        steps=tuple(steps),
        layers=layers,
        incumbent=incumbent,
        runs=runs,
        finished=finished,
        measured=measured,
        interrupted=interrupted,
    )


def campaign_admits(spent_usd: float, run_cap_usd: float | None, cap_usd: float) -> bool:
    """A run starts only when the campaign's spend plus its cap fits the campaign's (B098.13)."""
    return run_cap_usd is not None and spent_usd + run_cap_usd <= cap_usd + 1e-9
