"""`habitat experiment` for layer experiments (design note 098): the runner, the synthetic
executor and the scorecard's files.

The runner is the imperative shell around `habitat_core.lab`: it reads the run's log, asks
the pure functions what to do next, has an executor do it, and records every step, so an
interrupted run resumes after its last recorded step (B098.16). With the run's meter (design
note 103), the spend it decides on and records is the meter's, every episode is admitted
against the run's cap and its experiment's, and a refusal stops the run for its budget.

The stack executor (`shell/lab_stack.py`) plays real episodes, rounds and the sealed
measurement through the services; the synthetic executor here plays the synthetic world
(`--simulate`) in seconds, for nothing.
"""

import dataclasses
import math
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn, Protocol, cast

import yaml
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.draws import uniform
from habitat_core.events import (
    Actor,
    ExperimentStarted,
    LabInterrupted,
    LabMeasured,
    LabPlanned,
    LabStepped,
    LabStopped,
    Log,
    Payload,
)
from habitat_core.gate import GatingRun, SealedEvidence, summarise
from habitat_core.lab import (
    PROMOTED,
    CampaignSpec,
    LabSpec,
    LabState,
    Measured,
    StepCost,
    add_cost,
    add_spend,
    choose_step,
    config_key,
    confirm,
    confirmation_items,
    confirmation_text,
    curtail_check,
    curtail_order,
    decide_curtailed,
    decide_step,
    discordant,
    episode_estimate,
    fits,
    lab_state,
    load_campaign,
    load_lab_spec,
    measurement_cost,
    pair,
    panel_items,
    round_minimum,
    step_cost,
    stop_reason,
    stop_text,
)
from habitat_core.lab_learning import (
    frontier_gain,
    frontier_text,
    pending_adoption,
    settled_options,
)
from habitat_core.lab_report import SYNTHETIC, LabReport, lab_report, render_markdown
from habitat_core.lab_types import (
    Analysis,
    Carried,
    ChangeSurface,
    CombinedPart,
    Confirmation,
    Curtailed,
    DiagnosedCluster,
    Estimates,
    FrontierGain,
    Innovation,
    InterruptReason,
    LabConfig,
    LabLayer,
    LayoutCoverage,
    LeftOut,
    LocatedTurn,
    OptionSettings,
    Paired,
    PanelItem,
    PanelRun,
    PointAnswers,
    RoundStop,
    ScreenPoint,
    SpendTotal,
    StepOutcome,
    StopReason,
)
from habitat_core.lab_world import SyntheticLayer, SyntheticWorld, simulated_run, synthetic_effect
from habitat_core.learning import ModelCard, PlanResult
from habitat_core.meter import RefusalCause
from habitat_core.model_arms import resolve_choices
from habitat_core.phases import LoopRecord, loop_record
from habitat_core.problems import Problems
from habitat_core.workspace import ModelsManifest, Workspace
from pydantic import BaseModel, ConfigDict, JsonValue

from habitat_control.ports import Stores
from habitat_control.shell.lab_ahead import Ahead
from habitat_control.shell.meter import Cap, RunMeter

LAB_ARM = "layers"
SYSTEM = Actor(kind="system", id="control")
LAB = Actor(kind="system", id="lab")
EXPERIMENTS = "experiments"
Progress = Callable[[str], None]


def _silent(_: str) -> None:
    return None


class LabRefusedError(Exception):
    """The run will not start: its budget cannot measure every layer once (note 098)."""


class StepFailedError(Exception):
    """A step hit a defect (design note 102): its round's learner failed, or an episode failed
    for a reason that is neither the task's outcome nor the infrastructure's. The executor
    raises it with what the step spent; the runner records the step as failed."""

    def __init__(self, text: str, spend: SpendTotal, round_id: str | None = None) -> None:
        super().__init__(text)
        self.text = text
        self.spend = spend
        self.round_id = round_id


class LabInterruptedError(Exception):
    """The run was interrupted for a person (design note 102); its log says why."""


class StepStoppedError(Exception):
    """The meter stopped a step (design note 103): its next episode or call did not fit the
    budget (`meter`), a call met a key past its gateway budget (`gateway_budget`), or the
    meter can no longer be trusted (`meter_incomplete`, `defect`). The executor raises it
    with what the step spent."""

    def __init__(
        self, cause: RefusalCause, text: str, spend: SpendTotal, round_id: str | None = None
    ) -> None:
        super().__init__(text)
        self.cause: RefusalCause = cause
        self.text = text
        self.spend = spend
        self.round_id = round_id


class Store(Protocol):
    def read(self) -> Log: ...

    def append(self, payload: Payload, actor: Actor, at: datetime) -> object: ...


@dataclass(frozen=True, slots=True)
class Proposal:
    """What one step's learner, search or option produced, and what producing it spent."""

    candidate: LabConfig | None
    round: str | None = None
    episodes: int = 0
    spend: SpendTotal = field(default_factory=SpendTotal)
    note: str = ""
    # Design note 102: each curriculum variant's graded episodes in the round, and why the
    # round stopped before its budget's end.
    exposure: Mapping[str, int] = field(default_factory=dict[str, int])
    stopped: RoundStop | None = None


@dataclass(frozen=True, slots=True)
class Played:
    """A configuration's panel: every item's run, and the episodes an earlier attempt of the
    run already played (reused, so spent before)."""

    runs: tuple[PanelRun, ...]
    reused: frozenset[str] = frozenset()
    # Design note 103: the meter's spend of the panel's episodes, every attempt included;
    # none without a meter, when the runs' archives are the spend.
    spend: SpendTotal | None = None
    # Design note 138 §2: the episodes in flight a stop aborted.
    aborted: int = 0

    def fresh(self) -> tuple[PanelRun, ...]:
        return tuple(r for r in self.runs if r.episode_id not in self.reused)


@dataclass(frozen=True, slots=True)
class StepRequest:
    """What the runner asks of an executor for one step: the layer, the incumbent, the step's
    index, the round's episodes, the option to try (model steps), the layer's earlier steps."""

    layer: LabLayer
    incumbent: LabConfig
    step: int
    budget: int
    option: str | None
    earlier: int


@dataclass(frozen=True, slots=True)
class Diagnosed:
    """Design note 138 §4: a phase's start played on train tasks: each episode's run, the
    failure clusters, how many episodes an earlier diagnosis of the same configuration gave,
    the spend, and the failed and passed episodes as a learner reads them (the stack
    executor's `JobResult`s; none in the synthetic world). Design note 141: each graded
    episode's located turn by episode id (B141.9), and the points a replay screen may ask
    again (failure points of the kinds one decision shows, and canaries)."""

    runs: tuple[PanelRun, ...]
    clusters: tuple[DiagnosedCluster, ...] = ()
    reused: int = 0
    spend: SpendTotal = field(default_factory=SpendTotal)
    failures: tuple[object, ...] = ()
    passes: tuple[object, ...] = ()
    turns: Mapping[str, LocatedTurn] = field(default_factory=dict[str, LocatedTurn])
    points: tuple[ScreenPoint, ...] = ()


@dataclass(frozen=True, slots=True)
class ScreenAsk:
    """Design note 141 §2 (B141.6): the start and each variant asked `asks` times for the next
    action at every point, on the recorded prefix, as the seated role; no session opens."""

    step: int
    start: LabConfig
    variants: tuple[LabConfig, ...]
    points: tuple[ScreenPoint, ...]
    asks: int
    # Design note 143: each ask's seconds recorded (a decision's time, read where it acts),
    # and the meter's work the asks are tagged with (none: the run's screen work).
    timed: bool = False
    work: str | None = None
    # How many asks run at once (none: the stack's default).
    in_flight: int | None = None
    # Design note 154 §4: the number of this round's first ask (a sequential screen asks in
    # rounds; a world that draws its answers numbers them on).
    first: int = 0
    # Design note 166 (B166.7): only the variants are asked, not the start beside them; each
    # point's answers then hold the variant's on both sides.
    alone: bool = False


@dataclass(frozen=True, slots=True)
class Screened:
    """What a screen found: per variant, every point's answers, in the ask's order; and the
    tokens and seconds it took."""

    answers: tuple[tuple[PointAnswers, ...], ...]
    tokens: int = 0
    seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class CombineAsk:
    """Design note 139 §3: the loop's start and its positive branches, each its step, its
    candidate and its gain, best first."""

    step: int
    layer: LabLayer
    start: LabConfig
    branches: tuple[tuple[int, LabConfig, float], ...]


