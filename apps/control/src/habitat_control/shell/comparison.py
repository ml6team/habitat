# The model layer is the model frontier's own search (design note 106 §5), run in this run's
# log and on its meter: its private run record and search are shared here on purpose.
# pyright: reportPrivateUsage=false
"""The layer comparison over the services (design note 105; ADR claims): one run registers before
any episode, reads its baseline condition, optimises each layer from the frozen baseline within
its euros on the meter, plays the held-out draw block by block against the condition, and
claims what its rules allow.

The run `exp-<name>-comparison-s<seed>` (a synthetic world's: `sim-...`) is an experiment's
quarantined arm (note 025). The runner reads its log before every step and asks
`habitat_core.comparison` what to do next, so a run started again resumes after its last
recorded step, and an executor does what the step needs:

- **Phase 0, register (B105.2).** The executor resolves the baseline's current version (a
  resumed run: its registered one), its condition and the held-out draw; the runner loads the
  calibrated threshold, the utility and the condition settings, and records
  `ComparisonRegistered` with the registration's digest before any episode. A resumed run
  computes its registration again and is refused, naming what changed, when it differs: a run
  never changes its registration. A version a person adopts meanwhile changes nothing; the
  report says that it exists (B119.16).
- **Phase 1, the condition (note 119).** It must cover the lineage's tasks
  (`require_condition`, B119.2), and is read against the fingerprint observed now
  (`read_condition`): a flag is recorded in the baselines log, and a flagged condition plays
  nothing more until a person records a new scan or a waiver, because no claim could stand
  (B119.3).
- **Phase 2, optimise (B105.4, B105.5).** Each layer, in the spec's order, starts from the
  frozen baseline's configuration, never from another layer's candidate. Its work is admitted
  against a `layer` budget of its euros on top of the run's cap; the model layer is the model
  frontier (its picks), the prompt layer one GEPA round and the harness layer one
  optimize_anything round. `CandidateFrozen` records the candidate, or none for a layer whose
  optimiser failed or proposed nothing, with the layer's spend on the meter.
- **Phase 3, measure (B105.6, B105.7).** The sentinel replays the baseline on measured held-out
  tasks first (`SentinelRecorded`, B119.11). Then blocks in the recorded order: each is a look
  (`BlockLooked`, its limit B119.6); every running candidate plays each of its tasks once as a
  held-out episode, paired with the condition's repeat-0 episode of the task
  (`ComparisonBlockPlayed`); after each block the rule graduates, stops for futility or ends at
  the cap (`ComparisonArmStopped`). The evaluation budget (a `layer` scope on the meter, as
  the core's scopes name it) ends phase 3 when it cannot hold the next block.
- **Phase 4, claim.** `ComparisonClaimed` and `HandOverRecorded`, then the report in
  `<run>/comparison/report.md`.
- **The factorial (note 105 §6).** On request, the frozen candidates' 2^k cells play the next
  fresh blocks in one window, as `ComparisonBlockPlayed` pairs labelled with their cell.

Two executors: `SyntheticComparison` plays the synthetic world in seconds, for nothing;
`StackComparison` plays real episodes, the frontier and the rounds through the services.
"""

import dataclasses
import math
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final, NoReturn, Protocol

import httpx
import yaml
from habitat_core.baseline import (
    SENTINEL_FIELD,
    ConditionIndex,
    ConditionKey,
    ConditionReading,
    ConditionSettings,
    LookNeedsPerson,
    TopUp,
    amortised_share,
    claim_problems,
    condition_id,
    condition_index,
    condition_status,
    coverage,
    drift_estimate,
    lineage,
    look,
    pair_order_problems,
    read_condition,
)
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.comparison import (
    COMPARISON_ARM,
    HELD_OUT_WORK,
    SENTINEL_WORK,
    Calibration,
    ComparisonLayer,
    ComparisonSpec,
    ComparisonState,
    EpisodeMeasure,
    PinnedBaseline,
    Registration,
    ReportContext,
    RoleCost,
    arm_counts,
    arm_stop,
    candidate_episodes,
    cell_config,
    cell_label,
    cell_layers,
    changed_registration_text,
    claims,
    comparison_handover,
    comparison_run_name,
    cost_axis_lines,
    episode_measures,
    factorial_cells,
    fold_comparison,
    gold_writes,
    load_calibration,
    load_comparison_spec,
    next_block_number,
    pairing,
    profile_problems,
    register,
    registration_changes,
    registration_digest,
    render_comparison,
    rule_for,
    running,
    utilities,
)
from habitat_core.context import section_tokens
from habitat_core.draws import uniform
from habitat_core.episodes import EpisodeRecord, EpisodeSummary
from habitat_core.events import (
    Actor,
    BlockLooked,
    CandidateFrozen,
    ComparisonBlockPlayed,
    ComparisonBlockStarted,
    ComparisonLayerStarted,
    ComparisonRegistered,
    ConditionFlagged,
    EpisodeCompleted,
    ExperimentStarted,
    FrontierBatchPlayed,
    HandOverRecorded,
    Log,
    Payload,
    SentinelRecorded,
)
from habitat_core.factorial import Cell
from habitat_core.frontier_spec import (
    BASELINE,
    FRONTIER_WORK,
    FrontierBudget,
    FrontierPriors,
    FrontierRole,
    FrontierSpec,
    RoleRun,
    arms_of,
    choose,
    draw_digest,
    drop_events,
    last_elimination,
    model_choice,
    next_stop,
    role_runs,
    selection_order,
)
from habitat_core.gateway import option_role
from habitat_core.improvers import GepaConfig, OptimizeAnythingConfig
from habitat_core.lab import round_minimum
from habitat_core.lab_types import LabConfig, LabLayer, PanelItem, SpendPurpose, SpendTotal
from habitat_core.lab_world import SyntheticLayer, SyntheticWorld, synthetic_effect, synthetic_pass
from habitat_core.meter import ScopeName
from habitat_core.model_arms import resolve_choices
from habitat_core.pools import DrawSpec, PoolDraw, PoolTask, draw
from habitat_core.prices import RolePrice, publishable, role_prices
from habitat_core.problems import Problem, Problems
from habitat_core.registry import active_artefact
from habitat_core.simulators import Customers, condition_member
from habitat_core.splits import lock_digest
from habitat_core.study_types import ComparisonPair, FrontierOutcome
from habitat_core.utility import UTILITY_FILE, UtilityManifest, load_utility
from habitat_core.workspace import ModelsManifest, Workspace
from pydantic import Field, JsonValue

from habitat_control.core.registry import seed_promotion_of
from habitat_control.core.resume import graded_by_prefix, planned_prefix
from habitat_control.ports import EventStore
from habitat_control.shell.artefacts import ArtefactError, get_context, get_profile
from habitat_control.shell.baselines import (
    BaselineError,
    baselines_log,
    baselines_store,
    condition_of,
    condition_tasks,
    conditions_settings,
    fingerprint,
    lineage_of,
    missing_text,
    require_condition,
)
from habitat_control.shell.calibration_ladder import ladder_refusals
from habitat_control.shell.frontier import (
    FrontierStoppedError,
    LoadedFrontier,
    _Run,
    _search,
    prepare,
)
from habitat_control.shell.improve import (
    ContextLearner,
    HarnessLearner,
    improve_context,
    improve_harness,
)
from habitat_control.shell.improvers import round_caps
from habitat_control.shell.lab import synthetic_id
from habitat_control.shell.lab_stack import LAB_TIE_SAVING, round_note
from habitat_control.shell.learners import RoundFailedError
from habitat_control.shell.meter import Cap, RunMeter, Units
from habitat_control.shell.pacing import Claim, episode_claim, run_paced, slot_pools
from habitat_control.shell.retry import retrying
from habitat_control.shell.runner import (
    SYSTEM,
    BudgetSpentError,
    EpisodeError,
    MeterRefusedError,
    Settings,
    TransientError,
    archive_store,
    archive_witness,
    artefact_store,
    ensure_run,
    event_store,
    meter_price,
    meter_prices,
    registry_of,
    reward_handoffs,
    run_episode,
    split_lock,
    store_context,
    store_profile,
    stores_of,
)
from habitat_control.shell.services import Registry
from habitat_control.shell.store import StoreError

COMPARISON: Final = Actor(kind="system", id="comparison")
EXPERIMENTS: Final = "experiments"
# The synthetic world's baselines log: its looks, sentinels and flags, apart from the
# workspace's own.
SYNTHETIC_BASELINES: Final = "sim-baselines"
SYNTHETIC_PROFILE: Final = "synthetic"
REPORT_DIR: Final = "comparison"
REPORT_FILE: Final = "report.md"
# The comparison runs a report reads (`_runs_reading`), by name.
COMPARISON_RUNS: Final = "*-*-comparison-s*"
# Estimates are means; work starts only when it fits its budgets with this much to spare, as
# a layer run's and a frontier's do (notes 098, 106).
HEADROOM: Final = 0.1
# The synthetic world's own seed: its tasks' difficulties and its condition are the same in
# every run, as a measured condition is.
WORLD_SEED: Final = 105
# Note 119's default drift tolerance, for a registration that does not hold one.
DRIFT_TOLERANCE: Final = 0.03
Progress = Callable[[str], None]
Client = Callable[[], httpx.Client]


def _silent(_: str) -> None:
    return None


def _now() -> datetime:
    return datetime.now(UTC)


def _due(payloads: Sequence[Payload]) -> Callable[[Log], tuple[Payload, ...]]:
    """What an append records, whatever the log holds."""
    found = tuple(payloads)
    return lambda _: found


def _digest(kind: str, body: object) -> str:
    return "sha256:" + sha256_hex(canonical_json({"kind": kind, "body": body}))


class ComparisonRefusedError(Exception):
    """The run does not start or go on (design note 105): the spec, the workspace, the
    calibration, the baseline or its condition refuses it, or its registration changed since
    it was recorded. Nothing is played."""


class ComparisonInterruptedError(Exception):
    """A person decides before the run goes on: a held-out block past its look limit (B119.6),
    a key past its gateway budget, or a meter that can no longer be trusted (note 103). The run
    resumes from its log."""


class LayerFailedError(Exception):
    """A layer's optimiser failed for a defect (its learner, or an episode that is neither the
    task's outcome nor the infrastructure's): the layer records none with its spend (B105.5)."""


# --- The spec and the constitution ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LoadedComparison:
    name: str
    spec: ComparisonSpec
    digest: str


def spec_path(settings: Settings, name: str) -> Path:
    return settings.root / settings.workspace.habitat.constitution / EXPERIMENTS / f"{name}.yaml"