@dataclass(frozen=True, slots=True)
class Combined:
    """The combination, registered like an intervention (improver `validation`): its
    configuration, each part's source step, the branches it takes pieces from and those it
    left out with why, and its change in lines."""

    candidate: LabConfig
    parts: tuple[CombinedPart, ...]
    combines: tuple[int, ...]
    left_out: tuple[LeftOut, ...]
    lines: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LoopAsk:
    """Design note 138 §3: what the runner asks a loop's planner. Design note 144 §3: in an
    agent's first loop, the shortlist's size, the agent's card and the catalogue's cards."""

    loop: int
    phase: LabLayer | None
    attempts: int
    dossier: tuple[str, ...]
    step: int
    shortlist: int = 0
    agent_card: tuple[str, ...] = ()
    models: tuple[ModelCard, ...] = ()
    # Design note 156, D7: a loop over the processes names its writing steps in order.
    steps: tuple[str, ...] = ()
    # Design note 158 (B158.16): a class loop asks the planner for one failure class of at
    # least this many tasks (0: none).
    classes: int = 0


@dataclass(frozen=True, slots=True)
class AttemptAsk:
    """Design note 138 §4: one attempt of a phase: its step and number, the configuration it
    builds on, the diagnosis it reads, the plan's focus and this attempt's hypothesis, what to
    avoid, and earlier attempts' aims and outcomes, line by line."""

    layer: LabLayer
    step: int
    attempt: int
    of: int
    incumbent: LabConfig
    diagnosed: Diagnosed | None
    loop: int = 1
    focus: str = ""
    hypothesis: str = ""
    avoid: tuple[str, ...] = ()
    earlier: tuple[str, ...] = ()
    # Design note 141 §2: how many variants a settings or playbook attempt proposes.
    variants: int = 1
    # Design note 144 §5 (B144.15): the plugin route is closed, so a harness attempt writes
    # settings only.
    settings_only: bool = False
    # Design note 144 §9 (B144.32): an environment search without a variant in its band
    # proposes its usable variant nearest the band.
    nearest_outside_band: bool = False
    # Design note 144 §10 (B144.38): where the screen measures the change, in words, one line
    # per failure point and canary.
    screened_at: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VariantFound:
    """Design note 141 §2: one more variant of an attempt, registered (none: refused, and why),
    and its change in lines."""

    candidate: LabConfig | None
    lines: tuple[str, ...] = ()
    refused: str = ""


@dataclass(frozen=True, slots=True)
class Attempted:
    """An attempt's analysis and change: the candidate it builds (none: refused before its
    panel, and why), the change in lines, its reflection calls cut off at their limit, what
    producing it spent; `ends_phase` when an environment search found no variant."""

    surface: ChangeSurface
    analysis: Analysis | None
    candidate: LabConfig | None
    refused: str = ""
    lines: tuple[str, ...] = ()
    truncated: int = 0
    tokens: int = 0
    spend: SpendTotal = field(default_factory=SpendTotal)
    round: str | None = None
    episodes: int = 0
    ends_phase: bool = False
    # B144.32: the environment search's curriculum lies outside the band of learnability.
    outside_band: bool = False
    variants: tuple[VariantFound, ...] = ()


@dataclass(frozen=True, slots=True)
class Plan:
    """What the runner needs from the workspace and profile before the first step."""

    baseline: LabConfig
    panel: tuple[PanelItem, ...]
    profile: str
    publishable: bool
    models: Mapping[str, str]
    options: Mapping[str, str]
    # Each option's price relative to the profile's own agent route (none: 1).
    relative: Mapping[str | None, float]
    sealed_tasks: Mapping[str, int]
    measure_sample: int | None
    measure_repeats: int
    prices: str | None
    # Design note 103 (B103.16): what a simulated person serving the run adds to an episode,
    # priced at an assumed call size.
    people_usd: float = 0.0
    # Design notes 136 §2 and 138 §8: each model option's settings, and the start's model in
    # words ("Qwen3.5 4B, low reasoning").
    option_settings: Mapping[str, OptionSettings] = field(default_factory=dict[str, OptionSettings])
    start_label: str = "the start's model"
    # Design note 142 (B142.8): the spec's lab runner model's model; none without one.
    lab_runner_model: str | None = None
    # Design note 143: each agent of the environment and the store it serves (a team's seats
    # each), in the environment's order, and what the scenarios' layout exercises.
    stores: Mapping[str, str] = field(default_factory=dict[str, str])
    coverage: LayoutCoverage | None = None


# Design note 137: what a panel's stop rule reads, the runs finished so far.
StopRule = Callable[[tuple[PanelRun, ...]], bool]
# The name a confirmation's episodes are recorded under, beside the configuration's panel.
CONFIRM = "confirm"


class Executor(Protocol):
    def plan(self) -> Plan: ...

    def panel(
        self,
        config: LabConfig,
        items: tuple[PanelItem, ...],
        *,
        only: Sequence[int] | None = None,
        order: Sequence[int] | None = None,
        stop: StopRule | None = None,
        tag: str = "",
        abort: bool = False,
    ) -> Played:
        """The configuration on the items, each named by its index (all, or `only` those),
        started in `order`, until `stop` holds on the runs finished so far (design note 137);
        `tag` names a set of episodes apart from the configuration's panel. With `abort`, the
        episodes in flight when `stop` first holds are aborted (design note 138 §2)."""
        ...

    def earlier(
        self, config: LabConfig, items: tuple[PanelItem, ...]
    ) -> tuple[Mapping[int, PanelRun], str | None]:
        """B137.10, B137.11: the items an earlier run of the experiment played on `config`, by
        index, and that run's name; none without such a run."""
        ...

    def propose(self, request: StepRequest) -> Proposal: ...

    def measure(
        self, final: LabConfig, baseline: LabConfig
    ) -> tuple[SealedEvidence, SpendTotal]: ...

    def promote(
        self, layer: LabLayer, incumbent: LabConfig, candidate: LabConfig, step: int, paired: Paired
    ) -> None: ...

    def describe(self, step: LabStepped) -> Innovation | None: ...

    def episodes_spend(self) -> SpendTotal | None:
        """Every episode the run played, priced; none when the executor keeps no archives."""
        ...

    def inherit(self, start: LabConfig) -> None:
        """Design note 131: make a chained iteration's start the run's active configuration
        before it is planned; nothing when the run already has one."""
        ...

    def history(self) -> tuple[LoopRecord, ...]:
        """Design note 138: the experiment's earlier learning loops, first to last."""
        ...

    def diagnose(self, config: LabConfig, count: int, seed: int) -> Diagnosed:
        """Design note 138 §4: `config` on `count` train tasks at `seed`, reusing what an
        earlier attempt of this run diagnosed."""
        ...

    def plan_loop(self, ask: LoopAsk) -> PlanResult:
        """Design note 138 §3: the planner's answer."""
        ...

    def attempt(self, ask: AttemptAsk) -> Attempted:
        """Design note 138 §4: one attempt's analysis and change, its candidate registered."""
        ...

    def combine(self, ask: CombineAsk) -> Combined:
        """Design note 139 §3 (B139.11): the positive branches' combination, registered."""
        ...

    def screen(self, ask: ScreenAsk) -> Screened:
        """Design note 141 §2 (B141.6): each arm asked again at every point, each answer
        judged against the task's expected actions."""
        ...


# --- Loading specs ---------------------------------------------------------------------------


# Design note 159, step 5: version 1 of the lab agent's strategy, within the constitution.
STRATEGY_FILE = "harness/strategy.md"


def spec_file(root: Path, constitution: str, name: str) -> Path:
    return root / constitution / EXPERIMENTS / f"{name}.yaml"


@dataclass(frozen=True, slots=True)
class LoadedLab:
    name: str
    spec: LabSpec
    digest: str
    # Design note 159, step 5 (B159.97): version 1 of the lab agent's strategy, the text of
    # the workspace's `constitution/harness/strategy.md`; empty when the spec has no
    # `harness.lab` or the workspace holds none (the default in code is then used).
    strategy: str = ""


def load_layers(
    path: Path, name: str, *, models: ModelsManifest, profile: str | None
) -> LoadedLab | Problems:
    """The spec file's model layer resolved on the run's profile (note 123), then parsed."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    resolved = resolve_choices(data, models, profile, f"experiments/{name}.yaml")
    if isinstance(resolved, tuple):
        return resolved
    data = resolved.data
    found = load_lab_spec(data, f"experiments/{name}.yaml")
    if isinstance(found, tuple):
        return found
    digest = "sha256:" + sha256_hex(canonical_json(found.model_dump(mode="json")))
    strategy = ""
    if found.harness is not None and found.harness.lab is not None:
        # The experiments' directory sits in the constitution, beside `harness/`.
        written = path.parent.parent / STRATEGY_FILE
        strategy = written.read_text(encoding="utf-8") if written.is_file() else ""
    return LoadedLab(name=name, spec=found, digest=digest, strategy=strategy)


def load_campaign_file(path: Path, name: str) -> CampaignSpec | Problems:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return load_campaign(data, f"experiments/{name}.yaml")


def lab_run_name(name: str, seed: int, *, simulated: bool = False) -> str:
    return f"sim-{name}-s{seed}" if simulated else f"exp-{name}-{LAB_ARM}-s{seed}"


def commit_of(root: Path) -> str | None:
    """The code's commit, for the report's reproduce section; none outside a checkout."""
    try:
        found = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--short=12", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return (found.stdout.strip() or None) if found.returncode == 0 else None


# --- What the next step costs ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Costing:
    """The estimates the runner decides on, from what the run measured so far."""

    episode: tuple[float, int]
    round_usd: float
    reserve: StepCost
    steps: dict[LabLayer, StepCost]
    budgets: dict[LabLayer, int]
    affordable: dict[LabLayer, bool]
    exhausted: dict[LabLayer, bool]
    next_option: str | None


def _measured(state: LabState) -> tuple[Measured, ...]:
    return tuple(
        Measured(option=s.candidate.option, usd=r.spend_usd, tokens=r.tokens)
        for s in state.steps
        if s.candidate is not None
        for r in s.runs
    )


def _round_usd(state: LabState, prior: float) -> float:
    """Learners' and the designer's spend per round step so far, else the prior."""
    rounds = [s for s in state.steps if s.round is not None]
    if not rounds:
        return prior
    spent = [
        s.spend.by_family.get("learners", 0.0) + s.spend.by_family.get("designer", 0.0)
        for s in rounds
    ]
    return sum(spent) / len(spent)


def next_option(spec: LabSpec, state: LabState, incumbent: LabConfig) -> str | None:
    """The model layer's next option: the first in the spec's order not tried yet, nor
    settled against the incumbent's context, harness and curriculum by an earlier iteration
    (B131.16)."""
    if spec.layers.model is None:
        return None
    carried = state.planned.carried if state.planned is not None else None
    tried = (
        {s.candidate.option for s in state.steps if s.layer == "model" and s.candidate is not None}
        | {incumbent.option}
        | settled_options(carried, incumbent)
    )
    return next((o for o in spec.layers.model.options if o not in tried), None)


def least_round(spec: LabSpec, layer: LabLayer) -> int:
    """The least allowance of the layer's round (design note 102); a model step has none."""
    found = getattr(spec.layers, layer) if layer != "model" else None
    if found is None:
        return 0
    return round_minimum(found.minibatch, found.validation_limit)


def _step(
    layer: LabLayer,
    spec: LabSpec,
    plan: Plan,
    episode: tuple[float, int],
    option_episode: tuple[float, int] | None,
    round_usd: float,
    budget: int | None = None,
) -> StepCost:
    """One step's estimate; `budget` replaces the round's episodes from the spec."""
    cost = step_cost(
        layer,
        spec,
        panel=len(plan.panel),
        episode=episode,
        option_episode=option_episode,
        round_usd=round_usd,
        round_tokens=spec.priors.round_tokens,
    )
    if layer == "model" or budget is None:
        return cost
    cut = getattr(spec.layers, layer).budget - budget
    return StepCost(
        usd=cost.usd - cut * episode[0],
        tokens=cost.tokens - cut * episode[1],
        episodes=cost.episodes - cut,
    )


def _with_people(episode: tuple[float, int], plan: Plan) -> tuple[float, int]:
    """B103.16: an episode's estimate with the simulated person's calls it may cause."""
    return (episode[0] + plan.people_usd, episode[1])


def costing(spec: LabSpec, plan: Plan, state: LabState, spent: SpendTotal) -> Costing:
    """Every layer's next-step estimate, its round cut to what the budget affords (B098.2).
    While layers are still unprobed, each probe leaves room for the others' smallest probes,
    so a tight budget still measures every layer once (B098.7)."""
    incumbent = state.incumbent or plan.baseline
    measured = _measured(state)
    episode = _with_people(
        episode_estimate(measured, incumbent.option, plan.relative, spec.priors), plan
    )
    base = _with_people(
        episode_estimate(measured, plan.baseline.option, plan.relative, spec.priors), plan
    )
    round_usd = _round_usd(state, spec.priors.round_usd)
    reserve = measurement_cost(
        spec,
        sample=plan.measure_sample,
        repeats=plan.measure_repeats,
        sealed_tasks=plan.sealed_tasks,
        episode=(max(episode[0], base[0]), max(episode[1], base[1])),
    )
    option = next_option(spec, state, incumbent)
    option_episode = (
        _with_people(episode_estimate(measured, option, plan.relative, spec.priors), plan)
        if option
        else None
    )
    chosen = spec.layers.chosen()
    unprobed: list[LabLayer] = [
        layer
        for layer in chosen
        if (found := state.layers.get(layer)) is None
        or (found.steps == 0 and found.stopped is None)
    ]
    smallest = {
        layer: _step(
            layer, spec, plan, episode, option_episode, round_usd, least_round(spec, layer)
        )
        for layer in unprobed
    }
    steps: dict[LabLayer, StepCost] = {}
    budgets: dict[LabLayer, int] = {}
    affordable: dict[LabLayer, bool] = {}
    exhausted: dict[LabLayer, bool] = {}
    for layer in chosen:
        exhausted[layer] = layer == "model" and option is None
        held = add_cost(reserve, *(c for other, c in smallest.items() if other != layer))
        rounds = layer != "model"
        budget: int = getattr(spec.layers, layer).budget if rounds else 0
        cost = _step(layer, spec, plan, episode, option_episode, round_usd, budget or None)
        # A round's episodes are cut to what fits, never below one full learner iteration.
        while (
            rounds
            and budget > least_round(spec, layer)
            and not fits(spent, cost, held, spec.budget)
        ):
            budget -= 1
            cost = _step(layer, spec, plan, episode, option_episode, round_usd, budget)
        steps[layer] = cost
        budgets[layer] = budget
        affordable[layer] = not exhausted[layer] and fits(spent, cost, held, spec.budget)
    return Costing(
        episode=episode,
        round_usd=round_usd,
        reserve=reserve,
        steps=steps,
        budgets=budgets,
        affordable=affordable,
        exhausted=exhausted,
        next_option=option,
    )


def minimum(spec: LabSpec, plan: Plan) -> StepCost:
    """The least a run needs to measure every layer once: the baseline's panel, each layer's
    smallest probe, and the final measurement, at the planned estimates."""
    episode = _with_people(
        episode_estimate((), plan.baseline.option, plan.relative, spec.priors), plan
    )
    first = spec.layers.model.options[0] if spec.layers.model else None
    option_episode = (
        _with_people(episode_estimate((), first, plan.relative, spec.priors), plan)
        if first
        else None
    )
    reserve = measurement_cost(
        spec,
        sample=plan.measure_sample,
        repeats=plan.measure_repeats,
        sealed_tasks=plan.sealed_tasks,
        episode=episode,
    )
    panel = StepCost(
        usd=len(plan.panel) * episode[0],
        tokens=len(plan.panel) * episode[1],
        episodes=len(plan.panel),
    )
    probes = (
        _step(
            layer,
            spec,
            plan,
            episode,
            option_episode,
            spec.priors.round_usd,
            least_round(spec, layer),
        )
        for layer in spec.layers.chosen()
    )
    return add_cost(panel, reserve, *probes)


def adoption(
    outcome: StepOutcome, paired: Paired | None, spec: LabSpec, phase: str
) -> tuple[StepOutcome, tuple[str, ...], FrontierGain | None]:
    """Design note 131 §6 under frontier adoption: a candidate the rule promotes but that is
    dominated is `no_gain` (B131.11); an eligible probe waits for the sweep's ranking
    (B131.12); an eligible Thompson step is adopted at once (B131.13). Stepwise adoption
    keeps note 098's outcome and records no frontier."""
    if spec.policy.adoption != "frontier" or paired is None or paired.n == 0:
        return outcome, (), None
    found = frontier_gain(paired, spec.policy, outcome)
    said = frontier_text(found)
    if outcome not in PROMOTED:
        return outcome, (said,), found
    if not found.eligible:
        return "no_gain", (f"dominated on the frontier: {said}",), found
    if phase == "probe":
        return (
            "eligible",
            (said, "eligible: adopted only if it is the probe sweep's largest frontier gain"),
            found,
        )
    return outcome, (said,), found