def load_comparison(
    path: Path, name: str, *, models: ModelsManifest, profile: str | None
) -> LoadedComparison | Problems:
    """The spec file's model layer resolved on the run's profile (note 123), then checked
    (B105.1); the workspace's checks are the registration's."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    resolved = resolve_choices(data, models, profile, f"{EXPERIMENTS}/{name}.yaml")
    if isinstance(resolved, tuple):
        return resolved
    data = resolved.data
    found = load_comparison_spec(data, f"{EXPERIMENTS}/{name}.yaml")
    if isinstance(found, tuple):
        return found
    return LoadedComparison(
        name=name, spec=found, digest=_digest("spec", found.model_dump(mode="json"))
    )


def role_costs(workspace: Workspace, spec: ComparisonSpec, profile: str) -> tuple[RoleCost, ...]:
    """Every role the run calls on `profile`, with its model, its price and its hosted
    equivalent (design note 145): the agent's modules and the model layer's options, the
    department's customer (its pool's members), and the learners of the prompt and harness
    rounds, on the spec's lab runner when it names one (`<role>@<name>`, note 142). A role the
    profile does not serve is left out: the lab runner's own refusal names it."""
    models = workspace.models
    agent = next((a for a in workspace.agents if a.id == spec.agent), None)
    modules = workspace.agent_roles(agent) if agent is not None else ()
    model = spec.layers.model
    options = (model.options or tuple(models.options.get(profile, {}))) if model is not None else ()
    customer = f"customer.{spec.department}"
    learners: list[str] = []
    if spec.layers.prompt is not None:
        learners.append("reflect.gepa")
    if spec.layers.harness is not None:
        learners.append("reflect.harness" if "reflect.harness" in models.roles else "reflect.gepa")
        learners.extend(r for r in ("reflect.code",) if r in models.roles)
    if spec.lab_runner is not None:
        learners = [option_role(role, spec.lab_runner) for role in learners]
    used = (
        *modules,
        *(option_role(role, option) for role in modules for option in options),
        *(
            (option_role(customer, member) for member in spec.customers.pool)
            if spec.customers.pooled
            else (customer,)
        ),
        *dict.fromkeys(learners),
    )
    rows = {r.role: r for r in role_prices(workspace, profile) if isinstance(r, RolePrice)}
    prices = workspace.prices
    runners = models.lab_runners.get(profile, {})
    found: list[RoleCost] = []
    for role in used:
        row = rows.get(role)
        if row is None:
            continue
        hosted = prices.hosted_equivalents.get(row.model) if prices is not None else None
        runner = runners.get(spec.lab_runner or "") if role in learners else None
        backend = models.backends.get(runner.backend) if runner is not None else None
        kind = backend.kind if backend is not None else None
        found.append(
            RoleCost(
                role=role,
                model=row.model,
                priced=row.price is not None,
                hosted=hosted if prices is not None and hosted in prices.models else None,
                kind=(
                    "harness"
                    if kind == "agent_harness"
                    else "api"
                    if kind == "anthropic"
                    else "model"
                ),
            )
        )
    return tuple(found)


def profile_refusals(workspace: Workspace, loaded: LoadedComparison, profile: str) -> Problems:
    """What the run's profile refuses of the spec (B145.1, B145.2): an undeclared lab runner,
    naming those the profile declares, and budgets in euros that would never bind."""
    return profile_problems(
        loaded.spec,
        f"{EXPERIMENTS}/{loaded.name}.yaml",
        profile=profile,
        lab_runners=tuple(workspace.models.lab_runners.get(profile, {})),
        roles=role_costs(workspace, loaded.spec, profile),
    )


def seed_states(
    settings: Settings, loaded: LoadedComparison, *, simulated: bool
) -> dict[int, ComparisonState]:
    """Each declared seed's run as its log holds it, for the seeds that registered."""
    found: dict[int, ComparisonState] = {}
    for seed in loaded.spec.seeds:
        run_id = comparison_run_name(loaded.name, seed, simulated=simulated)
        state = fold_comparison(event_store(settings, run_id).read())
        if state.registration is not None:
            found[seed] = state
    return found


def next_seed(settings: Settings, loaded: LoadedComparison) -> int | None:
    """The seed a submission runs (design note 145, default 6): of the seeds the spec declares,
    the first whose run has not claimed yet, so one registered run is submitted at a time;
    none when every declared seed has. A spec that declares none runs seed 0, as before."""
    declared = loaded.spec.seeds
    if not declared:
        return 0
    for seed in declared:
        run_id = comparison_run_name(loaded.name, seed)
        if fold_comparison(event_store(settings, run_id).read()).claimed is None:
            return seed
    return None


def run_settings(settings: Settings, spec: ComparisonSpec) -> Settings:
    """The settings a comparison's run plays under (design note 145): every learner on the
    spec's lab runner (B145.2), and the meter on its cost axis (B145.1)."""
    return dataclasses.replace(settings, lab_runner=spec.lab_runner, cost_axis=spec.cost_axis)


@dataclass(frozen=True, slots=True)
class Constitution:
    """The human-owned files a registration reads: the threshold calibrated for the spec's
    design (`constitution/<calibration>.yaml`), the utility and the condition settings."""

    calibration: Calibration
    utility: UtilityManifest
    conditions: ConditionSettings