def played_spend(played: "Played") -> SpendTotal:
    """What a panel spent: the meter's, else its fresh runs' archives."""
    return played.spend if played.spend is not None else panel_spend(played.fresh())


def panel_spend(runs: tuple[PanelRun, ...]) -> SpendTotal:
    usd = round(sum(r.spend_usd or 0.0 for r in runs), 6)
    return SpendTotal(
        usd=usd,
        tokens=sum(r.tokens for r in runs),
        unpriced_tokens=sum(r.tokens for r in runs if r.spend_usd is None),
        by_family={"episodes": usd} if usd > 0 else {},
    )


def tasks_of(plan: Plan) -> int:
    """How many tasks the panel holds (B137.7's seconds rule waits for that many items)."""
    return len({(i.department, i.task_id) for i in plan.panel})


def in_order(items: Sequence[PanelItem], runs: Sequence[PanelRun]) -> tuple[PanelRun, ...]:
    """`runs` in the panel's order, one per item."""
    by_item = {r.item: r for r in runs}
    return tuple(by_item[i] for i in items if i in by_item)


def _with_round(proposed: Proposal | None, spend: SpendTotal) -> SpendTotal:
    """A failed or stopped panel's spend, with its step's round's when the round returned."""
    return add_spend(proposed.spend, spend) if proposed is not None else spend


# --- The runner ------------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def _wall() -> float:
    return datetime.now(UTC).timestamp()


@dataclass
class LabRunner:
    """One layer experiment run: plan, baseline, steps, the sealed measurement, the stop."""

    store: Store
    loaded: LoadedLab
    seed: int
    executor: Executor
    commit: str | None = None
    progress: Progress = _silent
    clock: Callable[[], float] = _wall
    synthetic: bool = False
    # Design note 103: the run's meter (the executor's settings carry the same one), and the
    # experiment's budget above the run's.
    metering: RunMeter | None = None
    experiment: Cap | None = None
    # Design note 131: what this chained iteration takes from the one before it.
    carried: Carried | None = None
    # Design note 144 §6 (B144.18): the experiment's deadline (ISO 8601 UTC) from the job, and
    # (B144.23) how the runner waits before asking a lab runner again; tests pass their own.
    until: str | None = None
    sleep: Callable[[float], None] = time.sleep
    # Design note 165: the replays this run started ahead of the moves that read them.
    ahead: Ahead = field(default_factory=Ahead)

    @property
    def spec(self) -> LabSpec:
        return self.loaded.spec

    def started_from(self, plan: Plan) -> Plan:
        """The plan with the run's start: the recorded one when the run was planned, else a
        chained iteration's carried start, else the profile's (B131.3)."""
        planned = self.state().planned
        if planned is not None:
            return dataclasses.replace(plan, baseline=planned.baseline)
        if self.carried is not None:
            return dataclasses.replace(plan, baseline=self.carried.start)
        return plan

    def append(self, payload: Payload, actor: Actor = LAB) -> None:
        self.store.append(payload, actor, _now())

    def state(self) -> LabState:
        return lab_state(self.store.read())

    def unaccounted(self, state: LabState) -> SpendTotal:
        """Spend on the executor's record that no recorded step holds: the episodes of a step
        an interruption cut short (B098.16)."""
        total = self.executor.episodes_spend()
        if total is None:
            return SpendTotal()
        recorded = sum(s.spend.by_family.get("episodes", 0.0) for s in state.steps)
        extra = round(total.usd - recorded, 6)
        return (
            SpendTotal(usd=extra, by_family={"episodes": extra}) if extra > 1e-6 else SpendTotal()
        )

    def spent(self, state: LabState) -> SpendTotal:
        """Measured spend so far: the meter's reading and the measurement; without a meter,
        every recorded step, the measurement, and the episodes an interrupted attempt ran
        that no step recorded."""
        measured = (state.measured.spend,) if state.measured is not None else ()
        if self.metering is not None:
            return add_spend(self.metering.so_far(), *measured)
        return add_spend(
            *(s.spend for s in state.steps),
            *((state.measured.spend,) if state.measured is not None else ()),
            self.unaccounted(state),
        )

    def arm(self, found: Costing) -> None:
        """B103.4: the meter admits each episode at the current estimate against the run's cap,
        keeping the measurement's reserve, and against the experiment's (B103.12)."""
        if self.metering is None:
            return
        budget = self.spec.budget
        caps: list[Cap] = []
        if budget.usd is not None:
            caps.append(
                Cap(name="run", cap=budget.usd, headroom=budget.headroom, reserve=found.reserve.usd)
            )
        if self.experiment is not None:
            caps.append(self.experiment)
        self.metering.caps = tuple(caps)
        self.metering.estimate_usd = round(found.episode[0], 9)

    def stopped_step(
        self, stopped: StepStoppedError, plan: Plan, index: int, layer: LabLayer | None
    ) -> None:
        """B103.4 and B103.5: a refusal for the budget stops every layer, so the run measures
        and finishes for its budget; anything else interrupts it for a person."""
        cause = stopped.cause
        if cause != "meter":
            self.interrupt(cause, index, stopped.text)
        if layer is None:
            spent = self.spent(self.state())
            self.append(
                LabStopped(
                    layer=None, reason="budget", step=index,
                    text=f"the budget is spent: {stopped.text}", spend=spent,
                )
            )  # fmt: skip
            return
        for name, mine in self.state().layers.items():
            if mine.stopped is None:
                self.stop_layer(name, "unaffordable", index)
        del plan

    def start(self, plan: Plan) -> None:
        if not any(isinstance(e.payload, ExperimentStarted) for e in self.store.read()):
            self.append(
                ExperimentStarted(
                    experiment=self.loaded.name,
                    arm=LAB_ARM,
                    seed=self.seed,
                    spec=self.loaded.digest,
                    overrides={"budget": self.spec.budget.model_dump(mode="json")},
                ),
                SYSTEM,
            )
        if self.state().planned is not None:
            return
        spec = self.spec
        needed = minimum(spec, plan)
        if not fits(SpendTotal(), needed, StepCost(usd=0, tokens=0, episodes=0), spec.budget):
            rate = spec.budget.usd_per_eur
            raise LabRefusedError(
                f"the budget cannot measure every layer once: the baseline, one smallest probe "
                f"per layer and the final measurement need about €{needed.usd / rate:.2f} and "
                f"{needed.tokens:,} tokens with {spec.budget.headroom:.0%} headroom "
                f"({needed.episodes} episodes); raise the budget, drop a layer, or shrink the "
                "panel"
            )
        empty = LabState(
            planned=None,
            steps=(),
            layers={},
            incumbent=plan.baseline,
            runs={},
            finished=None,
            measured=None,
        )
        found = costing(spec, plan, empty, SpendTotal())
        self.append(
            LabPlanned(
                experiment=self.loaded.name,
                seed=self.seed,
                agent=spec.agent,
                departments=spec.departments,
                profile=SYNTHETIC if self.synthetic else plan.profile,
                publishable=plan.publishable and not self.synthetic,
                budget_eur=spec.budget.eur,
                budget_usd=spec.budget.usd,
                budget_tokens=spec.budget.tokens,
                usd_per_eur=spec.budget.usd_per_eur,
                rate_date=spec.budget.rate_date,
                layers=spec.layers.chosen(),
                panel=plan.panel,
                baseline=plan.baseline,
                estimates=Estimates(
                    episode_usd=round(found.episode[0], 6),
                    episode_tokens=found.episode[1],
                    round_usd=round(found.round_usd, 6),
                    measurement_usd=round(found.reserve.usd, 6),
                    steps_usd={k: round(v.usd, 6) for k, v in found.steps.items()},
                ),
                models=dict(plan.models),
                options=dict(plan.options),
                prices=plan.prices,
                commit=self.commit,
                policy=self._policy(),
                meter=None
                if self.synthetic
                else (
                    "archives" if self.metering is None or self.metering.partial else "usage_stream"
                ),
                carried=self.carried,
                schedule=spec.policy.schedule if spec.policy.schedule != "thompson" else None,
                option_settings=dict(plan.option_settings),
                start_label=plan.start_label if plan.option_settings else None,
                lab_runner=spec.lab_runner,
                lab_runner_model=plan.lab_runner_model,
                subject=spec.subject,
                coverage=plan.coverage,
                until=self.until,
            )
        )

    def _policy(self) -> dict[str, JsonValue]:
        policy: dict[str, JsonValue] = self.spec.policy.model_dump(mode="json")
        if self.spec.subject == "scenarios":
            from habitat_control.shell.lab_scenarios import plan_policy

            policy |= plan_policy(self.spec)
        return policy

    def baseline(self, plan: Plan) -> None:
        if any(s.layer == "baseline" for s in self.state().steps):
            return
        self.progress(f"baseline: the panel of {len(plan.panel)} episodes")
        state = self.state()
        self.arm(costing(self.spec, plan, state, self.spent(state)))
        started = self.clock()
        earlier, source = self.executor.earlier(plan.baseline, plan.panel)
        if earlier:
            self.progress(f"baseline: {len(earlier)} of {len(plan.panel)} items played in {source}")
        missing = tuple(i for i in range(len(plan.panel)) if i not in earlier)
        try:
            if not missing:
                played = Played(runs=())
            elif earlier:
                played = self.executor.panel(plan.baseline, plan.panel, only=missing)
            else:
                played = self.executor.panel(plan.baseline, plan.panel)
        except StepFailedError as failed:
            # Recorded as an interruption only: a resumed run plays the baseline again,
            # reusing the episodes that finished (note 069's naming).
            self.interrupt("defect", 0, failed.text)
        except StepStoppedError as stopped:
            # B103.4: without the baseline's panel nothing can be compared; the run stops.
            self.stopped_step(stopped, plan, 0, None)
            return
        runs = in_order(plan.panel, (*earlier.values(), *played.runs))
        passed = sum(r.passed for r in runs)
        self.append(
            LabStepped(
                step=0,
                layer="baseline",
                phase="baseline",
                incumbent=plan.baseline,
                candidate=plan.baseline,
                runs=runs,
                paired=None,
                outcome="measured",
                reasons=(
                    f"baseline: {passed} of {len(runs)} passed",
                    *((f"{len(earlier)} items reused from {source}",) if earlier else ()),
                ),
                spend=played_spend(played),
                seconds=round(self.clock() - started, 3),
                episodes=len(played.fresh()),
                reused=len(played.reused) + len(earlier),
                reused_from=source if earlier else None,
            )
        )

    def interrupt(self, reason: InterruptReason, step: int, text: str) -> NoReturn:
        """Record the interruption and stop the job for a person (design note 102)."""
        self.progress(f"interrupted for a person ({reason}): {text}")
        self.append(LabInterrupted(reason=reason, step=step, text=text))
        raise LabInterruptedError(text)

    def repromote(self) -> None:
        """B102.14: re-apply the promotion of the last promoted step, which an interruption
        may have cut short; the executor skips what is already in place."""
        state = self.state()
        last = next((s for s in reversed(state.steps) if s.outcome in PROMOTED), None)
        if last is None or last.layer == "baseline" or last.candidate is None:
            return
        if last.paired is None:
            return
        self.executor.promote(last.layer, last.incumbent, last.candidate, last.step, last.paired)

    def stop_layer(self, layer: LabLayer, reason: StopReason, step: int) -> None:
        self.progress(f"{layer} stopped: {stop_text(reason)}")
        self.append(LabStopped(layer=layer, reason=reason, step=step, text=stop_text(reason)))

    def adopt_sweep(self) -> None:
        """B131.12: once every layer has probed or stopped, adopt the eligible probe with the
        largest relative frontier gain, as an `adopt` step naming the ranking."""
        state = self.state()
        found = pending_adoption(state, self.spec.policy)
        if found is None:
            return
        eligible, reasons = found
        layer = eligible.layer
        assert layer != "baseline"
        assert eligible.candidate is not None
        assert eligible.paired is not None
        assert eligible.frontier is not None
        rule = eligible.frontier.rule
        outcome: StepOutcome = (
            "promoted_efficiency" if rule == "promoted_efficiency" else "promoted"
        )
        adopted = LabStepped(
            step=len(state.steps), layer=layer, phase="adopt", incumbent=eligible.incumbent,
            candidate=eligible.candidate, paired=eligible.paired, outcome=outcome,
            reasons=reasons, spend=SpendTotal(), seconds=0.0, frontier=eligible.frontier,
        )  # fmt: skip
        adopted = adopted.model_copy(update={"innovation": self.executor.describe(adopted)})
        self.append(adopted)
        self.progress(f"step {adopted.step}: {layer} adopted; " + "; ".join(reasons))
        self.executor.promote(
            layer, eligible.incumbent, eligible.candidate, adopted.step, eligible.paired
        )

    def step(self, plan: Plan) -> bool:
        """Choose and run one step; false when no layer may step."""
        self.adopt_sweep()
        state = self.state()
        spec = self.spec
        spent = self.spent(state)
        found = costing(spec, plan, state, spent)
        self.arm(found)
        index = len(state.steps)
        layers = dict(state.layers)
        # A layer with nothing left, or whose next step no longer fits, stops before choosing.
        for layer, mine in state.layers.items():
            if mine.stopped is not None:
                continue
            reason: StopReason | None = (
                "exhausted"
                if found.exhausted.get(layer)
                else ("unaffordable" if not found.affordable.get(layer, False) else None)
            )
            if reason is not None:
                self.stop_layer(layer, reason, index)
                layers[layer] = mine.model_copy(update={"stopped": reason})
        choice = choose_step(
            layers,
            {k: v.usd for k, v in found.steps.items()},
            found.affordable,
            seed=self.seed,
            step=index,
            policy=spec.policy,
        )
        if choice.layer is None:
            return False
        layer = choice.layer
        incumbent = state.incumbent or plan.baseline
        estimate = found.steps[layer]
        self.progress(
            f"step {index}: {layer} ({choice.phase}), estimated ${estimate.usd:.2f} for "
            f"{estimate.episodes} episodes; ${spent.usd:.2f} spent so far"
        )
        started = self.clock()
        # What the step's round spent, once it returned: a panel that fails or stops after it
        # records it with its own spend.
        proposed: Proposal | None = None
        try:
            proposal = proposed = self.executor.propose(
                StepRequest(
                    layer=layer,
                    incumbent=incumbent,
                    step=index,
                    budget=found.budgets.get(layer, 0),
                    option=found.next_option if layer == "model" else None,
                    earlier=state.layers[layer].steps,
                )
            )
            played = Played(runs=())
            paired: Paired | None = None
            if proposal.stopped == "gateway_budget":
                # B103.5: a reflection call met a spent gateway budget; nothing is scored.
                raise StepStoppedError(
                    "gateway_budget",
                    f"the {layer} round's reflection met a key past its gateway budget",
                    SpendTotal(),  # the round's spend is the proposal's
                    proposal.round,
                )
            curtailed: Curtailed | None = None
            confirmed: Confirmation | None = None
            extra = Played(runs=())
            if proposal.candidate is not None:
                theirs = state.runs.get(config_key(incumbent))
                assert theirs is not None, "the incumbent was played on the panel"
                known = state.runs.get(config_key(proposal.candidate))
                played = (
                    Played(runs=known, reused=frozenset(r.episode_id for r in known))
                    if known is not None
                    else self.candidate_panel(plan, proposal.candidate, theirs)
                )
                paired = pair(played.runs, theirs)
                if spec.policy.curtail:
                    curtailed = curtail_check(played.runs, theirs, tasks_of(plan), spec.policy)
            decision = (
                decide_curtailed(curtailed, paired, spec.policy)
                if curtailed is not None
                else decide_step(paired, spec.policy)
            )
            outcome, said, frontier = adoption(decision.outcome, paired, spec, choice.phase)
            if (
                spec.policy.confirm
                and decision.outcome == "promoted"
                and outcome in (*PROMOTED, "eligible")
                and proposal.candidate is not None
            ):
                # B137.1, B137.6: a quality promotion holds only on fresh customers.
                confirmed, extra = self.confirm(plan, incumbent, proposal.candidate, played.runs)
                said = (*said, confirmation_text(confirmed))
                if not confirmed.held:
                    outcome = "no_gain"
        except StepFailedError as failed:
            self.append(
                LabStepped(
                    step=index, layer=layer, phase=choice.phase, draws=choice.draws,
                    incumbent=incumbent, candidate=None, paired=None, outcome="failed",
                    reasons=(failed.text,), spend=_with_round(proposed, failed.spend),
                    seconds=round(self.clock() - started, 3),
                    round=proposed.round if proposed is not None else failed.round_id,
                )
            )  # fmt: skip
            self.interrupt("defect", index, failed.text)
        except StepStoppedError as stopped:
            self.append(
                LabStepped(
                    step=index, layer=layer, phase=choice.phase, draws=choice.draws,
                    incumbent=incumbent, candidate=None, paired=None, outcome="stopped",
                    reasons=(stopped.text,), spend=_with_round(proposed, stopped.spend),
                    seconds=round(self.clock() - started, 3),
                    round=proposed.round if proposed is not None else stopped.round_id,
                )
            )  # fmt: skip
            self.stopped_step(stopped, plan, index, layer)
            return False
        reasons = (*decision.reasons, *said, *((proposal.note,) if proposal.note else ()))
        stepped = LabStepped(
            step=index,
            layer=layer,
            phase=choice.phase,
            draws=choice.draws,
            incumbent=incumbent,
            candidate=proposal.candidate,
            runs=played.runs,
            paired=paired,
            outcome=outcome,
            reasons=reasons,
            spend=add_spend(proposal.spend, played_spend(played), played_spend(extra)),
            seconds=round(self.clock() - started, 3),
            round=proposal.round,
            episodes=proposal.episodes + len(played.fresh()) + len(extra.fresh()),
            reused=len(played.reused),
            exposure=dict(proposal.exposure),
            stopped=proposal.stopped,
            frontier=frontier,
            confirmation=confirmed,
            curtailed=curtailed,
        )
        if outcome in PROMOTED:
            stepped = stepped.model_copy(update={"innovation": self.executor.describe(stepped)})
        self.append(stepped)
        self.progress(f"step {index}: {layer} {outcome}; " + "; ".join(reasons))
        if outcome in PROMOTED and proposal.candidate is not None and paired is not None:
            self.executor.promote(layer, incumbent, proposal.candidate, index, paired)
        after = self.state()
        later = costing(spec, plan, after, self.spent(after))
        stopped = stop_reason(
            after.layers[layer],
            spec.policy,
            exhausted=later.exhausted.get(layer, False),
            affordable=later.affordable.get(layer, False),
        )
        if stopped is not None:
            self.stop_layer(layer, stopped, index)
        return True

    def candidate_panel(
        self, plan: Plan, candidate: LabConfig, theirs: tuple[PanelRun, ...]
    ) -> Played:
        """The candidate's panel; with curtailment (B137.2, B137.7), the items its incumbent
        failed first, until neither route could adopt it."""
        policy = self.spec.policy
        if not policy.curtail:
            return self.executor.panel(candidate, plan.panel)
        tasks = tasks_of(plan)
        return self.executor.panel(
            candidate,
            plan.panel,
            order=curtail_order(plan.panel, theirs),
            stop=lambda done: curtail_check(done, theirs, tasks, policy) is not None,
        )

    def confirm(
        self,
        plan: Plan,
        incumbent: LabConfig,
        candidate: LabConfig,
        mine: tuple[PanelRun, ...],
        *,
        ties: bool = False,
    ) -> tuple[Confirmation, Played]:
        """B137.6: both arms on the panel's discordant items at their seed plus the repeats,
        at once; the confirmation and what its episodes were (for the step's spend)."""
        theirs = self.state().runs[config_key(incumbent)]
        fresh = confirmation_items(plan.panel, self.spec.panel.repeats)
        only = discordant(plan.panel, mine, theirs)
        self.progress(f"confirming on {len(only)} discordant items, both arms on fresh customers")
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="confirm") as pool:
            arms = [
                pool.submit(self.executor.panel, config, fresh, only=only, tag=CONFIRM)
                for config in (candidate, incumbent)
            ]
            mine_again, theirs_again = (arm.result() for arm in arms)
        both = Played(
            runs=(*mine_again.runs, *theirs_again.runs),
            reused=mine_again.reused | theirs_again.reused,
            spend=add_spend(played_spend(mine_again), played_spend(theirs_again)),
        )
        return confirm(mine_again.runs, theirs_again.runs, ties=ties), both

    def measure(self, plan: Plan) -> None:
        state = self.state()
        final = state.incumbent or plan.baseline
        if not self.spec.measure or state.measured is not None or final == plan.baseline:
            return
        self.progress("the sealed measurement: final against baseline, on fresh seeds")
        sealed, spend = self.executor.measure(final, plan.baseline)
        self.append(LabMeasured(final=final, baseline=plan.baseline, sealed=sealed, spend=spend))

    def finish(self) -> None:
        state = self.state()
        if state.finished is not None:
            return
        promoted = any(s.outcome in PROMOTED for s in state.steps)
        reasons = {s.stopped for s in state.layers.values()}
        reason: StopReason
        # Design note 103: a step the meter stopped stops the run for its budget.
        if (reasons and reasons <= {"unaffordable"}) or any(
            s.outcome == "stopped" for s in state.steps
        ):
            reason = "budget"
        elif not promoted:
            reason = "no_learning"
        else:
            reason = "done"
        spent = self.spent(state)
        if self.metering is not None and not self.metering.partial:
            # B103.11: the run's total is the meter's for its account, and the measurement's.
            measured = (state.measured.spend,) if state.measured is not None else ()
            spent = add_spend(self.metering.total(), *measured)
        left = (self.spec.budget.usd or 0.0) - spent.usd
        rate = self.spec.budget.usd_per_eur
        saved = f"; €{left / rate:.2f} left unspent for other runs" if left > 0 else ""
        text = {
            "budget": "the budget is spent: no layer's next step fits",
            "no_learning": "early stop: no layer learned enough to promote anything" + saved,
            "done": "every layer stopped",
        }[reason]
        if self.spec.scenarios and reason != "budget":
            # Design note 143: a loop ends when its four steps and its run of the processes do.
            text = "the loop adopted nothing" if not promoted else "the loop adopted its changes"
        refused = (
            self.metering.refused_unattributed()
            if self.metering is not None and not self.metering.partial
            else 0
        )
        self.append(
            LabStopped(
                layer=None, reason=reason, step=len(state.steps), text=text, spend=spent,
                refused_unattributed=refused or None,
            )
        )  # fmt: skip

    def run(self) -> LabReport:
        # Design note 159, "The clock of a loop" (B159.104): when an earlier attempt planned
        # this run, the time of its last event, read before this attempt records anything.
        log = self.store.read()
        left = log[-1].at.timestamp() if log and lab_state(log).planned is not None else None
        plan = self.started_from(self.executor.plan())
        self.start(plan)
        if self.spec.scenarios:
            # Design note 143: a learning loop per agent over the environment's processes.
            from habitat_control.shell.lab_scenarios import resume_chain, run_agent_loop

            # Design note 159 (B159.47): a run its chain's deadline stopped goes on when it
            # is started again under a deadline that lets its loop fit.
            resume_chain(self)
            if self.state().finished is None:
                if self.spec.harness is not None:
                    from habitat_control.shell.lab_harness import continued

                    continued(self, left)
                run_agent_loop(self, plan)
            self.finish()
            return self.report()
        self.baseline(plan)
        self.repromote()
        if self.spec.policy.schedule == "phases":
            # Design note 138: one phase per learning loop.
            from habitat_control.shell.lab_phases import run_loop

            if self.state().finished is None:
                run_loop(self, plan)
        else:
            while self.state().finished is None and self.step(plan):
                pass
            if self.state().finished is None:
                self.adopt_sweep()
        self.measure(plan)
        self.finish()
        return self.report()

    def report(self) -> LabReport:
        report = lab_report(self.store.read())
        assert report is not None, "the run was planned"
        return report