def _yaml(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None


def constitution(settings: Settings, spec: ComparisonSpec) -> Constitution | Problems:
    folder = settings.root / settings.workspace.habitat.constitution
    name = f"{spec.calibration}.yaml"
    data = _yaml(folder / name)
    calibration = (
        load_calibration(data, name)
        if data is not None
        else (
            Problem(
                code="missing_file",
                message=f"missing constitution/{name}: the threshold calibrated for this design "
                "(scripts/calibrate_comparison.py; design note 105, B105.3)",
                file=name,
            ),
        )
    )
    utility = load_utility(_yaml(folder / UTILITY_FILE), UTILITY_FILE)
    try:
        conditions: ConditionSettings | Problems = conditions_settings(settings)
    except BaselineError as error:
        conditions = (Problem(code="invalid_field", message=str(error)),)
    found = tuple(
        p for part in (calibration, utility, conditions) if isinstance(part, tuple) for p in part
    )
    if (
        found
        or isinstance(calibration, tuple)
        or isinstance(utility, tuple)
        or isinstance(conditions, tuple)
    ):
        return found
    return Constitution(calibration=calibration, utility=utility, conditions=conditions)


# --- What an executor does for the runner ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConditionTask:
    """A held-out task the condition measured: its block, its first episode (the pair, note
    105 §4) with its verdict (none: ungradable) and cost, and every gradable repeat's pass.
    `repeats` holds every repeat's episode, verdict and cost: under a crossed pool a
    candidate pairs with the repeat on its drawn member (note 122 §2)."""

    department: str
    task_id: str
    block: int
    episode: str
    passed: bool | None
    usd: float | None
    outcomes: tuple[bool, ...]
    repeats: Mapping[int, tuple[str, bool | None, float | None]] = field(
        default_factory=lambda: dict[int, tuple[str, bool | None, float | None]]()
    )

    def at(self, repeat: int) -> tuple[str, bool | None, float | None]:
        """The episode, verdict and cost of `repeat`; the first episode's for repeat 0."""
        return self.repeats.get(repeat, (self.episode, self.passed, self.usd))


@dataclass(frozen=True, slots=True)
class Resolved:
    """What phase 0 resolves from the pinned baseline version and phase 1 reads of its
    condition: the frozen baseline's configuration, the split lock's digest, the held-out
    draw, the condition's held-out tasks, its reading against the fingerprint observed now,
    the versions adopted after the pinned one, an episode's estimate, the condition's spend
    and the runs its episodes were played in, and the model options of the profile."""

    baseline: PinnedBaseline
    configuration: LabConfig
    lock: str
    draw: PoolDraw
    department: str
    tasks: Mapping[str, ConditionTask]
    reading: ConditionReading
    newer: tuple[int, ...]
    episode_usd: float
    condition_usd: float
    condition_runs: tuple[str, ...]
    options: tuple[str, ...]
    index: ConditionIndex | None = None
    # Design note 122 §2: the baseline lineage's customer pool, which the spec must repeat.
    customers: Customers = field(default_factory=Customers)


@dataclass(frozen=True, slots=True)
class LayerRequest:
    """One layer's optimisation (phase 2): where it starts (always the frozen baseline), its
    budget in dollars, the meter's work units its spend is read from (its round's name, or the
    frontier's work), its seed, an episode's estimate, the profile's model options and the
    utility the frontier picks by."""

    layer: ComparisonLayer
    start: LabConfig
    usd: float
    round: str
    works: tuple[str, ...]
    seed: int
    episode_usd: float
    options: tuple[str, ...]
    utility: UtilityManifest
    lock: str


@dataclass(frozen=True, slots=True)
class LayerResult:
    """A layer's frozen candidate, or none; why, and the meter's refusal that stopped it."""

    candidate: LabConfig | None
    note: str = ""
    stopped: str | None = None
    # Design note 145: the tokens the round's learner reported using, and those of them that
    # carry no price (a local agent harness as the lab runner: counted, never charged).
    learner_tokens: int = 0
    learner_unpriced: int = 0


@dataclass(frozen=True, slots=True)
class Play:
    """One held-out episode the runner asks for: a configuration (a candidate's, a cell's or
    the baseline's) on a task, under a name the run reuses when it is started again."""

    label: str
    config: LabConfig
    department: str
    task_id: str
    seed: int
    name: str
    work: str
    # Design note 122 §2: the simulator pool's member the episode meets; none, the profile's.
    member: str | None = None


@dataclass(frozen=True, slots=True)
class PlayedEpisode:
    play: Play
    episode_id: str
    passed: bool | None
    usd: float | None
    # Design note 145 (B145.4): whether the task's gold makes a write, from the grader's
    # report; none when it does not say.
    write_required: bool | None = None


@dataclass(frozen=True, slots=True)
class Played:
    """The episodes that finished; `stopped` names the meter's refusal that cut the rest."""

    episodes: tuple[PlayedEpisode, ...]
    stopped: str = ""


class Executor(Protocol):
    run_id: str
    meter: RunMeter
    synthetic: bool

    def resolve(self, version: int | None) -> Resolved: ...

    def baselines(self) -> EventStore: ...

    def start(self, resolved: Resolved) -> None: ...

    def optimise(self, request: LayerRequest) -> LayerResult: ...

    def play(self, plays: Sequence[Play]) -> Played: ...


def _relabelled(spend: SpendTotal, purpose: SpendPurpose) -> SpendTotal:
    """A partial meter counts an archive's spend as evaluation whatever its work (note 103
    §4); a comparison's work units name their purpose, so they relabel it."""
    return spend.model_copy(update={"by_purpose": {purpose: spend.usd} if spend.usd > 0 else {}})


# --- The runner -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ComparisonResult:
    run: str
    report: str
    path: Path
    state: ComparisonState


def _refuse(problems: Problems | str) -> NoReturn:
    text = problems if isinstance(problems, str) else "\n".join(p.render() for p in problems)
    raise ComparisonRefusedError(text)


def layer_round(layer: ComparisonLayer, seed: int) -> str:
    """A prompt or harness round's name in the run, the same in every attempt so the round
    replays what an interrupted attempt ran (note 072)."""
    return f"cmp-s{seed}-{layer}"


def _works(layer: ComparisonLayer, seed: int) -> tuple[str, ...]:
    return (FRONTIER_WORK,) if layer == "model" else (layer_round(layer, seed),)


def _play_name(*parts: object) -> str:
    """The name every attempt of one held-out episode shares (note 069)."""
    return "cmp-" + sha256_hex(canonical_json([str(p) for p in parts]))[:16]


@dataclass
class _Comparison:
    settings: Settings
    loaded: LoadedComparison
    seed: int
    executor: Executor
    rules: Constitution
    resolved: Resolved
    registration: Registration
    progress: Progress
    earlier_usd: float = 0.0
    stopped: str = ""

    @property
    def run_id(self) -> str:
        return self.executor.run_id

    @property
    def spec(self) -> ComparisonSpec:
        return self.loaded.spec

    @property
    def rate(self) -> float:
        return self.spec.budget.usd_per_eur

    @property
    def meter(self) -> RunMeter:
        return self.executor.meter

    def log(self) -> Log:
        return event_store(self.settings, self.run_id).read()

    def state(self) -> ComparisonState:
        return fold_comparison(self.log())

    def append(self, *payloads: Payload) -> None:
        store = ensure_run(self.settings, self.run_id, self.seed)
        store.append_due(_due(payloads), COMPARISON, _now())

    # --- Budgets ------------------------------------------------------------------------

    def caps(self, scope: Cap | None = None) -> None:
        """The run's cap (its spend before this attempt counted when the meter is partial) and
        the scope of the phase's own budget, if any (note 103 §8)."""
        run = Cap(
            name="run", cap=self.spec.budget.eur * self.rate, headroom=HEADROOM,
            others=round(self.earlier_usd, 9),
        )  # fmt: skip
        self.meter.caps = (run,) if scope is None else (run, scope)

    def scope(
        self, usd: float, units: Units, before: float = 0.0, name: ScopeName = "layer"
    ) -> Cap:
        """A part of the run with its own budget, a layer's or the evaluation's (note 103 §8).
        It counts its own work only: what the meter read for the rest of the run is taken off,
        and what the part spent before (its units on the meter, else what earlier attempts
        recorded) is added."""
        total = self.meter.read().total_usd
        own = before if self.meter.partial else self.meter.spend(units).usd
        return Cap(name=name, cap=usd, headroom=HEADROOM, others=round(own - total, 9))

    def spend(self, units: Units, purpose: SpendPurpose) -> SpendTotal:
        found = self.meter.spend(units)
        return _relabelled(found, purpose) if self.meter.partial else found

    def admit(self, work: str, estimate: float, what: str) -> str:
        """Admission of `what` against the run's budgets: empty when admitted, the refusal's
        text when a budget cannot hold it; any other refusal is a person's to look at."""
        admission = self.meter.admit(work, None, estimate)
        if admission.admitted:
            return ""
        if admission.cause == "meter":
            return f"{what} does not fit: {admission.text}"
        raise ComparisonInterruptedError(f"{what}: {admission.text} (design note 103)")

    # --- Phase 0 and 1 ------------------------------------------------------------------

    def record_registration(self, recorded: ComparisonState) -> None:
        if recorded.registered is not None:
            return
        digest = registration_digest(self.registration)
        registered = ComparisonRegistered(
            experiment=self.loaded.name, seed=self.seed,
            registration=self.registration.model_dump(mode="json"), digest=digest,
        )  # fmt: skip
        started = ExperimentStarted(
            experiment=self.loaded.name, arm=COMPARISON_ARM, seed=self.seed,
            spec=self.loaded.digest, overrides={"registration": digest},
        )  # fmt: skip
        store = ensure_run(self.settings, self.run_id, self.seed)
        store.append_due(
            lambda log: (
                ()
                if any(isinstance(e.payload, ComparisonRegistered) for e in log)
                else (started, registered)
            ),
            COMPARISON,
            _now(),
        )
        self.progress(f"registered {digest} (design note 105, B105.2)")

    def read_condition(self) -> None:
        """Phase 1 (B119.3): a flag the reading raises is recorded in the baselines log; a
        flagged condition plays nothing more until a person decides (a run that claimed
        already plays nothing more anyway)."""
        reading = self.resolved.reading
        flag = reading.flag
        if flag is not None:
            self.executor.baselines().append_due(
                lambda log: (
                    ()
                    if any(
                        isinstance(e.payload, ConditionFlagged) and e.payload == flag for e in log
                    )
                    else (flag,)
                ),
                SYSTEM,
                _now(),
            )
        for notice in reading.notices:
            self.progress(f"condition {reading.condition}: {notice}")
        if reading.flagged and self.state().claimed is None:
            _refuse(
                f"condition {reading.condition} is flagged ({', '.join(reading.flagged)}): claims "
                "against it are refused, so the run plays nothing more until a person records a "
                "new scan or a waiver (design note 119, B119.3)"
            )

    # --- Phase 2 ------------------------------------------------------------------------

    def optimise(self) -> None:
        for planned in self.registration.layers:
            layer = planned.layer
            if layer in self.state().frozen:
                continue
            works = _works(layer, self.seed)
            usd = planned.eur * self.rate
            self.caps(self.scope(usd, Units(works=works)))
            request = LayerRequest(
                layer=layer, start=self.registration.start, usd=usd,
                round=layer_round(layer, self.seed), works=works, seed=self.seed,
                episode_usd=self.resolved.episode_usd, options=self.resolved.options,
                utility=self.rules.utility, lock=self.resolved.lock,
            )  # fmt: skip
            self.progress(f"{layer}: optimising from the frozen baseline, €{planned.eur:g}")
            self.layer_started(layer)
            try:
                found = self.executor.optimise(request)
            except LayerFailedError as failed:
                found = LayerResult(candidate=None, note=f"the {layer} optimiser failed: {failed}")
            candidate = found.candidate if found.candidate != request.start else None
            note = found.note or ("" if candidate else f"the {layer} optimiser proposed nothing")
            spend = self.spend(Units(works=works), "discovery")
            if self.meter.partial and found.learner_tokens:
                # Without the stream no record holds the learner's tokens: its own count does.
                spend = spend.model_copy(
                    update={
                        "tokens": spend.tokens + found.learner_tokens,
                        "unpriced_tokens": spend.unpriced_tokens + found.learner_unpriced,
                    }
                )
            self.append(
                CandidateFrozen(
                    layer=layer, candidate=candidate, spend=spend, round=request.round, note=note
                )
            )
            self.progress(
                f"{layer}: {'none' if candidate is None else 'candidate frozen'}, "
                f"€{spend.usd / self.rate:.4f}{f' ({note})' if note else ''}"
            )
        self.caps()

    def layer_started(self, layer: ComparisonLayer) -> None:
        """Design note 145: the layer's optimiser starts, recorded before its first learner
        call, with the lab runner that writes a round's change (the model layer's frontier has
        no learner). Recorded once: a run started again mid-layer keeps the first."""
        spec = self.spec
        started = ComparisonLayerStarted(
            layer=layer, agent=spec.agent, department=spec.department,
            lab_runner=spec.lab_runner if layer != "model" else None,
        )  # fmt: skip
        ensure_run(self.settings, self.run_id, self.seed).append_due(
            lambda log: (
                ()
                if any(
                    isinstance(e.payload, ComparisonLayerStarted) and e.payload.layer == layer
                    for e in log
                )
                else (started,)
            ),
            COMPARISON,
            _now(),
        )

    # --- Phase 3 ------------------------------------------------------------------------

    def evaluation_scope(self) -> None:
        state = self.state()
        before = sum(b.spend.usd for b in (*state.blocks, *state.cells))
        units = Units(works=(HELD_OUT_WORK, SENTINEL_WORK))
        self.caps(
            self.scope(self.spec.budget.evaluation_eur * self.rate, units, before, "evaluation")
        )

    def measure(self) -> None:
        if self.state().claimed is not None:
            return
        self.evaluation_scope()
        self.stopped = self.sentinel() or self.blocks()
        if self.stopped:
            self.progress(f"phase 3 ends early: {self.stopped}")
        self.caps()

    def sentinel_tasks(self, count: int) -> tuple[str, ...]:
        """`count` measured held-out tasks drawn at random with the run's seed (B119.11
        assumes them random); a draw smaller than `count` is drawn again."""
        tasks = sorted(t for t, found in self.resolved.tasks.items() if found.outcomes)
        if not tasks:
            return ()
        ordered = sorted(tasks, key=lambda t: (uniform(self.seed, "sentinel", self.run_id, t), t))
        return tuple(ordered[i % len(ordered)] for i in range(count))

    def sentinel(self) -> str:
        """The sentinel's replays of the baseline (note 119): the run's spend, under its
        evaluation budget; their drift pools with every experiment's (B119.11)."""
        store = self.executor.baselines()
        condition = self.registration.baseline.condition
        recorded = {
            e.payload.episode_id
            for e in store.read()
            if isinstance(e.payload, SentinelRecorded)
            and (e.payload.run, e.payload.condition) == (self.run_id, condition)
        }
        repeats = self.rules.conditions.repeats
        plays = [
            Play(
                label="sentinel",
                config=self.registration.start,
                department=self.resolved.tasks[task].department,
                task_id=task,
                seed=repeats + index,
                name=_play_name(self.run_id, "sentinel", index, task),
                work=SENTINEL_WORK,
                member=condition_member(self.registration.customers, repeats + index),
            )
            for index, task in enumerate(
                self.sentinel_tasks(self.rules.conditions.sentinel_episodes)
            )
        ]
        plays = [p for p in plays if not any(e.startswith(f"{p.name}-") for e in recorded)]
        if not plays:
            return ""
        refused = self.admit(
            SENTINEL_WORK, len(plays) * self.resolved.episode_usd, "the sentinel's replays"
        )
        if refused:
            return refused
        played = self.executor.play(plays)
        found = [
            SentinelRecorded(
                condition=condition,
                run=self.run_id,
                department=e.play.department,
                task_id=e.play.task_id,
                episode_id=e.episode_id,
                passed=e.passed,
                condition_passed=self.resolved.tasks[e.play.task_id].outcomes,
            )
            for e in played.episodes
            if e.passed is not None
        ]
        if found:
            store.append_due(_due(tuple(found)), COMPARISON, _now())
        self.flag_drift()
        self.progress(
            f"sentinel: {sum(s.passed for s in found)}/{len(found)} baseline replays passed"
        )
        return played.stopped

    def condition_key(self) -> ConditionKey:
        pinned = self.registration.baseline
        return ConditionKey(
            behaviour_id=pinned.behaviour_id, profile=pinned.profile,
            customers=self.registration.customers,
        )  # fmt: skip

    def flag_drift(self) -> None:
        """B119.11: an alarm on the pooled drift flags the condition for a person."""
        store = self.executor.baselines()
        log = store.read()
        pinned = self.registration.baseline
        drift = drift_estimate(
            (e.payload for e in log if isinstance(e.payload, SentinelRecorded)),
            condition=pinned.condition,
            tolerance=self.rules.conditions.drift_tolerance,
        )
        status = condition_status(log, self.condition_key())
        if not drift.alarm or SENTINEL_FIELD in (*status.flagged, *status.waived):
            return
        flag = ConditionFlagged(
            condition=pinned.condition, fields=(SENTINEL_FIELD,), change="ask",
            text=f"the sentinel's drift [{drift.low:+.3f}, {drift.high:+.3f}] excludes every "
            f"drift within {drift.tolerance:g}: a person records a new scan or a waiver",
        )  # fmt: skip
        store.append(flag, SYSTEM, _now())
        self.progress(f"condition {pinned.condition}: {flag.text}")

    def look(self, number: int) -> None:
        """Each block's use is a look on the condition's draw (B119.6): past the look limit a
        person approves one more look (their own `BlockLooked`) or tops up fresh tasks."""
        store = self.executor.baselines()
        digest = self.registration.draw.digest
        looked = [e.payload for e in store.read() if isinstance(e.payload, BlockLooked)]
        if any((x.draw, x.block, x.run) == (digest, number, self.run_id) for x in looked):
            return
        found = look(
            looked, draw=digest, block=number, run=self.run_id,
            limit=self.rules.conditions.look_limit,
        )  # fmt: skip
        match found:
            case BlockLooked():
                store.append_due(
                    lambda log: (
                        ()
                        if any(
                            isinstance(e.payload, BlockLooked)
                            and (e.payload.draw, e.payload.block, e.payload.run)
                            == (digest, number, self.run_id)
                            for e in log
                        )
                        else (found,)
                    ),
                    COMPARISON,
                    _now(),
                )
            case LookNeedsPerson() | TopUp():
                raise ComparisonInterruptedError(
                    f"block {number} of draw {digest} has had {found.looks} looks, its limit of "
                    f"{found.limit}: a person approves one more look (a `BlockLooked` of theirs "
                    f"for run {self.run_id}) or tops up the condition with fresh tasks (design "
                    "note 119, B119.6)"
                )

    def decide(self, number: int) -> None:
        """The block's rule after block `number` for every candidate still running (B105.7);
        the same counts decide alike, so a run started again records no stop twice."""
        state = self.state()
        for layer in running(state):
            stop = arm_stop(self.registration, layer, number, arm_counts(state.blocks, layer))
            if stop is not None:
                self.append(stop)
                self.progress(
                    f"{layer}: {stop.decision} after block {number} ({stop.tasks} tasks, "
                    f"wins {stop.wins}, losses {stop.losses}, P(better) {stop.p_better:.3f})"
                )

    def block_plays(self, number: int, labels: Mapping[str, LabConfig]) -> list[Play]:
        """Every configuration on each gradable task of the block, once (B105.6), seeded as
        the condition's episode it pairs with: the first, or under a crossed pool the repeat
        on the task's drawn member (B122.15)."""
        found = {t: pairing(self.registration, t) for t in self.registration.draw.blocks[number]}
        tasks = [
            t
            for t in self.registration.draw.blocks[number]
            if t in self.resolved.tasks
            and self.resolved.tasks[t].at(found[t].repeat)[1] is not None
        ]
        return [
            Play(
                label=label,
                config=config,
                department=self.resolved.tasks[task].department,
                task_id=task,
                seed=found[task].seed,
                name=_play_name(self.run_id, number, label, task),
                work=HELD_OUT_WORK,
                member=found[task].member,
            )
            for label, config in labels.items()
            for task in tasks
        ]

    def block_started(self, number: int, labels: Mapping[str, LabConfig], tasks: int) -> None:
        """Design note 145: the block starts, recorded before its first episode: its number in
        the recorded order, how many blocks the cap allows, the tasks it plays and the layers
        whose candidates play it (a factorial's cells: the layers they compose). Recorded once:
        a block started again after an interruption keeps the first."""
        rule = self.registration.rule
        layers: tuple[ComparisonLayer, ...] = tuple(
            planned.layer
            for planned in self.registration.layers
            if any(planned.layer in cell_layers(label) for label in labels)
        )
        started = ComparisonBlockStarted(
            block=number, blocks=rule.cap // rule.block, tasks=tasks, layers=layers
        )
        ensure_run(self.settings, self.run_id, self.seed).append_due(
            lambda log: (
                ()
                if any(
                    isinstance(e.payload, ComparisonBlockStarted) and e.payload.block == number
                    for e in log
                )
                else (started,)
            ),
            COMPARISON,
            _now(),
        )

    def play_block(self, number: int, labels: Mapping[str, LabConfig]) -> str:
        """One block: its look, its admission, its episodes, and the pairs recorded with
        their spend; the refusal's text when a budget cut it (nothing recorded then)."""
        self.look(number)
        plays = self.block_plays(number, labels)
        estimate = len(plays) * self.resolved.episode_usd
        refused = self.admit(HELD_OUT_WORK, estimate, f"block {number}")
        if refused:
            return refused
        self.block_started(number, labels, len(plays) // max(len(labels), 1))
        played = self.executor.play(plays)
        if played.stopped:
            return played.stopped
        tasks = self.resolved.tasks
        paired = {
            e.play.task_id: tasks[e.play.task_id].at(
                pairing(self.registration, e.play.task_id).repeat
            )
            for e in played.episodes
        }
        pairs = tuple(
            ComparisonPair(
                layer=e.play.label,
                department=e.play.department,
                task_id=e.play.task_id,
                candidate_episode=e.episode_id,
                candidate_passed=e.passed,
                condition_episode=paired[e.play.task_id][0],
                condition_passed=bool(paired[e.play.task_id][1]),
                candidate_usd=e.usd,
                condition_usd=paired[e.play.task_id][2],
                member=e.play.member,
                write_required=e.write_required,
            )
            for e in played.episodes
            if e.passed is not None
        )
        spend = self.spend(Units(prefixes=tuple(p.name for p in plays)), "evaluation")
        self.append(ComparisonBlockPlayed(block=number, pairs=pairs, spend=spend))
        passed = {
            label: sum(p.candidate_passed for p in pairs if p.layer == label) for label in labels
        }
        self.progress(
            f"block {number}: "
            + ", ".join(
                f"{label} {n}/{len(plays) // max(len(labels), 1)}" for label, n in passed.items()
            )
            + f"; ${spend.usd:.4f}"
        )
        return ""

    def blocks(self) -> str:
        state = self.state()
        if state.blocks:
            self.decide(state.blocks[-1].block)
        while True:
            state = self.state()
            playing = running(state)
            if not playing:
                return ""
            number = next_block_number(self.registration, state.played)
            if number is None:
                return "the held-out draw is used up"
            labels: dict[str, LabConfig] = {}
            for layer in playing:
                found = state.frozen[layer].candidate
                assert found is not None, "a running layer froze a candidate"
                labels[layer] = found
            refused = self.play_block(number, labels)
            if refused:
                return refused
            self.decide(number)

    # --- Phase 4 ------------------------------------------------------------------------

    def handoffs(self) -> dict[str, bool]:
        runs = (self.run_id, *self.resolved.condition_runs)
        return logged_handoffs(self.settings, runs)

    def claim(self) -> None:
        state = self.state()
        if state.claimed is None:
            baselines = self.executor.baselines().read()
            status = condition_status(baselines, self.condition_key())
            index = self.resolved.index
            order = pair_order_problems(index, candidate_episodes(self.log())) if index else ()
            refused = (*claim_problems(status), *order)
            found = claims(
                state, refused=refused, utility=self.rules.utility, handoffs=self.handoffs()
            )
            self.append(found)
            for claim in found.claims:
                self.progress(f"{claim.layer}: {claim.kind}; {claim.text}")
            state = self.state()
        if state.handover is None:
            handed = comparison_handover(self.log(), state)
            self.append(HandOverRecorded(handover=handed.model_dump(mode="json")))

    # --- The factorial ------------------------------------------------------------------

    def factorial(self) -> None:
        """The frozen candidates' 2^k cells (note 105 §6) on every fresh block left, as far
        as the evaluation budget holds them, in one window."""
        built = factorial_cells(self.state())
        problems = tuple(c for c in built if isinstance(c, Problem))
        if problems:
            _refuse(problems)
        cells = tuple(c for c in built if isinstance(c, Cell))
        labels = {
            cell_label(cell.layers): cell_config(self.registration.start, cell.changes)
            for cell in cells
        }
        self.evaluation_scope()
        played_any = bool(self.state().cells)
        while True:
            number = next_block_number(self.registration, self.state().played)
            if number is None:
                break
            refused = self.play_block(number, labels)
            if refused:
                self.progress(f"the factorial stops: {refused}")
                break
            played_any = True
        self.caps()
        if not played_any:
            _refuse(
                "no fresh held-out block is left for the factorial, or the evaluation budget "
                "cannot hold one: a person tops up the condition's draw (design note 105 §6)"
            )


def logged_measures(settings: Settings, runs: Sequence[str]) -> dict[str, EpisodeMeasure]:
    """Each episode's seconds and tokens, from the logs of the runs that played it (design
    note 145): the comparison's own run and the runs of its baseline condition."""
    found: dict[str, EpisodeMeasure] = {}
    for run in dict.fromkeys(runs):
        found |= episode_measures(event_store(settings, run).read())
    return found


def logged_handoffs(settings: Settings, runs: Sequence[str]) -> dict[str, bool]:
    """Whether each episode handed off, from the logs of the runs that played it."""
    found: dict[str, bool] = {}
    for run in dict.fromkeys(runs):
        for envelope in event_store(settings, run).read():
            done = envelope.payload
            if isinstance(done, EpisodeCompleted) and done.episode_id is not None:
                found[done.episode_id] = bool(done.handed_off)
    return found


def _recorded_usd(state: ComparisonState) -> float:
    return _recorded(state).usd


def _recorded(state: ComparisonState) -> SpendTotal:
    """What the run's log records it spent: each layer's and each block's spend."""
    found = SpendTotal()
    for spend in (
        *(f.spend for f in state.frozen.values()),
        *(b.spend for b in (*state.blocks, *state.cells)),
    ):
        found = _plus(found, spend)
    return found


def run_comparison(
    settings: Settings,
    loaded: LoadedComparison,
    seed: int,
    executor: Executor,
    *,
    factorial: bool = False,
    progress: Progress = _silent,
) -> ComparisonResult:
    """One seed's comparison run (module docstring), resumed from its log; with `factorial`,
    the factorial's window after the claims."""
    spec = loaded.spec
    profile = (spec.profile or settings.profile) if executor.synthetic else settings.profile
    refusals = profile_refusals(settings.workspace, loaded, profile)
    if not executor.synthetic:
        # B145.3: a synthetic world serves no model, so it has no rung to be on.
        file = f"{EXPERIMENTS}/{loaded.name}.yaml"
        refusals = (*refusals, *ladder_refusals(settings, spec, file, profile))
    if refusals:
        _refuse(refusals)
    rules = constitution(settings, spec)
    if isinstance(rules, tuple):
        _refuse(rules)
    recorded = fold_comparison(event_store(settings, executor.run_id).read())
    earlier = recorded.registration
    if earlier is not None and earlier.spec_digest != loaded.digest:
        paths = registration_changes({"spec": earlier.spec}, {"spec": spec.model_dump(mode="json")})
        _refuse(
            changed_registration_text(
                executor.run_id, recorded.registered.digest if recorded.registered else "", paths
            )
        )
    resolved = executor.resolve(earlier.baseline.version if earlier is not None else None)
    registration = register(
        spec, experiment=loaded.name, seed=seed, spec_digest=loaded.digest,
        baseline=resolved.baseline, start=resolved.configuration, lock=resolved.lock,
        draw=resolved.draw, department=resolved.department, calibration=rules.calibration,
        utility=rules.utility, condition=_condition_document(rules.conditions),
        options=dict.fromkeys(_model_roles(spec), resolved.options),
        lineage_customers=resolved.customers,
    )  # fmt: skip
    if isinstance(registration, tuple):
        _refuse(registration)
    if earlier is not None and recorded.registered is not None:
        digest = registration_digest(registration)
        if digest != recorded.registered.digest:
            paths = registration_changes(
                recorded.registered.registration, registration.model_dump(mode="json")
            )
            _refuse(changed_registration_text(executor.run_id, recorded.registered.digest, paths))
    run = _Comparison(
        settings=settings, loaded=loaded, seed=seed, executor=executor, rules=rules,
        resolved=resolved, registration=registration, progress=progress,
        earlier_usd=_recorded_usd(recorded) if executor.meter.partial else 0.0,
    )  # fmt: skip
    executor.meter.estimate_usd = resolved.episode_usd
    run.record_registration(recorded)
    run.read_condition()
    executor.start(resolved)
    run.optimise()
    run.measure()
    run.claim()
    refused: ComparisonRefusedError | None = None
    if factorial:
        try:
            run.factorial()
        except ComparisonRefusedError as error:
            refused = error
    state = run.state()
    spend = (
        executor.meter.total()
        if not executor.meter.partial
        else _plus(_recorded(state), run.spend(Units(works=(SENTINEL_WORK,)), "evaluation"))
    )
    text = comparison_text(
        settings, executor.run_id, state, executor.baselines().read(),
        synthetic=executor.synthetic, reading=resolved.reading, spend=spend,
        condition_usd=resolved.condition_usd, stopped=run.stopped,
        handoffs=run.handoffs(),
        measures=logged_measures(settings, (executor.run_id, *resolved.condition_runs)),
    )  # fmt: skip
    path = write_report(settings, executor.run_id, text)
    if refused is not None:
        raise refused
    return ComparisonResult(run=executor.run_id, report=text, path=path, state=state)


def _model_roles(spec: ComparisonSpec) -> tuple[str, ...]:
    return spec.layers.model.roles if spec.layers.model is not None else ()


def _plus(a: SpendTotal, b: SpendTotal) -> SpendTotal:
    purposes = dict(a.by_purpose)
    for purpose, usd in b.by_purpose.items():
        purposes[purpose] = round(purposes.get(purpose, 0.0) + usd, 6)
    families = dict(a.by_family)
    for family, usd in b.by_family.items():
        families[family] = round(families.get(family, 0.0) + usd, 6)
    return SpendTotal(
        usd=round(a.usd + b.usd, 6), tokens=a.tokens + b.tokens,
        unpriced_tokens=a.unpriced_tokens + b.unpriced_tokens, by_family=families,
        by_purpose=purposes,
    )  # fmt: skip


def _condition_document(conditions: ConditionSettings) -> dict[str, JsonValue]:
    return {
        "sentinel_episodes": conditions.sentinel_episodes,
        "drift_tolerance": conditions.drift_tolerance,
        "look_limit": conditions.look_limit,
        "repeats": conditions.repeats,
    }


# --- The report -----------------------------------------------------------------------------


def model_options(settings: Settings, spec: ComparisonSpec) -> tuple[str, ...]:
    """The model layer's options: those its file's models and reasoning levels resolved to
    (note 123); a spec built in code without them searches every option of the profile."""
    model = spec.layers.model
    if model is not None and model.options:
        return model.options
    return tuple(settings.workspace.models.options.get(settings.profile, {}))


def write_report(settings: Settings, run_id: str, text: str) -> Path:
    folder = settings.data_dir / run_id / REPORT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / REPORT_FILE
    path.write_text(text, encoding="utf-8")
    return path


def _runs_reading(settings: Settings) -> dict[str, ComparisonState]:
    """Every comparison run in the data directory, by run."""
    stores = stores_of(settings)
    found: dict[str, ComparisonState] = {}
    for run in sorted(n for n in stores.runs.names() if fnmatchcase(n, COMPARISON_RUNS)):
        log = stores.runs.log(run)
        if log is None:
            continue
        try:
            state = fold_comparison(log.read())
        except (StoreError, ValueError):
            continue  # a run that does not load is not this report's to read
        if state.registration is not None:
            found[run] = state
    return found


def comparison_text(
    settings: Settings,
    run_id: str,
    state: ComparisonState,
    baselines: Log,
    *,
    synthetic: bool,
    reading: ConditionReading | None,
    spend: SpendTotal,
    condition_usd: float,
    stopped: str = "",
    handoffs: Mapping[str, bool] | None = None,
    measures: Mapping[str, EpisodeMeasure] | None = None,
) -> str:
    """The report of a run's log (B105.14, B119.10, B119.15, B119.16): the versions adopted
    after the pinned one, as the baselines log holds them now; the amortised share of the
    condition's spend over every run that registered on it; the experiment's other
    registrations; the baseline condition's U on the tasks played."""
    registration = state.registration
    assert registration is not None, "a registered run"
    pinned = registration.baseline
    found = lineage(baselines, pinned.name)
    versions = found.versions if not isinstance(found, tuple) else ()
    newer = tuple(v.number for v in versions if v.number > pinned.version)
    runs = _runs_reading(settings)
    users = {
        run: (spend.usd if run == run_id else _recorded_usd(found))
        for run, found in runs.items()
        if found.registration is not None
        and found.registration.baseline.condition == pinned.condition
    }
    users[run_id] = spend.usd
    share = next((s for s in amortised_share(condition_usd, users) if s.run == run_id), None)
    others = tuple(
        (run, found.registered.digest)
        for run, found in runs.items()
        if run != run_id
        and found.registered is not None
        and found.registration is not None
        and found.registration.experiment == registration.experiment
    )
    pairs = [p for b in state.blocks for p in b.pairs]
    base: dict[str, float] = {}
    if pairs:
        unique = {p.task_id: p for p in pairs}
        utility = UtilityManifest.model_validate(registration.utility)
        _, base = utilities(
            tuple(unique.values()), utility, usd_per_eur=registration.usd_per_eur,
            handoffs=handoffs or {},
        )  # fmt: skip
    # The drift pools every sentinel replay so far, this run's included (B119.11); flags and
    # waivers are the baselines log's now.
    tolerance = registration.condition.get("drift_tolerance")
    drift = drift_estimate(
        (e.payload for e in baselines if isinstance(e.payload, SentinelRecorded)),
        condition=pinned.condition,
        tolerance=float(tolerance) if isinstance(tolerance, int | float) else DRIFT_TOLERANCE,
    )
    status = condition_status(
        baselines,
        ConditionKey(
            behaviour_id=pinned.behaviour_id, profile=pinned.profile,
            customers=registration.customers,
        ),
    )  # fmt: skip
    current = ConditionReading(
        condition=pinned.condition,
        changes=reading.changes if reading is not None else {},
        flagged=status.flagged,
        waived=status.waived,
        drift=drift,
        notices=reading.notices if reading is not None else (),
    )
    context = ReportContext(
        run=run_id, profile=pinned.profile, synthetic=synthetic,
        publishable=not synthetic and publishable(pinned.profile), reading=current,
        fingerprint=reading is not None,
        newer=tuple(newer), spend=spend, condition_usd=condition_usd, share=share,
        registrations=others, baseline_utility=base, stopped=stopped,
        context_tokens=_context_tokens(settings, state), episodes=dict(measures or {}),
    )  # fmt: skip
    return render_comparison(state, context)


def _context_tokens(settings: Settings, state: ComparisonState) -> dict[str, dict[str, int]]:
    """The baseline's context and each frozen candidate's that differs from it, by section
    (design note 107 §8); a context the artefact store does not hold (the synthetic world's)
    is left out."""
    registration = state.registration
    assert registration is not None
    owners = {"baseline": registration.start.context} | {
        layer: frozen.candidate.context
        for layer, frozen in state.frozen.items()
        if frozen.candidate is not None and frozen.candidate.context != registration.start.context
    }
    found: dict[str, dict[str, int]] = {}
    for owner, artefact in owners.items():
        try:
            found[owner] = section_tokens(get_context(artefact_store(settings), artefact))
        except (ArtefactError, StoreError, OSError, ValueError):
            continue
    return found


def comparison_report(
    settings: Settings, loaded: LoadedComparison, seed: int, *, simulated: bool
) -> str | None:
    """`--report`: a recorded run's report, read from its log and the baselines log; none when
    the run was never registered. The fingerprint is not read again."""
    run_id = comparison_run_name(loaded.name, seed, simulated=simulated)
    state = fold_comparison(event_store(settings, run_id).read())
    registration = state.registration
    if registration is None:
        return None
    pinned = registration.baseline
    if simulated:
        executor = SyntheticComparison.open(settings, loaded, seed)
        baselines = event_store(settings, SYNTHETIC_BASELINES).read()
        condition_usd = executor.resolve(pinned.version).condition_usd
        runs: tuple[str, ...] = ()
    else:
        baselines = baselines_log(settings)
        index = condition_index(baselines, pinned.condition)
        condition_usd = index.spend_usd
        runs = tuple(
            dict.fromkeys(e.item.run for repeats in index.items.values() for e in repeats.values())
        )
    spend = _recorded(state)
    return comparison_text(
        settings, run_id, state, baselines, synthetic=simulated, reading=None, spend=spend,
        condition_usd=condition_usd, handoffs=logged_handoffs(settings, (run_id, *runs)),
        measures=logged_measures(settings, (run_id, *runs)),
    )  # fmt: skip


# --- The plan -------------------------------------------------------------------------------


def comparison_plan(
    settings: Settings,
    loaded: LoadedComparison,
    seed: int,
    *,
    simulated: bool,
    services: Registry | None = None,
    client: Client | None = None,
) -> tuple[str, ...]:
    """`--plan` (spends nothing, records nothing): the registration as far as it can be
    resolved now, the condition's coverage and shortfall with its estimated cost, each layer's
    budget and the evaluation budget with what they are estimated to buy. It calls no service
    but one: a lineage whose held-out tasks come from a pool needs the pool's listing, which
    only the env runtime holds, so with `services` the plan reads it (design note 145); without
    them it says to start it. A line starting "refused" is why no run can register as it is."""
    spec = loaded.spec
    rate = spec.budget.usd_per_eur
    run_id = comparison_run_name(loaded.name, seed, simulated=simulated)
    lines = [
        f"Layer comparison `{loaded.name}` on the "
        f"`{SYNTHETIC_PROFILE if simulated else settings.profile}` profile: agent {spec.agent}, "
        f"department {spec.department}, baseline `{spec.baseline}`; run {run_id}",
        f"Spec digest {loaded.digest}",
    ]
    profile = (spec.profile or settings.profile) if simulated else settings.profile
    refusals = profile_refusals(settings.workspace, loaded, profile)
    if not simulated:
        file = f"{EXPERIMENTS}/{loaded.name}.yaml"
        refusals = (*refusals, *ladder_refusals(settings, spec, file, profile))
    if refusals:
        lines.extend(f"refused: {p.render()}" for p in refusals)
        lines.append("Nothing was played or recorded.")
        return tuple(lines)
    rules = constitution(settings, spec)
    if isinstance(rules, tuple):
        lines.extend(f"refused: {p.render()}" for p in rules)
        return tuple(lines)
    rule = rule_for(spec, rules.calibration)
    if isinstance(rule, tuple):
        lines.extend(f"refused (B105.3): {p.render()}" for p in rule)
    else:
        lines.append(
            f"Rule: graduation at P(better) >= {rule.threshold:.6g} (constitution/"
            f"{spec.calibration}.yaml, {rules.calibration.digest}), blocks of {rule.block}, cap "
            f"{rule.cap} tasks, futility below {rule.futility:g}; Holm over "
            f"{spec.statistics.primary or ', '.join(spec.layers.chosen())} at alpha "
            f"{spec.statistics.alpha:g}; margin {spec.statistics.margin * 100:g} points"
        )
    episode_usd, options = _plan_condition(
        settings, loaded, seed, rules, lines, simulated=simulated, services=services,
        client=client,
    )  # fmt: skip
    lines.extend(
        cost_axis_lines(spec, profile=profile, roles=role_costs(settings.workspace, spec, profile))
    )
    lines.extend(_plan_budgets(spec, rules, episode_usd, options, rate))
    h, w = rules.utility.h, rules.utility.w
    lines.append(
        f"Utility: h €{h.eur:g} per failed case (€{h.low:g} to €{h.high:g}), w €{w.eur:g} per "
        f"person-minute (€{w.low:g} to €{w.high:g})"
    )
    lines.append("Nothing was played or recorded.")
    return tuple(lines)


def _plan_condition(
    settings: Settings,
    loaded: LoadedComparison,
    seed: int,
    rules: Constitution,
    lines: list[str],
    *,
    simulated: bool,
    services: Registry | None = None,
    client: Client | None = None,
) -> tuple[float, tuple[str, ...]]:
    """The baseline's version, the condition's coverage and the draw, as plan lines; returns
    an episode's estimate and the profile's model options."""
    spec = loaded.spec
    if simulated:
        resolved = SyntheticComparison.open(settings, loaded, seed).resolve(None)
        lines.append(
            f"Synthetic baseline `{spec.baseline}`, version 1 ({resolved.baseline.content_id}); "
            f"a synthetic condition of {len(resolved.tasks)} held-out tasks, always measured"
        )
        _draw_lines(lines, resolved.draw, resolved.lock)
        return resolved.episode_usd, resolved.options
    options = model_options(settings, spec)
    try:
        conditions, chosen = lineage_of(settings, spec.baseline)
    except BaselineError as error:
        # Design note 145: without its lineage no run registers; the refusal names the
        # lineage and the file a person adds it to.
        lines.append(f"refused: baseline `{spec.baseline}`: {error}")
        return 0.10, options
    try:
        log = baselines_log(settings)
        found = lineage(log, spec.baseline)
        versions = found.versions if not isinstance(found, tuple) else ()
        lock = split_lock(settings)
        lock_text = lock_digest(lock) if lock is not None else "missing"
        if not versions:
            drawn, needed = condition_tasks(settings, services, chosen, client)
            missing = coverage(
                ConditionIndex(condition="none yet"), needed, conditions.repeats,
                usd_per_episode=chosen.episode_usd,
            )  # fmt: skip
            lines.append(
                f"Baseline `{spec.baseline}`: no version adopted yet. A person adopts its first "
                f"(habitat baseline adopt {spec.baseline} --reason new_scan) before a run can "
                "register; --plan then pins it (design note 119)"
            )
            lines.append(
                f"Condition: none yet; it will need {len(missing.tasks_to_play)} tasks, "
                f"{len(missing.missing)} episodes, estimated ${missing.estimated_usd or 0.0:.2f} "
                f"at the baseline's prior of ${chosen.episode_usd:.2f} an episode, measured by a "
                f"person (habitat baseline measure {spec.baseline} --budget EUR); the run refuses "
                "phase 2 until it covers them (B119.2)"
            )
            _draw_lines(lines, drawn, lock_text)
            return chosen.episode_usd, options
        current = versions[-1]
        ref = condition_of(settings, services, spec.baseline, client=client)
        lines.append(
            f"Baseline `{spec.baseline}`: a run registers on version {current.number} "
            f"({current.content_id}); condition {ref.condition} on profile {settings.profile}"
        )
        lines.append(
            f"Condition: covers the run's {len(ref.needed)} tasks, {ref.coverage.items_reused} "
            "episodes reused, nothing to play"
            if ref.coverage.covered
            else f"Condition: short; {missing_text(ref)}\nThe run refuses phase 2 until a "
            f"person measures it (habitat baseline measure {spec.baseline} --budget EUR; B119.2)"
        )
        if ref.status.flagged:
            lines.append(
                f"Condition flagged ({', '.join(ref.status.flagged)}): a person records a new "
                "scan or a waiver before the run plays (B119.3)"
            )
        _draw_lines(lines, ref.draw, lock_text)
        costs = [
            e.item.cost_usd
            for repeats in ref.index.items.values()
            for e in repeats.values()
            if e.item.cost_usd is not None
        ]
        estimate = sum(costs) / len(costs) if costs else chosen.episode_usd
        if ref.coverage.covered:
            pinned = PinnedBaseline(
                name=spec.baseline, version=current.number, content_id=current.content_id,
                behaviour_id=current.behaviour_id, condition=ref.condition,
                profile=settings.profile,
            )  # fmt: skip
            setup = current.content.configuration.agents.get(spec.agent)
            start = LabConfig(
                context=setup.context if setup else "", harness=setup.harness if setup else None
            )
            registration = register(
                spec, experiment=loaded.name, seed=seed, spec_digest=loaded.digest,
                baseline=pinned, start=start, lock=lock_text, draw=ref.draw,
                department=chosen.department, calibration=rules.calibration,
                utility=rules.utility, condition=_condition_document(conditions),
                options=dict.fromkeys(_model_roles(spec), options),
                # The lineage's own customer pool, as a run registers against it (note 122
                # §2): without it the plan refused a pooled spec that a run accepts.
                lineage_customers=chosen.customers,
            )  # fmt: skip
            if isinstance(registration, tuple):
                lines.extend(f"refused: {p.render()}" for p in registration)
            else:
                lines.append(
                    f"Registration digest if a run starts now: {registration_digest(registration)}"
                )
        return estimate, options
    except BaselineError as error:
        lines.append(f"Baseline `{spec.baseline}`: {error}")
        return 0.10, options


def _draw_lines(lines: list[str], drawn: PoolDraw, lock: str) -> None:
    lines.append(
        f"Held-out draw {drawn.digest} from `{drawn.pool}`: {len(drawn.blocks)} blocks of "
        f"{drawn.spec.block}, consumed in their recorded order; split lock {lock}"
    )


def _plan_budgets(
    spec: ComparisonSpec,
    rules: Constitution,
    episode_usd: float,
    options: Sequence[str],
    rate: float,
) -> list[str]:
    budget = spec.budget
    lines = [
        f"Budget: €{budget.eur:g} (${budget.eur * rate:.2f} at {rate:g} dollars per euro"
        + (f", rate of {budget.rate_date}" if budget.rate_date else "")
        + f"); an episode estimated at ${episode_usd:.4f}"
    ]
    for layer in spec.layers.chosen():
        found = getattr(spec.layers, layer)
        usd = found.eur * rate
        episodes = math.floor(usd * (1 - HEADROOM) / episode_usd) if episode_usd > 0 else 0
        if layer == "model":
            arms = 1 + len(options)
            lines.append(
                f"  model: €{found.eur:g} (${usd:.2f}); the frontier over {', '.join(found.roles)} "
                f"with {arms} arms (baseline, {', '.join(options) or 'no option'}), batches of "
                f"{found.batch}: about {episodes} episodes; discovery"
            )
        else:
            least = round_minimum(found.minibatch, found.validation_limit)
            lines.append(
                f"  {layer}: €{found.eur:g} (${usd:.2f}); one "
                f"{'GEPA' if layer == 'prompt' else 'optimize_anything'} round of about "
                f"{episodes} episodes (at least {least}), minibatch {found.minibatch}, "
                f"{found.validation_limit} selection tasks; discovery"
            )
    candidates = len(spec.layers.chosen())
    sentinel = rules.conditions.sentinel_episodes
    needed = (candidates * spec.statistics.cap + sentinel) * episode_usd
    evaluation = budget.evaluation_eur * rate
    lines.append(
        f"  evaluation: €{budget.evaluation_eur:g} (${evaluation:.2f}); at most {candidates} "
        f"candidates x {spec.statistics.cap} held-out tasks and {sentinel} sentinel replays, "
        f"about ${needed:.2f}: "
        + (
            "fits"
            if needed * (1 + HEADROOM) <= evaluation
            else "does NOT fit, phase 3 may end early"
        )
    )
    lines.append(f"  reserve: €{budget.reserve_eur:g}, for infrastructure re-runs")
    return lines


# --- The synthetic world --------------------------------------------------------------------


class ComparisonWorld(SyntheticWorld):
    """The synthetic world a comparison plays with `--simulate` (design note 105): note 098's
    tasks of seeded difficulty and effects on the logit scale, a baseline condition drawn from
    the world with the condition settings' repeats, options that trade success against cost,
    and rounds whose candidates move the logit by their layer's draw. `silent` layers' rounds
    spend and propose nothing; `draws` caps of held-out tasks leave fresh blocks for a
    factorial. Nothing here says anything about real models."""

    base_rate: float = Field(default=0.45, gt=0, lt=1)
    episode_usd: float = Field(default=0.005, gt=0)
    reflection_usd: float = Field(default=0.01, ge=0)
    # Design note 145: the tokens one reflection call uses, for the learner's own count; and
    # the share of the world's tasks whose gold makes a write, drawn per task by the world's
    # seed (B145.4), as its tasks' difficulties are.
    reflection_tokens: int = Field(default=2_000, ge=0)
    write_share: float = Field(default=0.5, ge=0, le=1)
    selection_tasks: int = Field(default=15, ge=1)
    draws: int = Field(default=2, ge=1)
    silent: tuple[str, ...] = ()
    layers: dict[LabLayer, SyntheticLayer] = Field(
        default_factory=lambda: {
            "prompt": SyntheticLayer(gain=0.6, sd=0.1),
            "harness": SyntheticLayer(gain=0.3, sd=0.1, cost_factor=1.15),
        }
    )
    options: dict[str, tuple[float, float]] = Field(
        default_factory=lambda: {
            "lite-low": (-0.2, 0.6),
            "lite-high": (0.6, 1.4),
            "flash-low": (1.5, 2.0),
        }
    )


def _effect(artefact: str | None) -> float:
    if artefact is None or not artefact.startswith("synthetic:"):
        return 0.0
    return float(artefact.split(":")[2])


@dataclass
class SyntheticComparison:
    """The synthetic world as a comparison's executor: its baseline condition is the world's,
    measured once; every episode is a hash-drawn trial admitted and finished on the run's
    meter, so the budgets bind as they would; its looks, sentinels and flags go to its own
    baselines log. Every number it reports is synthetic, and the report says so."""

    settings: Settings
    spec: ComparisonSpec
    name: str
    seed: int
    run_id: str
    meter: RunMeter
    world: ComparisonWorld
    conditions: ConditionSettings
    synthetic: bool = True
    # Design note 145: whether the spec's lab runner is a local agent harness on its profile,
    # whose calls are counted in tokens and never charged to a layer's euros.
    harness: bool = False

    @classmethod
    def open(
        cls,
        settings: Settings,
        loaded: LoadedComparison,
        seed: int,
        *,
        world: ComparisonWorld | None = None,
    ) -> "SyntheticComparison":
        run_id = comparison_run_name(loaded.name, seed, simulated=True)
        try:
            conditions = conditions_settings(settings)
        except BaselineError as error:
            raise ComparisonRefusedError(str(error)) from error
        spec = loaded.spec
        costs = role_costs(settings.workspace, spec, spec.profile or settings.profile)
        return cls(
            settings=settings, spec=spec, name=loaded.name, seed=seed, run_id=run_id,
            meter=RunMeter.open(settings.data_dir / run_id, run_id, None, None),
            world=world or ComparisonWorld(), conditions=conditions,
            harness=any(c.kind == "harness" for c in costs),
        )  # fmt: skip

    def baselines(self) -> EventStore:
        return ensure_run(self.settings, SYNTHETIC_BASELINES)

    def item(self, task: str, seed: int) -> PanelItem:
        return PanelItem(department=self.spec.department, task_id=task, seed=seed)

    def resolve(self, version: int | None) -> Resolved:
        spec, world = self.spec, self.world
        source = spec.held_out.pool or f"{spec.department}:evaluation"
        size = spec.statistics.cap * world.draws
        listing = [PoolTask(id=f"h-{i:03d}", case_type="all") for i in range(size)]
        drawn = draw(
            source, listing, DrawSpec(seed=WORLD_SEED, size=size, block=spec.statistics.block)
        )
        assert isinstance(drawn, PoolDraw), drawn
        behaviour = _digest("synthetic-behaviour", {"department": spec.department})
        condition = condition_id(behaviour, SYNTHETIC_PROFILE)
        repeats = self.conditions.repeats
        tasks: dict[str, ConditionTask] = {}
        for number, block in enumerate(drawn.blocks):
            for task in block:
                outcomes = tuple(
                    synthetic_pass(world, WORLD_SEED, 0.0, "baseline", self.item(task, r))
                    for r in range(repeats)
                )
                tasks[task] = ConditionTask(
                    department=spec.department, task_id=task, block=number,
                    episode=f"bc-synthetic-{task}-0", passed=outcomes[0], usd=world.episode_usd,
                    outcomes=outcomes,
                )  # fmt: skip
        sentinels = [
            e.payload
            for e in event_store(self.settings, SYNTHETIC_BASELINES).read()
            if isinstance(e.payload, SentinelRecorded)
        ]
        reading = ConditionReading(
            condition=condition,
            drift=drift_estimate(
                sentinels, condition=condition, tolerance=self.conditions.drift_tolerance
            ),
        )
        return Resolved(
            baseline=PinnedBaseline(
                name=spec.baseline, version=version or 1,
                content_id=_digest("synthetic-content", {"department": spec.department}),
                behaviour_id=behaviour, condition=condition, profile=SYNTHETIC_PROFILE,
            ),
            configuration=LabConfig(context=synthetic_id("context", 0.0, 0)),
            lock=_digest("synthetic-split-lock", {"department": spec.department}),
            draw=drawn, department=spec.department, tasks=tasks, reading=reading, newer=(),
            episode_usd=world.episode_usd,
            condition_usd=round(world.episode_usd * len(tasks) * repeats, 6),
            condition_runs=(), options=tuple(world.options),
        )  # fmt: skip

    def start(self, resolved: Resolved) -> None:
        """Synthetic configurations live in their ids; nothing to register."""
        del resolved

    def effect(self, config: LabConfig) -> tuple[float, float]:
        """A configuration's logit shift and its cost factor."""
        choice = dict(config.options)
        found = [self.world.options.get(o, (0.0, 1.0)) for o in choice.values()]
        harness = self.world.layers.get("harness", SyntheticLayer())
        factor = math.prod(f for _, f in found) * (harness.cost_factor if config.harness else 1.0)
        return _effect(config.context) + _effect(config.harness) + sum(e for e, _ in found), factor

    def episode(self, work: str, episode: str, factor: float) -> str:
        """One episode admitted and finished on the meter; the refusal's text, if any."""
        admission = self.meter.admit(work, episode)
        if not admission.admitted:
            return admission.text
        usd = round(self.world.episode_usd * factor, 9)
        self.meter.finished(work, episode, usd, {"agent": 1})
        return ""

    def optimise(self, request: LayerRequest) -> LayerResult:
        if request.layer == "model":
            return self.frontier(request)
        return self.optimise_round(request)

    def optimise_round(self, request: LayerRequest) -> LayerResult:
        """A synthetic round: episodes and a reflection call per minibatch, each admitted on
        the meter, until the layer's budget stops it; its candidate moves the logit by the
        layer's draw (none from a silent layer, or before one whole iteration)."""
        layer = request.layer
        found = self.spec.layers.prompt if layer == "prompt" else self.spec.layers.harness
        assert found is not None
        world, start = self.world, request.start
        _, factor = self.effect(start)
        allowance = 2 * max(1, math.floor(request.usd / (world.episode_usd * factor)))
        # A harness lab runner's reflection is counted in tokens, never in euros (note 145).
        call_usd = 0.0 if self.harness else world.reflection_usd
        stopped, reflected, iterations = "", 0.0, 0
        for n in range(allowance):
            stopped = self.episode(request.round, f"{request.round}-{n}", factor)
            if stopped:
                break
            if (n + 1) % found.minibatch == 0:
                admission = self.meter.admit_call(request.round, call_usd, reflected)
                if not admission.admitted:
                    stopped = admission.text
                    break
                reflected += call_usd
                self.meter.learner(request.round, reflected)
                iterations += 1
        note = f"stopped by its layer's budget: {stopped}" if stopped else ""
        tokens = iterations * world.reflection_tokens
        unpriced = tokens if self.harness else 0
        if layer in world.silent or not iterations:
            why = f"the {layer} round proposed nothing"
            return LayerResult(
                candidate=None, note=f"{why}; {note}" if note else why, stopped=stopped or None,
                learner_tokens=tokens, learner_unpriced=unpriced,
            )  # fmt: skip
        delta = synthetic_effect(world, self.seed, layer, 0, 0)
        if layer == "harness":
            candidate = start.model_copy(
                update={"harness": synthetic_id("harness", _effect(start.harness) + delta, 0)}
            )
        else:
            candidate = start.model_copy(
                update={"context": synthetic_id("context", _effect(start.context) + delta, 0)}
            )
        return LayerResult(
            candidate=candidate, note=note, stopped=stopped or None, learner_tokens=tokens,
            learner_unpriced=unpriced,
        )  # fmt: skip

    def frontier(self, request: LayerRequest) -> LayerResult:
        """The model frontier's rule (note 106) on synthetic selection tasks: batches of every
        surviving arm, drops, and the utility's pick per role, recorded in the run's log as the
        stack's frontier records them."""
        model = self.spec.layers.model
        assert model is not None
        if not request.options:
            return LayerResult(candidate=None, note="the world offers no model option")
        frontier = FrontierSpec(
            version=0, kind="frontier", agent=self.spec.agent, department=self.spec.department,
            roles=tuple(FrontierRole(role=r, options=request.options) for r in model.roles),
            batch=model.batch,
            budget=FrontierBudget(eur=model.eur, usd_per_eur=self.spec.budget.usd_per_eur),
            seeds=(self.seed,), priors=FrontierPriors(episode_usd=request.episode_usd),
        )  # fmt: skip
        tasks = tuple(f"s-{i:02d}" for i in range(self.world.selection_tasks))
        order = selection_order(tasks, seed=self.seed, department=self.spec.department)
        drawn = draw_digest(
            order, lock=request.lock, department=self.spec.department, seed=self.seed,
            batch=model.batch,
        )  # fmt: skip
        store = ensure_run(self.settings, self.run_id, self.seed)
        picks: dict[str, str] = {}
        stopped = ""
        for index, role in enumerate(frontier.roles):
            stopped = self.search(frontier, index, order, drawn, picks, request, store)
            chosen = role_runs(store.read()).get(role.role, RoleRun(role=role.role)).chosen
            if chosen is not None and chosen.pick != BASELINE:
                picks[role.role] = chosen.pick
            if stopped:
                break
        note = f"stopped by its layer's budget: {stopped}" if stopped else ""
        if not picks:
            why = "every role kept the profile's route"
            return LayerResult(candidate=None, note=f"{why}; {note}" if note else why)
        candidate = request.start.model_copy(update={"options": dict(picks)})
        return LayerResult(candidate=candidate, note=note, stopped=stopped or None)

    def search(
        self,
        frontier: FrontierSpec,
        index: int,
        order: Sequence[str],
        drawn: str,
        picks: Mapping[str, str],
        request: LayerRequest,
        store: EventStore,
    ) -> str:
        """One role's search, from where the log stands; the budget's refusal, if it stopped."""
        role = frontier.roles[index]
        while True:
            mine = role_runs(store.read()).get(role.role, RoleRun(role=role.role))
            if mine.chosen is not None:
                return ""
            last = last_elimination(mine, seed=self.seed, samples=frontier.samples)
            if last is not None:
                pending = [
                    d
                    for d in drop_events(role.role, mine.batches[-1].batch, last)
                    if d.arm not in mine.dropped
                ]
                if pending:
                    store.append_due(_due(tuple(pending)), COMPARISON, _now())
                    continue
            survivors = [a for a in arms_of(role) if a not in mine.dropped]
            played = set(mine.played())
            batch = [t for t in order if t not in played][: frontier.batch]
            why = next_stop(survivors=len(survivors), last=last, remaining=len(batch))
            refused = ""
            if why is None:
                estimate = request.episode_usd * len(survivors) * len(batch)
                admission = self.meter.admit(FRONTIER_WORK, None, estimate)
                if not admission.admitted:
                    why, refused = "budget", admission.text
            if why is not None:
                if mine.batches:
                    chosen = choose(
                        mine, survivors, request.utility,
                        usd_per_eur=self.spec.budget.usd_per_eur, last=last, lock=request.lock,
                        draw=drawn, stopped=why,
                    )  # fmt: skip
                    store.append(chosen, COMPARISON, _now())
                return refused
            number = len(mine.batches)
            outcomes: list[FrontierOutcome] = []
            for arm in survivors:
                choice = model_choice(frontier, index, arm, picks)
                effect, factor = self.effect(LabConfig(context="", options=dict(choice)))
                for task in batch:
                    episode = f"frontier-{role.role}-{number}-{arm}-{task}"
                    refused = self.episode(FRONTIER_WORK, episode, factor)
                    if refused:
                        return refused
                    passed = synthetic_pass(
                        self.world, WORLD_SEED, effect, f"frontier:{arm}", self.item(task, 0)
                    )
                    outcomes.append(
                        FrontierOutcome(
                            arm=arm,
                            task_id=task,
                            episode_id=episode,
                            passed=passed,
                            cost_usd=round(self.world.episode_usd * factor, 9),
                        )
                    )
            spend = _relabelled(
                self.meter.spend(Units(prefixes=(f"frontier-{role.role}-{number}-",))),
                "discovery",
            )
            store.append(
                FrontierBatchPlayed(
                    role=role.role, batch=number, outcomes=tuple(outcomes), spend=spend
                ),
                COMPARISON,
                _now(),
            )

    def play(self, plays: Sequence[Play]) -> Played:
        """Held-out episodes: each admitted and finished on the meter, its pass drawn from the
        world with the configuration's effect."""
        found: list[PlayedEpisode] = []
        for play in plays:
            effect, factor = self.effect(play.config)
            episode = f"{play.name}-0-synthetic"
            refused = self.episode(play.work, episode, factor)
            if refused:
                return Played(episodes=tuple(found), stopped=refused)
            key = f"{play.label}:{play.config.model_dump_json()}"
            passed = synthetic_pass(
                self.world, WORLD_SEED, effect, key, self.item(play.task_id, 100 + play.seed)
            )
            found.append(
                PlayedEpisode(
                    play=play,
                    episode_id=episode,
                    passed=passed,
                    usd=round(self.world.episode_usd * factor, 9),
                    write_required=uniform(WORLD_SEED, "write-required", play.task_id)
                    < self.world.write_share,
                )
            )
        return Played(episodes=tuple(found))


# --- The stack ------------------------------------------------------------------------------

Optimiser = Callable[[LayerRequest], LayerResult]


@dataclass(frozen=True, slots=True)
class Learners:
    """The learners a round may start: the learn service in the stack, a subprocess
    natively (note 072)."""

    context: Callable[[str], ContextLearner]
    harness: Callable[[str], HarnessLearner]


def _verdict(outcome: str) -> bool | None:
    return {"pass": True, "fail": False, "tamper": False}.get(outcome)


@dataclass
class StackComparison:
    """Real episodes, rounds and the frontier through the services. `optimisers` replaces a
    layer's optimiser (tests freeze candidates at once with it); `learners` start the rounds."""

    settings: Settings
    services: Registry
    spec: ComparisonSpec
    name: str
    seed: int
    run_id: str
    meter: RunMeter
    optimisers: Mapping[ComparisonLayer, Optimiser] = field(
        default_factory=dict[ComparisonLayer, Optimiser]
    )
    learners: Learners | None = None
    client: Client | None = None
    progress: Progress = _silent
    closing: threading.Event | None = None
    synthetic: bool = False

    @classmethod
    def open(
        cls,
        settings: Settings,
        services: Registry,
        loaded: LoadedComparison,
        seed: int,
        *,
        optimisers: Mapping[ComparisonLayer, Optimiser] | None = None,
        learners: Learners | None = None,
        client: Client | None = None,
        progress: Progress = _silent,
        closing: threading.Event | None = None,
    ) -> "StackComparison":
        """The run's meter is the settings' when it is the run's (`lab_cli.run_meter`), else
        its episodes' archives (partial). Judges are off, as in every layer run (note 098)."""
        run_id = comparison_run_name(loaded.name, seed)
        settings = run_settings(settings, loaded.spec)
        meter = (
            settings.meter
            if settings.meter is not None and settings.meter.account == run_id
            else RunMeter.open(settings.data_dir / run_id, run_id, None, meter_prices(settings))
        )
        return cls(
            settings=dataclasses.replace(settings, judges=None, meter=meter), services=services,
            spec=loaded.spec, name=loaded.name, seed=seed, run_id=run_id, meter=meter,
            optimisers=dict(optimisers or {}), learners=learners, client=client,
            progress=progress, closing=closing,
        )  # fmt: skip

    def baselines(self) -> EventStore:
        return baselines_store(self.settings)

    def resolve(self, version: int | None) -> Resolved:
        """The pinned version (the current one for a new run) and its condition, which must
        cover the lineage's tasks (B119.2: nothing is played or created otherwise), read
        against the fingerprint observed now (B119.3)."""
        settings, spec = self.settings, self.spec
        try:
            conditions, chosen = lineage_of(settings, spec.baseline)
            found = require_condition(
                settings, self.services, spec.baseline, version=version, client=self.client
            )
            observed = fingerprint(settings, self.services, found.version.content, self.client)
        except BaselineError as error:
            raise ComparisonRefusedError(str(error)) from error
        if chosen.agent is not None and chosen.agent != spec.agent:
            _refuse(f"baseline {spec.baseline!r} measures {chosen.agent}, the spec {spec.agent}")
        setup = found.version.content.configuration.agents.get(spec.agent)
        if setup is None:
            _refuse(
                f"version {found.version.number} of {spec.baseline!r} has no agent {spec.agent!r}"
            )
        log = baselines_log(settings)
        sentinels = [e.payload for e in log if isinstance(e.payload, SentinelRecorded)]
        reading = read_condition(
            found.status, found.recorded or observed, observed, sentinels, conditions
        )
        tasks: dict[str, ConditionTask] = {}
        for needed in found.needed:
            repeats = found.index.items.get(needed.task_digest, {})
            first = repeats.get(0)
            if needed.part != "held_out" or first is None or needed.block is None:
                continue
            tasks[needed.task_id] = ConditionTask(
                department=needed.department, task_id=needed.task_id, block=needed.block,
                episode=first.item.episode_id, passed=_verdict(first.item.outcome),
                usd=first.item.cost_usd,
                outcomes=tuple(
                    e.item.outcome == "pass"
                    for e in repeats.values()
                    if e.item.outcome != "ungradable"
                ),
                repeats={
                    r: (e.item.episode_id, _verdict(e.item.outcome), e.item.cost_usd)
                    for r, e in repeats.items()
                },
            )  # fmt: skip
        costs = [
            e.item.cost_usd
            for repeats in found.index.items.values()
            for e in repeats.values()
            if e.item.cost_usd is not None
        ]
        versions = lineage(log, spec.baseline)
        lock = split_lock(settings)
        return Resolved(
            baseline=PinnedBaseline(
                name=spec.baseline, version=found.version.number,
                content_id=found.version.content_id, behaviour_id=found.version.behaviour_id,
                condition=found.condition, profile=settings.profile,
            ),
            configuration=LabConfig(context=setup.context, harness=setup.harness),
            lock=lock_digest(lock) if lock is not None else "missing",
            draw=found.draw, department=chosen.department, tasks=tasks, reading=reading,
            newer=tuple(
                v.number
                for v in (versions.versions if not isinstance(versions, tuple) else ())
                if v.number > found.version.number
            ),
            episode_usd=sum(costs) / len(costs) if costs else chosen.episode_usd,
            condition_usd=found.index.spend_usd,
            condition_runs=tuple(
                dict.fromkeys(
                    e.item.run for repeats in found.index.items.values() for e in repeats.values()
                )
            ),
            options=model_options(settings, self.spec),
            index=found.index,
            customers=chosen.customers,
        )  # fmt: skip

    def start(self, resolved: Resolved) -> None:
        """The run starts from the frozen baseline (B105.4): the version's context and harness
        profile are the run's seeds, so every round and the frontier start from them."""
        settings, agent = self.settings, self.spec.agent
        store = ensure_run(settings, self.run_id, self.seed)
        artefacts = artefact_store(settings)
        found = registry_of(store)
        config = resolved.configuration
        if active_artefact(found, agent, "context") is None:
            store_context(settings, store, get_context(artefacts, config.context))
            store.append(seed_promotion_of(agent, "context", config.context), SYSTEM, _now())
        if config.harness is not None and active_artefact(found, agent, "harness") is None:
            store_profile(settings, store, get_profile(artefacts, config.harness))
            store.append(seed_promotion_of(agent, "harness", config.harness), SYSTEM, _now())

    def optimise(self, request: LayerRequest) -> LayerResult:
        custom = self.optimisers.get(request.layer)
        if custom is not None:
            return custom(request)
        try:
            if request.layer == "model":
                return self.frontier(request)
            return self.optimise_round(request)
        except TransientError:
            raise
        except MeterRefusedError as refused:
            if refused.admission.cause != "meter":
                raise ComparisonInterruptedError(str(refused)) from refused
            return LayerResult(candidate=None, note=f"stopped by its budget: {refused}")
        except BudgetSpentError as spent:
            raise ComparisonInterruptedError(str(spent)) from spent
        except (RoundFailedError, EpisodeError) as error:
            raise LayerFailedError(str(error)) from error

    def frontier(self, request: LayerRequest) -> LayerResult:
        """The model layer's optimiser (note 106 §5): the frontier's own search, role by role,
        in this run's log and on its meter under the layer's budget; its picks per module are
        the candidate."""
        model = self.spec.layers.model
        assert model is not None
        if not request.options:
            return LayerResult(
                candidate=None, note=f"the {self.settings.profile} profile declares no model option"
            )
        spec = FrontierSpec(
            version=0, kind="frontier", agent=self.spec.agent, department=self.spec.department,
            roles=tuple(FrontierRole(role=r, options=request.options) for r in model.roles),
            batch=model.batch,
            budget=FrontierBudget(
                eur=model.eur, usd_per_eur=self.spec.budget.usd_per_eur, headroom=HEADROOM
            ),
            seeds=(self.seed,), priors=FrontierPriors(episode_usd=request.episode_usd),
        )  # fmt: skip
        loaded = LoadedFrontier(
            name=self.name, spec=spec, digest=_digest("frontier", spec.model_dump(mode="json"))
        )
        prepared = prepare(self.settings, loaded)
        if isinstance(prepared, tuple):
            raise LayerFailedError("; ".join(p.render() for p in prepared))
        order = selection_order(prepared.tasks, seed=self.seed, department=self.spec.department)
        run = _Run(
            settings=self.settings, services=self.services,
            store=ensure_run(self.settings, self.run_id, self.seed), spec=spec, seed=self.seed,
            run_id=self.run_id, prepared=prepared, order=order,
            draw=draw_digest(
                order, lock=prepared.lock, department=self.spec.department, seed=self.seed,
                batch=spec.batch,
            ),
            meter=self.meter, policy=reward_handoffs(self.settings), client=self.client,
            progress=self.progress,
        )  # fmt: skip
        picks: dict[str, str] = {}
        stopped = ""
        for index in range(len(spec.roles)):
            try:
                found = _search(run, index)
            except FrontierStoppedError as error:
                raise ComparisonInterruptedError(str(error)) from error
            if found.pick is not None and found.pick != BASELINE:
                picks[found.role] = found.pick
            if found.stopped == "budget":
                stopped = "the layer's budget cannot hold the next batch"
                break
        if not picks:
            return LayerResult(candidate=None, note="every role kept the profile's route")
        candidate = request.start.model_copy(update={"options": dict(picks)})
        return LayerResult(candidate=candidate, note=stopped, stopped=stopped or None)

    def optimise_round(self, request: LayerRequest) -> LayerResult:
        """One GEPA (prompt) or optimize_anything (harness) round from the run's active
        artefacts, which are the frozen baseline's, on the profile's routes (the baseline's
        model choice); its allowance is what the layer's euros buy at an episode's estimate,
        and the meter stops it at the layer's budget (B105.4)."""
        harness = request.layer == "harness"
        found = self.spec.layers.harness if harness else self.spec.layers.prompt
        assert found is not None
        if self.learners is None:
            raise LayerFailedError(f"no learner to run the {request.layer} round")
        least = round_minimum(found.minibatch, found.validation_limit)
        bought = math.floor(request.usd * (1 - HEADROOM) / request.episode_usd)
        cap = round_caps(self.settings).get("optimize_anything" if harness else "gepa")
        allowance = max(least, bought if cap is None else min(bought, cap))
        if harness:
            done = improve_harness(
                self.settings, self.services, agent=self.spec.agent, run_id=self.run_id,
                learner=self.learners.harness(request.round), budget=allowance,
                validation_limit=found.validation_limit, seed=self.seed * 1000,
                round_id=request.round, client=self.client, progress=self.progress,
                closing=self.closing, model_option=None, coding=True,
                config=OptimizeAnythingConfig(
                    minibatch=found.minibatch, validation_limit=found.validation_limit,
                    tie_saving=LAB_TIE_SAVING,
                ),
            )  # fmt: skip
        else:
            done = improve_context(
                self.settings, self.services, agent=self.spec.agent, run_id=self.run_id,
                learner=self.learners.context(request.round), budget=allowance,
                validation_limit=found.validation_limit, seed=self.seed * 1000,
                round_id=request.round, client=self.client, progress=self.progress,
                closing=self.closing, model_option=None, search="context",
                # Design note 145: the run measures one department; its round learns and
                # selects on that department's tasks, whatever other badges the agent holds.
                departments=(self.spec.department,),
                config=GepaConfig(
                    minibatch=found.minibatch, validation_limit=found.validation_limit,
                    tie_saving=LAB_TIE_SAVING,
                ),
            )  # fmt: skip
        stopped = f"the round stopped: {done.stopped}" if done.stopped else ""
        # Design note 145: what the learner's own models reported using (note 100). Its priced
        # calls are the floor of the round's reflection on the meter; a call without a price (a
        # local agent harness as the lab runner) is counted in tokens and charged nothing.
        prices = [(u, meter_price(self.settings, u)) for u in done.usage]
        self.meter.learner(request.round, round(sum(p or 0.0 for _, p in prices), 9))
        tokens = sum(u.input_tokens + u.output_tokens for u, _ in prices)
        unpriced = sum(u.input_tokens + u.output_tokens for u, p in prices if p is None)
        if done.best is None:
            note = round_note(request.layer, done)
            return LayerResult(
                candidate=None, note=f"{note}; {stopped}" if stopped else note,
                learner_tokens=tokens, learner_unpriced=unpriced,
            )  # fmt: skip
        field_name = "harness" if harness else "context"
        candidate = request.start.model_copy(update={field_name: done.best})
        return LayerResult(
            candidate=candidate, note=stopped, stopped=done.stopped, learner_tokens=tokens,
            learner_unpriced=unpriced,
        )  # fmt: skip

    def cost(self, summary: EpisodeSummary | None, record: EpisodeRecord) -> float | None:
        """An episode's own cost for its pair (note 105 §5): its tokens at their price, none
        on a local model whatever the meter's cost axis (B071.4), as the condition's episodes
        carry it; so "as good, cheaper" never compares a priced arm with an unpriced one."""
        priced = dataclasses.replace(self.settings, cost_axis=None)
        return archive_witness(priced, summary, record)[0]

    def play(self, plays: Sequence[Play]) -> Played:
        """Held-out episodes in the backends' slots (B105.6), each admitted on the run's meter
        under its work; an episode an earlier attempt graded under its name is reused."""
        settings = self.settings
        store = ensure_run(settings, self.run_id, self.seed)
        trajectories = archive_store(settings, self.run_id)
        artefacts = artefact_store(settings)
        log = store.read()
        done: dict[int, PlayedEpisode] = {}
        for index, play in enumerate(plays):
            digest = graded_by_prefix(log, play.name).get(0)
            archive = trajectories.read(digest) if digest is not None else None
            if archive is not None:
                done[index] = PlayedEpisode(
                    play=play, episode_id=archive.episode_id,
                    passed=_verdict(archive.grade.outcome),
                    usd=self.cost(archive.summary, archive.record),
                    write_required=gold_writes(archive.grade),
                )  # fmt: skip
        if done:
            self.progress(f"{len(done)} of {len(plays)} episodes already ran; reusing them")

        def one(index: int) -> tuple[None, int, int]:
            play = plays[index]
            context = get_context(artefacts, play.config.context)
            profile = get_profile(artefacts, play.config.harness) if play.config.harness else None
            finished = retrying(
                lambda: run_episode(
                    settings, self.services, department=play.department, task_id=play.task_id,
                    agent=self.spec.agent, seed=play.seed, run_id=self.run_id,
                    client=self.client, context=context, profile=profile,
                    model_options=dict(play.config.options) or None, held_out=True,
                    meter_work=play.work, with_baselines=False, quarantined=True,
                    episode_id=planned_prefix(play.name, 0) + uuid.uuid4().hex[:8],
                    customer_member=play.member,
                ),
                notify=self.progress,
            )  # fmt: skip
            done[index] = PlayedEpisode(
                play=play, episode_id=finished.episode_id,
                passed=_verdict(finished.report.outcome),
                usd=self.cost(finished.summary, finished.record),
                write_required=gold_writes(finished.report),
            )  # fmt: skip
            usage = finished.summary.usage if finished.summary else ()
            return None, sum(u.calls for u in usage), sum(u.throttled or 0 for u in usage)

        def claim(index: int) -> Claim:
            play = plays[index]
            return episode_claim(
                settings.workspace, settings.profile, self.spec.agent,
                options=dict(play.config.options) or None, member=play.member,
            )  # fmt: skip

        stopped = ""
        missing = [i for i in range(len(plays)) if i not in done]
        try:
            run_paced(
                missing,
                one,
                slot_pools(settings.workspace),
                claim,
            )
        except MeterRefusedError as refused:
            if refused.admission.cause != "meter":
                raise ComparisonInterruptedError(str(refused)) from refused
            stopped = str(refused)
        except BudgetSpentError as spent:
            raise ComparisonInterruptedError(str(spent)) from spent
        return Played(episodes=tuple(done[i] for i in sorted(done)), stopped=stopped)