# --- The scorecard's files -------------------------------------------------------------------


def write_report(stores: Stores, run: str, report: LabReport, reproduce: tuple[str, ...]) -> None:
    """The run's lab report, stored through the `Reports` port (design note 150 §7): on the
    file store `<run>/lab/report.json` and `report.md`, as before."""
    stores.reports.put(run, "lab", "json", report.model_dump_json(indent=2))
    stores.reports.put(run, "lab", "md", render_markdown(report, reproduce))


# --- The synthetic executor ------------------------------------------------------------------

# The world `--simulate` plays unless a test gives another: prompt and harness gain with
# diminishing returns, the environment barely, options trade success against cost.
DEFAULT_WORLD = SyntheticWorld(
    base_rate=0.4,
    task_sd=1.0,
    episode_usd=0.08,
    layers={
        "prompt": SyntheticLayer(gain=0.45, sd=0.25, decay=0.5),
        "harness": SyntheticLayer(gain=0.3, sd=0.25, decay=0.6, cost_factor=1.15),
        "environment": SyntheticLayer(gain=0.05, sd=0.2, decay=0.7),
    },
    options={
        "lite-low": (-0.05, 0.6),
        "lite-high": (0.15, 1.6),
        "flash-low": (0.35, 3.5),
        "flash-medium": (0.45, 4.5),
        "alt": (0.0, 1.0),
        "think": (0.1, 1.5),
    },
)


def synthetic_id(kind: str, effect: float, step: int) -> str:
    """A synthetic artefact's id carries its effect, so a resumed run rebuilds every config."""
    return f"synthetic:{kind}:{effect:.6f}:{step}"


def _effect_of(artefact: str | None) -> float:
    if artefact is None or not artefact.startswith("synthetic:"):
        return 0.0
    return float(artefact.split(":")[2])


@dataclass(frozen=True)
class SyntheticExecutor:
    """The synthetic world as an executor (note 098): configurations' effects add up on the
    logit scale; every number it reports is synthetic and the run says so."""

    spec: LabSpec
    seed: int
    world: SyntheticWorld = DEFAULT_WORLD
    # B137.11: the chain's earlier runs, newest first: each one's name and its panels' runs
    # by configuration.
    earlier_runs: tuple[tuple[str, Mapping[str, tuple[PanelRun, ...]]], ...] = ()
    # Design note 138: the chain's earlier loops' logs, newest first; the planner (none: a
    # synthetic plan) and the attempts refused before their panel, by number, for tests.
    earlier_logs: tuple[tuple[str, Log], ...] = ()
    planner: Callable[[LoopAsk], PlanResult] | None = None
    refuse: frozenset[int] = frozenset()
    # Design note 138 §8: the options' settings and the start's model in words, for a page
    # fixture that names them; none in the synthetic world by default.
    option_settings: Mapping[str, OptionSettings] = field(default_factory=dict[str, OptionSettings])
    start_label: str = "the start's model"

    def effect(self, config: LabConfig) -> float:
        option = self.world.options.get(config.option or "", (0.0, 1.0))[0]
        return _effect_of(config.context) + _effect_of(config.harness) + option

    def cost_factor(self, config: LabConfig) -> float:
        option = self.world.options.get(config.option or "", (0.0, 1.0))[1]
        harness = self.world.layers.get("harness")
        return option * (harness.cost_factor if harness is not None and config.harness else 1.0)

    def plan(self) -> Plan:
        tasks = {d: tuple(str(i) for i in range(15)) for d in self.spec.departments}
        options = self.spec.layers.model.options if self.spec.layers.model else ()
        return Plan(
            baseline=LabConfig(context=synthetic_id("context", 0.0, 0)),
            panel=panel_items(
                tasks, self.spec.panel, self.spec.departments, self.spec.panel_seed(self.seed)
            ),
            profile="synthetic",
            publishable=False,
            models={"agent.*": "synthetic"},
            options=dict.fromkeys(options, "synthetic"),
            relative={o: self.world.options.get(o, (0.0, 1.0))[1] for o in options},
            sealed_tasks=dict.fromkeys(self.spec.departments, 40),
            measure_sample=10,
            measure_repeats=1,
            prices=None,
            option_settings=dict(self.option_settings),
            start_label=self.start_label,
            lab_runner_model=SYNTHETIC if self.spec.lab_runner else None,
        )

    def panel(
        self,
        config: LabConfig,
        items: tuple[PanelItem, ...],
        *,
        only: Sequence[int] | None = None,
        order: Sequence[int] | None = None,
        stop: StopRule | None = None,
        tag: str = "",
        abort: bool = False,
    ) -> Played:
        """Synthetic episodes one after another in `order`, until `stop` holds; a tagged set
        draws its own episodes (its items' seeds differ). One at a time, nothing is in flight
        to abort."""
        del tag, abort
        key = config_key(config)
        effect, factor = self.effect(config), self.cost_factor(config)
        wanted = tuple(only) if only is not None else tuple(range(len(items)))
        played: dict[int, PanelRun] = {}
        for index in (i for i in (order or wanted) if i in wanted):
            if stop is not None and stop(tuple(played.values())):
                break
            played[index] = simulated_run(self.world, self.seed, key, effect, factor, items[index])
        return Played(runs=tuple(played[i] for i in sorted(played)))

    def earlier(
        self, config: LabConfig, items: tuple[PanelItem, ...]
    ) -> tuple[Mapping[int, PanelRun], str | None]:
        key = config_key(config)
        index = {item: n for n, item in enumerate(items)}
        for name, runs in self.earlier_runs:
            found = {index[r.item]: r for r in runs.get(key, ()) if r.item in index}
            if found:
                return found, name
        return {}, None

    def propose(self, request: StepRequest) -> Proposal:
        layer, incumbent, step = request.layer, request.incumbent, request.step
        if layer == "model":
            if request.option is None:
                return Proposal(candidate=None, note="every option tried")
            return Proposal(candidate=incumbent.model_copy(update={"option": request.option}))
        factor = self.cost_factor(incumbent)
        shape = self.world.layers.get(layer)
        reflection = shape.round_usd if shape is not None else 0.05
        environment = self.spec.layers.environment
        searched = (
            environment.targets * environment.rollouts
            if layer == "environment" and environment is not None
            else 0
        )
        episodes = request.budget + searched
        usd = round(episodes * self.world.episode_usd * factor, 6)
        spend = SpendTotal(
            usd=round(usd + reflection, 6),
            tokens=round(episodes * self.world.episode_tokens * factor),
            by_family={"episodes": usd, "learners": reflection},
        )
        delta = synthetic_effect(self.world, self.seed, layer, step, request.earlier)
        match layer:
            case "harness":
                harness = synthetic_id("harness", _effect_of(incumbent.harness) + delta, step)
                candidate = incumbent.model_copy(update={"harness": harness})
            case "environment":
                context = synthetic_id("context", _effect_of(incumbent.context) + delta, step)
                candidate = incumbent.model_copy(
                    update={"context": context, "curriculum": (f"synthetic:variant:{step}",)}
                )
            case _:
                context = synthetic_id("context", _effect_of(incumbent.context) + delta, step)
                candidate = incumbent.model_copy(update={"context": context})
        return Proposal(
            candidate=candidate, round=f"synthetic-{layer}-{step}", episodes=episodes, spend=spend
        )

    def measure(self, final: LabConfig, baseline: LabConfig) -> tuple[SealedEvidence, SpendTotal]:
        items = tuple(
            PanelItem(department=d, task_id=f"sealed-{i}", seed=100)
            for d in self.spec.departments
            for i in range(10)
        )
        runs: list[GatingRun] = []
        usd = 0.0
        arms = (("candidate", final), ("incumbent", baseline))
        for arm, config in arms:
            for item in items:
                found = simulated_run(
                    self.world,
                    self.seed + 7919,
                    config_key(config),
                    self.effect(config),
                    self.cost_factor(config),
                    item,
                )
                usd += found.spend_usd or 0.0
                runs.append(
                    GatingRun.model_validate(
                        {
                            "department": item.department,
                            "task_id": item.task_id,
                            "arm": arm,
                            "outcome": "pass" if found.passed else "fail",
                        }
                    )
                )
        pooled = summarise(runs, score="pass_rate", repeats=1, confidence=0.95)
        sealed = SealedEvidence(pooled=pooled, departments=(), sampled=10)
        return sealed, SpendTotal(usd=round(usd, 6), by_family={"measurement": round(usd, 6)})

    def promote(
        self, layer: LabLayer, incumbent: LabConfig, candidate: LabConfig, step: int, paired: Paired
    ) -> None:
        """Synthetic configurations live in their ids; nothing to register."""
        del layer, incumbent, candidate, step, paired

    def describe(self, step: LabStepped) -> Innovation | None:
        if step.candidate is None or step.layer == "baseline":
            return None
        layer: LabLayer = step.layer
        title = {
            "model": f"the agent's modules run on option {step.candidate.option}",
            "prompt": "rewritten instructions (synthetic)",
            "harness": "a changed harness profile (synthetic)",
            "environment": "a reshaped curriculum and the context trained on it (synthetic)",
        }[layer]
        return Innovation(step=step.step, layer=layer, title=title)

    def episodes_spend(self) -> SpendTotal | None:
        return None

    def inherit(self, start: LabConfig) -> None:
        """Synthetic configurations live in their ids; nothing to register."""
        del start

    def history(self) -> tuple[LoopRecord, ...]:
        found = (loop_record(name, log) for name, log in reversed(self.earlier_logs))
        return tuple(r for r in found if r is not None)

    def diagnose(self, config: LabConfig, count: int, seed: int) -> Diagnosed:
        """Synthetic train episodes of `config`, and one cluster of their failures."""
        key = config_key(config)
        effect, factor = self.effect(config), self.cost_factor(config)
        department = self.spec.departments[0]
        runs = tuple(
            simulated_run(
                self.world, self.seed + seed, key, effect, factor,
                PanelItem(department=department, task_id=f"train-{i}", seed=seed),
            )
            for i in range(count)
        )  # fmt: skip
        failed = [r for r in runs if not r.passed]
        points = tuple(
            ScreenPoint(
                episode=r.episode_id, department=r.department, task_id=r.task_id, seed=r.seed,
                failure=not r.passed,
                turn=LocatedTurn(
                    kind="wrong_write" if not r.passed else "decisive_write", action=4, turn=7,
                    text="synthetic: the fourth action",
                ),
            )
            for r in runs
        )  # fmt: skip
        clusters = (
            (
                DiagnosedCluster(
                    signature="DB / missing_write / synthetic",
                    surface="context content",
                    support=len(failed),
                    tasks=tuple(r.task_id for r in failed),
                    episodes=tuple(r.episode_id for r in failed),
                ),
            )
            if failed
            else ()
        )
        return Diagnosed(
            runs=runs, clusters=clusters, points=points,
            turns={p.episode: p.turn for p in points},
        )  # fmt: skip

    def plan_loop(self, ask: LoopAsk) -> PlanResult:
        if self.planner is not None:
            return self.planner(ask)
        return PlanResult(
            summary=f"Synthetic plan for the {ask.phase} phase of loop {ask.loop}.",
            focus="the synthetic failure cluster",
            hypotheses=tuple(f"synthetic hypothesis {n + 1}" for n in range(ask.attempts)),
        )

    def attempt(self, ask: AttemptAsk) -> Attempted:
        """A synthetic change with a seeded effect, as `propose` draws a round's."""
        surface: ChangeSurface = {
            "prompt": "resolve",
            "harness": "settings",
            "environment": "curriculum",
            "model": "resolve",
        }[ask.layer]  # type: ignore[assignment]
        analysis = Analysis(
            pattern="the synthetic failure cluster",
            evidence=tuple(r.episode_id for r in (ask.diagnosed.runs if ask.diagnosed else ())[:2]),
            surface=surface,
            aim=f"synthetic aim of attempt {ask.attempt}",
        )
        if ask.attempt in self.refuse:
            return Attempted(
                surface=surface, analysis=analysis, candidate=None,
                refused="the synthetic reflection was cut off at its token limit", truncated=1,
            )  # fmt: skip
        incumbent, step = ask.incumbent, ask.step
        fixed = self.world.attempts.get(ask.layer, ())
        delta = (
            fixed[ask.attempt - 1]
            if len(fixed) >= ask.attempt
            else synthetic_effect(self.world, self.seed, ask.layer, step, ask.attempt - 1)
        )
        reflection = 0.01
        if ask.layer == "harness":
            harness = synthetic_id("harness", _effect_of(incumbent.harness) + delta, step)
            candidate = incumbent.model_copy(update={"harness": harness})
        elif ask.layer == "environment":
            context = synthetic_id("context", _effect_of(incumbent.context) + delta, step)
            candidate = incumbent.model_copy(
                update={"context": context, "curriculum": (f"synthetic:variant:{step}",)}
            )
        else:
            context = synthetic_id("context", _effect_of(incumbent.context) + delta, step)
            candidate = incumbent.model_copy(update={"context": context})
        variants = tuple(
            VariantFound(
                candidate=self._changed(ask, delta + shift, step * 10 + number),
                lines=(f"synthetic change, effect {delta + shift:+.2f} on the logit scale",),
            )
            for number, shift in enumerate(self._variant_shifts(ask), start=2)
        )
        return Attempted(
            surface=surface,
            analysis=analysis,
            candidate=candidate,
            lines=(f"synthetic change, effect {delta:+.2f} on the logit scale",),
            spend=SpendTotal(usd=reflection, by_family={"learners": reflection}),
            round=f"synthetic-{ask.layer}-{step}",
            variants=variants,
        )

    def _variant_shifts(self, ask: AttemptAsk) -> tuple[float, ...]:
        """A settings attempt's other variants' shifts over its first (design note 141): the
        world's fixed ones, else seeded draws."""
        if ask.layer != "harness" or ask.variants <= 1:
            return ()
        fixed = self.world.variants.get(ask.layer, ())
        return tuple(
            fixed[n]
            if len(fixed) > n
            else synthetic_effect(self.world, self.seed, "harness", ask.step, 9 + n) - 0.3
            for n in range(ask.variants - 1)
        )

    def _changed(self, ask: AttemptAsk, delta: float, key: int) -> LabConfig:
        incumbent = ask.incumbent
        if ask.layer == "harness":
            harness = synthetic_id("harness", _effect_of(incumbent.harness) + delta, key)
            return incumbent.model_copy(update={"harness": harness})
        context = synthetic_id("context", _effect_of(incumbent.context) + delta, key)
        return incumbent.model_copy(update={"context": context})

    def combine(self, ask: CombineAsk) -> Combined:
        """B139.11 in the synthetic world: the combination's shift is the start's plus the
        world's `interaction` times the branches' shifts' sum."""
        piece = "harness" if ask.layer == "harness" else "context"
        base = _effect_of(getattr(ask.start, piece))
        shifts = [_effect_of(getattr(config, piece)) - base for _, config, _ in ask.branches]
        value = base + self.world.interaction.get(ask.layer, 1.0) * sum(shifts)
        candidate = ask.start.model_copy(update={piece: synthetic_id(piece, value, ask.step)})
        steps = tuple(step for step, _, _ in ask.branches)
        return Combined(
            candidate=candidate,
            parts=tuple(
                CombinedPart(piece=f"the synthetic change of step {s}", step=s) for s in steps
            ),
            combines=steps,
            left_out=(),
            lines=(f"synthetic combination, effect {value - base:+.2f} on the logit scale",),
        )

    def screen(self, ask: ScreenAsk) -> Screened:
        """Design note 141 in the synthetic world: each variant's answers at each point follow
        its effect over the start's (a hash draw per ask), so a better variant fixes more."""
        answers: list[tuple[PointAnswers, ...]] = []
        start_effect = self.effect(ask.start)
        for config in ask.variants:
            shift = self.effect(config) - start_effect
            found: list[PointAnswers] = []
            for index, point in enumerate(ask.points):
                lean = 0.0 if point.failure else 1.5
                mine = sum(
                    _screen_right(self.seed, config_key(config), point.episode, shift + lean, n)
                    for n in range(ask.asks)
                )
                theirs = sum(
                    _screen_right(self.seed, "start", point.episode, lean, n)
                    for n in range(ask.asks)
                )
                found.append(
                    PointAnswers(
                        point=index, asks=ask.asks, start_right=theirs, candidate_right=mine,
                        start_tokens=400 * ask.asks, candidate_tokens=400 * ask.asks,
                    )
                )  # fmt: skip
            answers.append(tuple(found))
        tokens = 800 * ask.asks * len(ask.points) * len(ask.variants)
        return Screened(answers=tuple(answers), tokens=tokens, seconds=0.0)


def _screen_right(seed: int, arm: str, episode: str, logit: float, ask: int) -> bool:
    """A synthetic answer at a screen's point: right with the arm's chance on the logit scale."""
    return uniform(seed, "screen", arm, episode, ask) < 1 / (1 + math.exp(-logit))


# --- Design note 135: the models a layer experiment tries ----------------------------------


class ExperimentArm(BaseModel):
    """One model the experiment's model layer plays: its option (none: the profile's own
    route, the baseline), the model and the reasoning level."""

    model_config = ConfigDict(frozen=True)

    option: str | None
    model: str
    reasoning: str


class ExperimentArms(BaseModel):
    """`/api/experiments/{name}/arms`: the experiment's profile and the models it tries."""

    model_config = ConfigDict(frozen=True)

    experiment: str
    profile: str | None
    arms: tuple[ExperimentArm, ...] = ()


def experiment_arms(root: Path, workspace: Workspace, name: str) -> ExperimentArms | None:
    """The spec's model arms on its own profile, the baseline first; none for a name that is
    not a layer experiment of the workspace."""
    path = spec_file(root, workspace.habitat.constitution, name)
    if not path.is_file():
        return None
    data: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return None
    spec = cast(dict[str, object], data)
    if spec.get("kind") != "layers":
        return None
    profile = spec.get("profile")
    found = load_layers(
        path, name, models=workspace.models, profile=profile if isinstance(profile, str) else None
    )
    if isinstance(found, tuple):
        return None
    arms = sorted(found.spec.arms, key=lambda a: a.option is not None)
    return ExperimentArms(
        experiment=name,
        profile=found.spec.profile,
        arms=tuple(
            ExperimentArm(option=a.option, model=a.model, reasoning=a.reasoning) for a in arms
        ),
    )
