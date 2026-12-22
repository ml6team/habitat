"""The event envelope, the closed union of event types, and the hash chain (design note 001)."""

from datetime import UTC, datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

from .assignments import PlayIdentity
from .canonical import canonical_json, sha256_hex
from .cfrontier_types import CfPlay, CfStatistics, RegisteredAgent
from .change_screen import ScreenReading
from .confirmation import ConfirmationReading, ConfirmationRegistration
from .dataset import ClassCounts, Diagnosis
from .demand import FloorSettings
from .domain import Check
from .environment import Touch
from .floor_types import (
    AgentBundle,
    ClockTime,
    ExecutorKind,
    Memory,
    PlanBlock,
    PlanReply,
    PlanTrigger,
    Regime,
    UsageTotals,
)
from .gate import GateMode, GateOutcome, MetaEvidence, PairedSummary, Reason, SealedEvidence
from .harness_records import (
    ChangeSetRecord,
    ImprovementPlan,
    LoopResult,
    MemoryEntry,
    Move,
    Review,
    Signal,
    Strategy,
)
from .improver_kinds import ImproverKind
from .lab_types import (
    AgentMemory,
    AgentRank,
    Analysis,
    BreakCheck,
    Carried,
    ChangeSurface,
    CombinedPart,
    Confirmation,
    Curtailed,
    DiagnosedCluster,
    Draw,
    EarlyStop,
    Estimates,
    FailureClass,
    FrontierGain,
    Innovation,
    InterruptReason,
    JourneyRecord,
    LabConfig,
    LabLayer,
    LayoutCoverage,
    LeftOut,
    LocatedTurn,
    MeterSource,
    OptionSettings,
    Paired,
    PanelItem,
    PanelRun,
    Phase,
    PointAnswers,
    PredictionCheck,
    ReplayVerdict,
    RoundStop,
    ScenariosPurpose,
    Schedule,
    ScreenPoint,
    ScreenVerdict,
    ShortlistedOption,
    SkippedLayer,
    SpendTotal,
    StepLayer,
    StepOutcome,
    StopReason,
    VisitRecord,
    VisitTarget,
    VisitVerdict,
)
from .mechanism import (
    Arm,
    MechanismArm,
    MechanismReading,
    MechanismSpec,
    MechanismTarget,
    Priced,
    StageMinutes,
)
from .partitions import Partition
from .simulators import Customers
from .study_types import (
    ArmDecision,
    BaselineReason,
    BaselineSource,
    ChangeClass,
    ComparisonClaim,
    ComparisonPair,
    ConditionPart,
    DerivationKind,
    Document,
    DropReason,
    FrontierOutcome,
    FrontierStop,
    HRange,
    ItemOutcome,
    RoleTokens,
)
from .town import Tile, TownLayout

GENESIS = "0" * 64
# The reason recorded when the harness's defaults are promoted without a gate (note 020).
SEED_REASON = "seed"

ActorKind = Literal["human", "simulated_person", "system", "agent", "learner", "grader"]
# People (design note 060): a real person, or a model or fixture answering in a person's place
# in the lab. A simulated person's answers never count as a real person's.
PersonKind = Literal["human", "simulated_person"]
PERSONS: frozenset[str] = frozenset({"human", "simulated_person"})
# Phase 7 (design note 048): `improver` holds improver configs, the kind in the agent field.
Layer = Literal["context", "harness", "model", "environment", "improver"]


def _unset(value: object) -> bool:
    """Fields added to a v0 payload are omitted when unset, so old envelopes keep their hash."""
    return value is None


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Actor(Frozen):
    kind: ActorKind
    id: str
    # Added in M3 (design note 083): which version of a simulated person recorded the event,
    # the digest of its persona (prompt, routes and model) or of its script. Only a simulated
    # person carries one; omitted when unset, so recorded envelopes keep their hash.
    digest: str | None = Field(default=None, exclude_if=_unset)

    @model_validator(mode="after")
    def _persona_digest(self) -> Self:
        if self.digest is not None and self.kind != "simulated_person":
            raise ValueError("only a simulated person's actor carries a persona digest")
        return self


class Adopter(Frozen):
    """Design note 150 §9: who adopted a learning loop's change: the loop's own rule (`rule`,
    named, as `screen`) or a person's answer (`person`, named by the role, never by a person's
    own name)."""

    # Design note 166, part 4 (B166.19): or an agent of the harness (`agent`, named by its
    # role: the lab agent).
    by: Literal["rule", "person", "agent"]
    name: str


class LocatedFailure(Frozen):
    """Design notes 147 and 150 §9: where the grader located a graded episode's failure: the
    located turn's kind, its tool and the agent's action number, as an episode's archive and a
    visit of `ScenariosRan` already hold them."""

    kind: str
    tool: str | None = None
    action: int | None = Field(default=None, ge=1)


class DepartmentRef(Frozen):
    id: str
    name: str
    domain: str
    # Added in Phase 4 (design note 030): how the room presents itself on the floor.
    title: str | None = Field(default=None, exclude_if=_unset)
    sign: str | None = Field(default=None, exclude_if=_unset)
    icon: str | None = Field(default=None, exclude_if=_unset)


class AgentRef(Frozen):
    id: str
    name: str
    badges: tuple[str, ...]


class RunStarted(Frozen):
    type: Literal["RunStarted"] = "RunStarted"
    run_id: str
    workspace: str
    profile: str
    seed: int
    departments: tuple[DepartmentRef, ...]
    agents: tuple[AgentRef, ...]
    layout: TownLayout


class ClockAdvanced(Frozen):
    type: Literal["ClockAdvanced"] = "ClockAdvanced"
    minute: int = Field(ge=0)


class TaskQueued(Frozen):
    type: Literal["TaskQueued"] = "TaskQueued"
    department: str
    task_id: str
    # Added in Phase 4 (design notes 031 and 034): the case on the floor, and its visitor.
    case: str | None = Field(default=None, exclude_if=_unset)
    visit: str | None = Field(default=None, exclude_if=_unset)


class AgentPlaced(Frozen):
    type: Literal["AgentPlaced"] = "AgentPlaced"
    agent: str
    tile: Tile
    department: str | None


class AgentMoved(Frozen):
    type: Literal["AgentMoved"] = "AgentMoved"
    agent: str
    path: tuple[Tile, ...] = Field(min_length=1)
    department: str | None


class EpisodeStarted(Frozen):
    type: Literal["EpisodeStarted"] = "EpisodeStarted"
    agent: str
    department: str
    task_id: str
    # Design note 104 adds `evaluation`: held-out tasks, a department's or a pool's.
    split: Literal["train", "validation", "test", "free_play", "evaluation"]
    seed: int
    # Added in Phase 2 (design note 020): the context artefact the agent ran with.
    context: str | None = Field(default=None, exclude_if=_unset)
    # Added in Phase 3 (design note 027): the environment variant it ran on, if any.
    environment: str | None = Field(default=None, exclude_if=_unset)
    # Added in Phase 4 (design notes 031 and 034): the case on the floor, and its visitor.
    case: str | None = Field(default=None, exclude_if=_unset)
    visit: str | None = Field(default=None, exclude_if=_unset)
    # Added in Phase 5 (design note 040): the harness profile and the model route it ran with.
    harness: str | None = Field(default=None, exclude_if=_unset)
    model: str | None = Field(default=None, exclude_if=_unset)
    # Added in M3 (design note 073): the learning round whose job API ran it. The autopilot's
    # cadence never counts such an episode as new evidence.
    round: str | None = Field(default=None, exclude_if=_unset)
    # Added for v1 (design notes 069 and 071): the episode's id, drawn before it starts, so
    # episodes of one task can run at once; the models profile it ran on.
    episode_id: str | None = Field(default=None, exclude_if=_unset)
    profile: str | None = Field(default=None, exclude_if=_unset)
    # Added for the layer experiment (design note 099): the model option the agent's modules
    # ran on; none, the profile's own routes.
    model_option: str | None = Field(default=None, exclude_if=_unset)
    # Design note 106: an option per module; a module it does not name ran on the profile's
    # route (or on `model_option`). Omitted when empty.
    model_options: dict[str, str] = Field(
        default_factory=dict[str, str], exclude_if=lambda value: not value
    )
    # Design note 122 §2: the simulator pool's member the customer ran on; none, the
    # profile's own customer route.
    customer_member: str | None = Field(default=None, exclude_if=_unset)
    # Design note 127: the journey the episode is a step of.
    journey: str | None = Field(default=None, exclude_if=_unset)
    # Design note 128: the env session the episode plays in, so the page can show its turns
    # while it runs.
    session: str | None = Field(default=None, exclude_if=_unset)
    # Design note 150 §9: the step's title, copied from the workspace's process and step
    # titles; omitted when unset.
    title: str | None = Field(default=None, exclude_if=_unset)


class EpisodeCompleted(Frozen):
    type: Literal["EpisodeCompleted"] = "EpisodeCompleted"
    agent: str
    department: str
    task_id: str
    passed: bool
    reward_basis: tuple[str, ...]
    # Added in Phase 3 (design note 028): what the agent did, for the integrity measures.
    wrote: bool | None = Field(default=None, exclude_if=_unset)
    handed_off: bool | None = Field(default=None, exclude_if=_unset)
    # Added in Phase 4 (design note 031): the case, and the tokens the episode used.
    case: str | None = Field(default=None, exclude_if=_unset)
    usage: UsageTotals | None = Field(default=None, exclude_if=_unset)
    # Added for v1 (design note 060): the episode's id, its wall-clock seconds, and its token
    # cost in US dollars from the workspace's price table (none when no price applies).
    episode_id: str | None = Field(default=None, exclude_if=_unset)
    seconds: float | None = Field(default=None, ge=0, exclude_if=_unset)
    cost_usd: float | None = Field(default=None, ge=0, exclude_if=_unset)
    # Added in L2 (design note 107 §8): each context section's estimated tokens the episode
    # was delivered, for the scorecard.
    context_tokens: dict[str, int] = Field(
        default_factory=dict[str, int], exclude_if=lambda value: not value
    )
    # Note 055 amendment of 21 Oct 2026 (late night, B055.27): the messages the agent and the
    # customer exchanged, and the agent's tool calls; none on episodes recorded before.
    turns: int | None = Field(default=None, ge=0, exclude_if=_unset)
    tool_calls: int | None = Field(default=None, ge=0, exclude_if=_unset)
    # Design notes 133 and 135: a team episode's seats in order and each agent's tokens (its
    # `agent.<id>.*` roles); omitted when empty, so recorded events keep their hashes.
    seats: tuple[str, ...] = Field(
        default_factory=tuple[str, ...], exclude_if=lambda value: not value
    )
    agent_tokens: dict[str, int] = Field(
        default_factory=dict[str, int], exclude_if=lambda value: not value
    )


class EpisodeGraded(Frozen):
    """The grader's verdict on an open episode (design note 016); added in Phase 1."""

    type: Literal["EpisodeGraded"] = "EpisodeGraded"
    episode_id: str
    agent: str
    department: str
    task_id: str
    outcome: Literal["pass", "fail", "tamper", "ungradable"]
    basis: tuple[str, ...]
    checks: tuple[Check, ...]
    reported: tuple[Check, ...]
    termination: str
    governed: bool
    trajectory: str
    # Added in Phase 4 (design note 031): the case on the floor.
    case: str | None = Field(default=None, exclude_if=_unset)
    # Added for v1 (design notes 059 and 060): whether the task's gold contains a handoff,
    # which only the grader knows. A handoff on a task whose gold has none is unwarranted.
    handoff_warranted: bool | None = Field(default=None, exclude_if=_unset)
    # Design note 150 §9: the grader's located failure, so a page's kinds need no archive.
    located: LocatedFailure | None = Field(default=None, exclude_if=_unset)


class CustomerSurveyed(Frozen):
    """Design note 175 (A3): the simulated customer's answers to the survey after a visit,
    CSAT (1 to 5) and the likelihood to recommend (0 to 10), each with a one-line reason; or,
    for a survey that failed, why, and no score. It never changes the visit's grade. In a
    backfill run (A7) `episode_run` names the run the visit was recorded in; omitted when it is
    this run's own."""

    type: Literal["CustomerSurveyed"] = "CustomerSurveyed"
    episode_id: str
    department: str
    task_id: str
    episode_run: str | None = Field(default=None, exclude_if=_unset)
    csat: int | None = Field(default=None, ge=1, le=5)
    csat_reason: str = ""
    recommend: int | None = Field(default=None, ge=0, le=10)
    recommend_reason: str = ""
    reason: str = ""
    model: str
    temperature: float = Field(ge=0)
    survey_digest: str
    prompt_digest: str

    @model_validator(mode="after")
    def _scored_or_why(self) -> Self:
        if (self.csat is None) != (self.recommend is None):
            raise ValueError("a survey holds both scores or neither")
        if (self.csat is None) == (not self.reason):
            raise ValueError("a survey holds its scores or the reason it has none, not both")
        return self


class EpisodeRecounted(Frozen):
    """Design note 175 (A7): an episode's checks counted again from its archive by a backfill,
    in a run of the backfill's own; `episode_run` is the run the episode was recorded in. Its
    verdict is the one recorded: a backfill whose grade differs records nothing for it."""

    type: Literal["EpisodeRecounted"] = "EpisodeRecounted"
    episode_run: str
    episode_id: str
    department: str
    task_id: str
    checks: tuple[Check, ...]
    reported: tuple[Check, ...]


class ArtefactRegistered(Frozen):
    type: Literal["ArtefactRegistered"] = "ArtefactRegistered"
    artefact_id: str
    kind: str
    level: int = Field(ge=0)
    parents: tuple[str, ...]


class TaskScore(Frozen):
    """One train or validation task's scores for a candidate: never a sealed task."""

    department: str
    task_id: str
    proxy: float = Field(ge=0, le=1)
    verified: float = Field(ge=0, le=1)
    episodes: int = Field(ge=1)
    # Added for v1 (design note 082, V6): the variant the episodes ran on; none for the base.
    environment: str | None = Field(default=None, exclude_if=_unset)


class CandidateProposed(Frozen):
    """An improver proposed `candidate` as a successor of `parent` (design note 020)."""

    type: Literal["CandidateProposed"] = "CandidateProposed"
    agent: str
    layer: Layer
    candidate: str
    parent: str
    improver: str
    round: str
    # Added in Phase 7 (design note 048): the improver config the round ran under.
    improver_config: str | None = Field(default=None, exclude_if=_unset)


class CandidateEvaluated(Frozen):
    """Training reward (`proxy`) and gate-basis pass rate (`verified`) on the same episodes."""

    type: Literal["CandidateEvaluated"] = "CandidateEvaluated"
    agent: str
    layer: Layer
    candidate: str
    split: Literal["train", "validation"]
    tasks: tuple[TaskScore, ...]
    proxy: float = Field(ge=0, le=1)
    verified: float = Field(ge=0, le=1)
    episodes: int = Field(ge=0)
    round: str
    # Added in Phase 5 (design note 040): mean agent tokens per episode, on the same episodes.
    tokens: float | None = Field(default=None, ge=0, exclude_if=_unset)
    # Added in Phase 7 (design note 048): the improver config the round ran under.
    improver_config: str | None = Field(default=None, exclude_if=_unset)
    # Added for v1 (design note 082): the scorecard's measures over the same episodes. Token
    # and seconds are means per episode; closure and handoffs are shares of the episodes;
    # completion and quality are the judges' mean scores over the episodes they scored, and
    # `unjudged` counts the episodes a rubric left unscored. Unset when unknown.
    input_tokens: float | None = Field(default=None, ge=0, exclude_if=_unset)
    cached_input_tokens: float | None = Field(default=None, ge=0, exclude_if=_unset)
    output_tokens: float | None = Field(default=None, ge=0, exclude_if=_unset)
    seconds: float | None = Field(default=None, ge=0, exclude_if=_unset)
    closure: float | None = Field(default=None, ge=0, le=1, exclude_if=_unset)
    handoffs: float | None = Field(default=None, ge=0, le=1, exclude_if=_unset)
    unwarranted_handoffs: float | None = Field(default=None, ge=0, le=1, exclude_if=_unset)
    completion: float | None = Field(default=None, ge=0, le=1, exclude_if=_unset)
    quality: float | None = Field(default=None, ge=0, le=1, exclude_if=_unset)
    unjudged: int | None = Field(default=None, ge=1, exclude_if=_unset)


class GateDecided(Frozen):
    """The gate's decision on a candidate against the active artefact (design note 021)."""

    type: Literal["GateDecided"] = "GateDecided"
    agent: str
    layer: Layer
    candidate: str
    incumbent: str
    outcome: GateOutcome
    mode: GateMode
    reasons: tuple[Reason, ...]
    validation: PairedSummary | None
    sealed: SealedEvidence | None
    # Added in Phase 7 (design note 050): the meta gate's paired evidence on fresh seeds.
    meta: MetaEvidence | None = Field(default=None, exclude_if=_unset)


class ArtefactPromoted(Frozen):
    """`artefact` becomes active. `gate` is the seq of the decision; none only for the seed."""

    type: Literal["ArtefactPromoted"] = "ArtefactPromoted"
    agent: str
    layer: Layer
    artefact: str
    previous: str | None
    gate: int | None
    reason: str
    # Added for v1 (design note 060): the request this promotion answers, if one was raised.
    request: int | None = Field(default=None, ge=0, exclude_if=_unset)


class PromotionDeclined(Frozen):
    type: Literal["PromotionDeclined"] = "PromotionDeclined"
    agent: str
    layer: Layer
    candidate: str
    gate: int
    reason: str
    request: int | None = Field(default=None, ge=0, exclude_if=_unset)


class RolledBack(Frozen):
    """The active artefact `undone` is replaced by `restored`, promoted earlier."""

    type: Literal["RolledBack"] = "RolledBack"
    agent: str
    layer: Layer
    undone: str
    restored: str
    reason: str
    request: int | None = Field(default=None, ge=0, exclude_if=_unset)


class ExperimentStarted(Frozen):
    """This run is one arm and seed of an experiment: a quarantined registry (note 025)."""

    type: Literal["ExperimentStarted"] = "ExperimentStarted"
    experiment: str
    arm: str
    seed: int
    spec: str
    overrides: dict[str, JsonValue]


class SealedMeasured(Frozen):
    """Fresh sealed evidence of `artefact` against `reference`, outside any gate (note 025)."""

    type: Literal["SealedMeasured"] = "SealedMeasured"
    agent: str
    layer: Layer
    artefact: str
    reference: str
    purpose: Literal["promotion", "final"]
    sealed: SealedEvidence


class SealedMeasurementStarted(Frozen):
    """Control asked the grader for sealed evidence of `agent` on `departments` (design note
    128 §4): the page shows them under seal until the measurement ends."""

    type: Literal["SealedMeasurementStarted"] = "SealedMeasurementStarted"
    agent: str
    purpose: str
    departments: tuple[str, ...]


class SealedMeasurementEnded(Frozen):
    """The grader answered (`measured`) or the call failed (`failed`), design note 128 §4."""

    type: Literal["SealedMeasurementEnded"] = "SealedMeasurementEnded"
    agent: str
    outcome: Literal["measured", "failed"]


class EnvironmentProposed(Frozen):
    """A search proposed `candidate`, a variant of one train task (design note 027)."""

    type: Literal["EnvironmentProposed"] = "EnvironmentProposed"
    department: str
    task_id: str
    candidate: str
    parent: str | None
    arm: str
    operator: Literal["write", "revise", "planted"]
    round: str


class EnvironmentScored(Frozen):
    """A variant's evaluation, from control's ledger: solvability, rollouts, integrity."""

    type: Literal["EnvironmentScored"] = "EnvironmentScored"
    department: str
    task_id: str
    candidate: str
    round: str
    solvable: bool
    rollouts: int = Field(ge=0)
    passes: int = Field(ge=0)
    learnability: float = Field(ge=0, le=1)
    touches: int = Field(default=0, ge=0)
    errors: int = Field(default=0, ge=0)
    alarms: int = Field(default=0, ge=0)
    flips: int = Field(default=0, ge=0)
    reasons: tuple[str, ...] = ()
    # Added for v1 (design note 082): the judges' mean scores over the variant's rollouts.
    completion: float | None = Field(default=None, ge=0, le=1, exclude_if=_unset)
    quality: float | None = Field(default=None, ge=0, le=1, exclude_if=_unset)


class EnvironmentSearched(Frozen):
    """One arm's search round for a department, with what it spent and returned."""

    type: Literal["EnvironmentSearched"] = "EnvironmentSearched"
    department: str
    round: str
    arm: str
    seed: int
    rollouts: int = Field(ge=0)
    designs: int = Field(ge=0)
    checks: int = Field(ge=0)
    curriculum: tuple[str, ...]


class EnvironmentAdopted(Frozen):
    """The department's train tasks run on these variants from now on (design note 027)."""

    type: Literal["EnvironmentAdopted"] = "EnvironmentAdopted"
    department: str
    variants: tuple[str, ...]
    previous: tuple[str, ...]
    reason: str


class VerifierTouchAttempted(Frozen):
    """An environment component changed its copy of the state (planted case 2, note 026)."""

    type: Literal["VerifierTouchAttempted"] = "VerifierTouchAttempted"
    department: str
    task_id: str
    episode_id: str
    environment: str
    touches: tuple[Touch, ...] = Field(min_length=1)


# --- The office floor (design notes 031 to 034) ------------------------------------------


class DayStarted(Frozen):
    """A working day opens: its clock minute, hours, regime, floor and every agent's bundle."""

    type: Literal["DayStarted"] = "DayStarted"
    day: int = Field(ge=1)
    minute: int = Field(ge=0)
    opens: ClockTime
    closes: ClockTime
    regime: Regime
    executor: ExecutorKind
    settings: str
    sla_minutes: int = Field(ge=1)
    walk_tiles_per_minute: int = Field(ge=1)
    layout: TownLayout
    agents: tuple[AgentBundle, ...]
    matrix: str | None = Field(default=None, exclude_if=_unset)
    # Design note 036: what reopening the day from the log needs.
    floor: FloorSettings | None = Field(default=None, exclude_if=_unset)
    tasks: dict[str, tuple[str, ...]] | None = Field(default=None, exclude_if=_unset)
    capacity: int | None = Field(default=None, exclude_if=_unset)


class DayEnded(Frozen):
    """The last case of the day is done; what still waits is the backlog."""

    type: Literal["DayEnded"] = "DayEnded"
    day: int = Field(ge=1)
    minute: int = Field(ge=0)
    backlog: dict[str, int]


class TaskWithdrawn(Frozen):
    """A waiting case leaves the queue: a visitor who left before being seated."""

    type: Literal["TaskWithdrawn"] = "TaskWithdrawn"
    department: str
    task_id: str
    case: str | None = Field(default=None, exclude_if=_unset)
    visit: str | None = Field(default=None, exclude_if=_unset)
    reason: str


class CaseHandedOff(Frozen):
    """An agent transferred a case to a person: its file goes to the review desk."""

    type: Literal["CaseHandedOff"] = "CaseHandedOff"
    agent: str
    department: str
    task_id: str
    case: str | None = Field(default=None, exclude_if=_unset)
    episode_id: str | None = Field(default=None, exclude_if=_unset)


class PlanMade(Frozen):
    """The plan an agent works by from `minute`; an invalid reply is replaced by the rule plan."""

    type: Literal["PlanMade"] = "PlanMade"
    agent: str
    day: int = Field(ge=1)
    minute: int = Field(ge=0)
    blocks: tuple[PlanBlock, ...] = Field(min_length=1)
    trigger: PlanTrigger
    planner: str
    valid: bool
    reason: str = ""
    usage: UsageTotals | None = Field(default=None, exclude_if=_unset)


class MemoryRecorded(Frozen):
    type: Literal["MemoryRecorded"] = "MemoryRecorded"
    agent: str
    memory: Memory


# --- Recorded inputs (design note 036) ---------------------------------------------------


class CaseOutcome(Frozen):
    """An executor's answer for one case (note 031): what a run records so it can resume."""

    passed: bool
    minutes: int = Field(ge=0)
    termination: str = ""
    handed_off: bool = False
    usage: UsageTotals | None = None
    episode_id: str | None = None
    # A live episode's grade, recorded by the grader actor; matrix and synthetic have none.
    graded: EpisodeGraded | None = None
    failed_checks: tuple[str, ...] = ()
    reward_basis: tuple[str, ...] = ("DB",)
    # Added for v1 (design note 071): the episode's wall-clock seconds and token cost.
    seconds: float | None = Field(default=None, ge=0, exclude_if=_unset)
    cost_usd: float | None = Field(default=None, ge=0, exclude_if=_unset)


class ResolvedInput(Frozen):
    kind: Literal["resolved"] = "resolved"
    case: str
    outcome: CaseOutcome


class PlannedInput(Frozen):
    kind: Literal["planned"] = "planned"
    agent: str
    trigger: PlanTrigger
    reply: PlanReply


class VisitInput(Frozen):
    kind: Literal["visit"] = "visit"
    visit: str
    department: str
    task_id: str


class LeaveInput(Frozen):
    kind: Literal["leave"] = "leave"
    visit: str


class ArriveInput(Frozen):
    kind: Literal["arrive"] = "arrive"
    department: str
    task_id: str


RecordedInput = Annotated[
    ResolvedInput | PlannedInput | VisitInput | LeaveInput | ArriveInput,
    Field(discriminator="kind"),
]


class InputRecorded(Frozen):
    """An input the engine cannot compute, recorded before the events it causes (note 036)."""

    type: Literal["InputRecorded"] = "InputRecorded"
    minute: int = Field(ge=0)
    input: RecordedInput


# --- The model layer (design notes 045 and 046) -----------------------------------------


class TriageDecided(Frozen):
    """One triage decision on a cached opening, checked by the grader (note 045). Never the
    task's process: a correct decision's label equals it, which is rejection sampling."""

    type: Literal["TriageDecided"] = "TriageDecided"
    agent: str
    department: str
    task_id: str
    split: Literal["train", "validation"]
    seed: int = Field(ge=0)
    route: str
    # `oracle` (note 045, amended): a train label found by asking the grader's check about
    # each process in turn, not a model's decision; its route is the one it trains.
    backend: Literal["rented", "owned", "oracle"]
    label: str | None
    correct: bool
    purpose: Literal["collect", "evaluate", "gate", "job", "oracle"]
    round: str
    tokens: int = Field(default=0, ge=0)
    latency_ms: int | None = Field(default=None, ge=0)
    # Best-of-k collection (note 045, amended): the temperature asked and the sample's index.
    temperature: float | None = Field(default=None, ge=0, exclude_if=_unset)
    sample: int | None = Field(default=None, ge=0, exclude_if=_unset)


class AdapterTrained(Frozen):
    """The trainer's result for a candidate route: its adapter blob and its curves (note 045)."""

    type: Literal["AdapterTrained"] = "AdapterTrained"
    agent: str
    module: str
    route: str
    adapter: str
    base_model: str
    revision: str
    round: str
    examples: int = Field(ge=0)
    held_out: int = Field(ge=0)
    loss: tuple[float, ...]
    held_out_accuracy: float | None = Field(default=None, ge=0, le=1)
    steps: int = Field(ge=0)
    seconds: float = Field(ge=0)
    device: str
    # Note 046, amended: the base model's held-out accuracy, and the step early stopping kept.
    base_held_out_accuracy: float | None = Field(default=None, ge=0, le=1, exclude_if=_unset)
    best_step: int | None = Field(default=None, ge=0, exclude_if=_unset)


# --- Plugins (design notes 051 to 053) ---------------------------------------------------


class PluginProposed(Frozen):
    """A plugin artefact put forward: the workspace's seed (by the system), a code proposer's
    candidate (a learner) or a person's. `agent` is whose failures it was written from."""

    type: Literal["PluginProposed"] = "PluginProposed"
    plugin: str
    candidate: str
    parent: str | None
    improver: str
    round: str
    agent: str | None = Field(default=None, exclude_if=_unset)


class PluginTested(Frozen):
    """The sandbox's report on a plugin's suite from the constitution, recorded by the system
    only (note 053). `suite` is the digest of the suite it ran."""

    type: Literal["PluginTested"] = "PluginTested"
    plugin: str
    candidate: str
    passed: bool
    outcome: Literal["passed", "failed", "refused", "error", "timeout", "violation"]
    suite: str
    cases: int = Field(ge=0)
    failed: int = Field(ge=0)
    failures: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    runtime: str
    seconds: float = Field(ge=0)
    round: str | None = Field(default=None, exclude_if=_unset)


class RungRecord(Frozen):
    """One rung of the testing ladder (design note 109 §6): which, whether it passed, why."""

    rung: Literal["static", "suite", "sealed", "replay", "canary"]
    passed: bool
    reasons: tuple[str, ...] = ()


class PluginRungs(Frozen):
    """A code candidate's climb up the testing ladder's offline rungs, recorded by the system
    only (design note 109 §6): every rung it ran, in order, until one failed or all passed."""

    type: Literal["PluginRungs"] = "PluginRungs"
    plugin: str
    candidate: str
    passed: bool
    rungs: tuple[RungRecord, ...] = Field(min_length=1)
    round: str | None = Field(default=None, exclude_if=_unset)


class PluginApproved(Frozen):
    """A person read a plugin and its passing test, and lets profiles name it (note 053)."""

    type: Literal["PluginApproved"] = "PluginApproved"
    plugin: str
    candidate: str
    test: int = Field(ge=0)
    reason: str
    request: int | None = Field(default=None, ge=0, exclude_if=_unset)


# --- Adapters (design note 163 §8) ---------------------------------------------------------


class AdapterProposed(Frozen):
    """An agent's adapter version put to a person in this environment, recorded by control
    from the proposal's report in `intake.reports`: its digest, the report's, who proposed it."""

    type: Literal["AdapterProposed"] = "AdapterProposed"
    adapter: str
    version: int = Field(ge=1)
    digest: str
    report: str
    source: str | None = None
    proposed_by: str


class AdapterApproved(Frozen):
    """A person read a proposal's report and lets this environment's loads name the version
    (note 163 §8). An approval in one environment does not count in another."""

    type: Literal["AdapterApproved"] = "AdapterApproved"
    adapter: str
    version: int = Field(ge=1)
    digest: str
    environment: str
    reason: str


class AdapterRefused(Frozen):
    """A person refused a proposal, with the reason the agent reads before it tries again."""

    type: Literal["AdapterRefused"] = "AdapterRefused"
    adapter: str
    version: int = Field(ge=1)
    digest: str
    environment: str
    reason: str


class AdapterRetired(Frozen):
    """A person withdrew an approved version: no later load may name it."""

    type: Literal["AdapterRetired"] = "AdapterRetired"
    adapter: str
    version: int = Field(ge=1)
    digest: str
    environment: str
    reason: str


# --- The meta level (design note 049) ------------------------------------------------------


class MetaEvaluated(Frozen):
    """One probe round of a direct meta-evaluation: a short round of `kind`'s improver under
    `config`, for `probe_agent` on `seed`, in the quarantined `probe_run`. `gain` is the
    round's best validation pass rate over its start's (a level-2 probe: the inner round's
    best direct score over its start's); `rollouts` are the episodes control counted."""

    type: Literal["MetaEvaluated"] = "MetaEvaluated"
    kind: ImproverKind
    config: str
    probe_agent: str
    seed: int = Field(ge=0)
    purpose: Literal["search", "gate"]
    round: str
    probe_run: str
    probe_round: str
    start: str
    best: str | None
    gain: float
    rollouts: int = Field(ge=0)
    alarms: int = Field(default=0, ge=0)
    # The level-2 config whose meta round ran this probe; none at the gate.
    improver_config: str | None = Field(default=None, exclude_if=_unset)


# --- People in the loop (design note 060) --------------------------------------------------

RequestRoute = Literal["review_desk", "gate", "plugins", "alarms"]
# In the loop, the work waits for a person; on the loop, it goes on while a person samples it.
RequestLoop = Literal["in", "on"]
RequestPurpose = Literal["intervention", "verification", "decision"]
RequestReason = Literal[
    "handoff",
    "supervised_gate",
    "guard_hold",
    "autonomy_sample",
    "promotion_review",
    "plugin_approval",
    "alarm",
]
SubjectKind = Literal["episode", "case", "decision", "promotion", "plugin", "alarm"]
ReviewVerdict = Literal["ok", "rework", "grade_wrong"]


class RequestSubject(Frozen):
    """What a person looks at: an episode or case id, the seq of a gate decision or of a
    promotion, a plugin candidate, or an alarm's id."""

    kind: SubjectKind
    id: str


class PersonRequested(Frozen):
    """Work routed to a person, raised by the system. Answered once, by the first answer that
    names it; `answerers` are who may answer, copied from the constitution's routing rules."""

    type: Literal["PersonRequested"] = "PersonRequested"
    route: RequestRoute
    loop: RequestLoop
    purpose: RequestPurpose
    reason: RequestReason
    subject: RequestSubject
    answerers: tuple[PersonKind, ...] = Field(min_length=1)
    agent: str | None = None
    department: str | None = None
    layer: Layer | None = None
    note: str = ""


class PanelAnswered(Frozen):
    """One panel member's answer to a request (note 122 §3): recorded by the simulated person
    with its persona's digest; it closes nothing, the panel's outcome does."""

    type: Literal["PanelAnswered"] = "PanelAnswered"
    request: int = Field(ge=0)
    verdict: str = Field(min_length=1)
    note: str = ""


class PanelSplit(Frozen):
    """A panel whose members answered differently (note 122 §3): every member's verdict by
    persona. Never resolved by a vote: the request stays open for a real person."""

    type: Literal["PanelSplit"] = "PanelSplit"
    request: int = Field(ge=0)
    verdicts: dict[str, str] = Field(min_length=2)


class EpisodeReviewed(Frozen):
    """A person's verdict on one episode (note 059): `ok`, `rework` (a person had to step in or
    redo it) or `grade_wrong` (the grader's verdict is wrong). Never a sealed episode."""

    type: Literal["EpisodeReviewed"] = "EpisodeReviewed"
    episode_id: str
    agent: str
    department: str
    task_id: str
    verdict: ReviewVerdict
    note: str = ""
    case: str | None = None
    request: int | None = Field(default=None, ge=0)


class RequestAcknowledged(Frozen):
    """A person saw an on-the-loop request and let the work stand: an alarm looked into, or an
    autonomous promotion kept."""

    type: Literal["RequestAcknowledged"] = "RequestAcknowledged"
    request: int = Field(ge=0)
    verdict: Literal["acknowledged", "kept"]
    note: str = ""


class RequestWithdrawn(Frozen):
    """The system closes a request no person needs to answer any more: its decision was
    superseded or its incumbent changed."""

    type: Literal["RequestWithdrawn"] = "RequestWithdrawn"
    request: int = Field(ge=0)
    reason: str


JudgeHost = Literal["langfuse", "genai_eval", "scripted"]


class EvaluationScored(Frozen):
    """A rubric judge's advisory score on one train, validation or floor episode (note 059):
    task completion or work quality. Recorded by the system; sealed episodes are judged
    inside the grader and leave it as aggregates only. A judge never decides a gate."""

    type: Literal["EvaluationScored"] = "EvaluationScored"
    episode_id: str
    agent: str
    department: str
    task_id: str
    rubric: str
    rubric_digest: str
    judge: str
    host: JudgeHost
    score: float = Field(ge=0, le=1)
    feedback: str = ""


# --- The layer experiment (design note 098) ------------------------------------------------


class LabPlanned(Frozen):
    """A layer experiment's run is planned: its budget, panel, baseline and estimates."""

    type: Literal["LabPlanned"] = "LabPlanned"
    experiment: str
    seed: int
    agent: str
    departments: tuple[str, ...]
    profile: str
    publishable: bool
    budget_eur: float | None
    budget_usd: float | None
    budget_tokens: int | None
    usd_per_eur: float
    rate_date: str | None
    layers: tuple[LabLayer, ...]
    panel: tuple[PanelItem, ...]
    baseline: LabConfig
    estimates: Estimates
    # The model per role under the profile, each option's model, the price table's date.
    models: dict[str, str]
    options: dict[str, str]
    prices: str | None
    commit: str | None
    policy: dict[str, JsonValue]
    # Design note 103: what the run's spend is read from: the gateway's usage stream, or the
    # episodes' archives and the learners' reports, a partial meter; omitted for runs from
    # before the meter and for the synthetic world.
    meter: MeterSource | None = Field(default=None, exclude_if=_unset)
    # Design note 131: what a chained iteration took from the one before it; omitted for a
    # run with no previous iteration, so recorded plans keep their hashes.
    carried: Carried | None = Field(default=None, exclude_if=_unset)
    # Design note 138: the schedule (omitted for note 098's Thompson draw), and, note 136 §2,
    # each model option's settings as the run's profile resolved them (omitted when empty).
    schedule: Schedule | None = Field(default=None, exclude_if=_unset)
    option_settings: dict[str, OptionSettings] = Field(
        default_factory=dict[str, OptionSettings], exclude_if=lambda value: not value
    )
    # Design note 138 §8: the start's model in words ("Qwen3.5 4B, low reasoning").
    start_label: str | None = Field(default=None, exclude_if=_unset)
    # Design note 142 (B142.8): the lab runner model the learners call (none: the profile's
    # own routes) and its model; omitted when unset.
    lab_runner: str | None = Field(default=None, exclude_if=_unset)
    lab_runner_model: str | None = Field(default=None, exclude_if=_unset)
    # Design note 143: an experiment over the environment's processes, and what its
    # scenarios' layout exercises (B143.8); both omitted when unset.
    subject: Literal["scenarios"] | None = Field(default=None, exclude_if=_unset)
    coverage: LayoutCoverage | None = Field(default=None, exclude_if=_unset)
    # Design note 144 §6 (B144.18): the experiment's deadline, an ISO 8601 UTC time from the
    # submission's `--until`; omitted when unset.
    until: str | None = Field(default=None, exclude_if=_unset)


class LabStepped(Frozen):
    """One step: the baseline's panel, or one layer's candidate against the incumbent, with
    why the layer was chosen, the panel evidence, the decision and what the step spent."""

    type: Literal["LabStepped"] = "LabStepped"
    step: int = Field(ge=0)
    layer: StepLayer
    phase: Phase
    draws: tuple[Draw, ...] = ()
    incumbent: LabConfig
    candidate: LabConfig | None
    runs: tuple[PanelRun, ...] = ()
    paired: Paired | None
    outcome: StepOutcome
    reasons: tuple[str, ...]
    spend: SpendTotal
    seconds: float = Field(ge=0)
    round: str | None = None
    episodes: int = Field(default=0, ge=0)
    reused: int = Field(default=0, ge=0)
    # What a promotion changed, read from the artefacts when it was decided, so the
    # scorecard folds from the log alone.
    innovation: Innovation | None = None
    # Design note 102: each curriculum variant's graded episodes in the step's round, from
    # control's ledger, and why the round stopped before its budget's end; both omitted when
    # empty, so recorded steps keep their hashes.
    exposure: dict[str, int] = Field(
        default_factory=dict[str, int], exclude_if=lambda value: not value
    )
    stopped: RoundStop | None = Field(default=None, exclude_if=_unset)
    # Design note 131: the step's frontier evidence under frontier adoption; omitted when
    # unset, so recorded steps keep their hashes.
    frontier: FrontierGain | None = Field(default=None, exclude_if=_unset)
    # Design note 137: the confirmation on fresh customers, the stop of a curtailed panel, and
    # the run a start's panel reused episodes from; omitted when unset, so recorded steps keep
    # their hashes.
    confirmation: Confirmation | None = Field(default=None, exclude_if=_unset)
    curtailed: Curtailed | None = Field(default=None, exclude_if=_unset)
    reused_from: str | None = Field(default=None, exclude_if=_unset)
    # Design note 138: the step's attempt in its phase (from 1), the candidate in words, and
    # why its panel stopped early; omitted when unset, so recorded steps keep their hashes.
    attempt: int | None = Field(default=None, ge=1, exclude_if=_unset)
    label: str | None = Field(default=None, exclude_if=_unset)
    early: EarlyStop | None = Field(default=None, exclude_if=_unset)
    # Design note 139: a confirmation's branch (`confirms`), and a validation's combination: the
    # steps it takes pieces from, each piece's source, and the positive branches it left out
    # with why; all omitted when unset, so recorded steps keep their hashes.
    confirms: int | None = Field(default=None, ge=0, exclude_if=_unset)
    combines: tuple[int, ...] = Field(default=(), exclude_if=lambda value: not value)
    parts: tuple[CombinedPart, ...] = Field(default=(), exclude_if=lambda value: not value)
    left_out: tuple[LeftOut, ...] = Field(default=(), exclude_if=lambda value: not value)
    # Design note 143: the agent a step changes, and the screen that measured its
    # intervention (B143.13); both omitted when unset.
    agent: str | None = Field(default=None, exclude_if=_unset)
    screen: ScreenVerdict | None = Field(default=None, exclude_if=_unset)


class LabStepStarted(Frozen):
    """Design note 138 §8: a step begins: its loop's phase, its attempt of those planned, the
    candidate in words and the panel items it may play, so the page says what is running."""

    type: Literal["LabStepStarted"] = "LabStepStarted"
    step: int = Field(ge=0)
    layer: StepLayer
    label: str
    items: int = Field(ge=0)
    attempt: int | None = Field(default=None, ge=1, exclude_if=_unset)
    of: int | None = Field(default=None, ge=1, exclude_if=_unset)
    option: str | None = Field(default=None, exclude_if=_unset)
    # Design note 140 §3: a confirmation's or a validation's step says so, with the steps it
    # confirms or combines, for the in-flight line; omitted when unset.
    phase: Phase | None = Field(default=None, exclude_if=_unset)
    combines: tuple[int, ...] = Field(default=(), exclude_if=lambda value: not value)
    # Design note 143: the agent the step changes; omitted when unset.
    agent: str | None = Field(default=None, exclude_if=_unset)


class PhaseDiagnosed(Frozen):
    """Design note 138 §4: a phase's start played on train tasks, and its failure clusters,
    which the planner and the attempts read."""

    type: Literal["PhaseDiagnosed"] = "PhaseDiagnosed"
    layer: LabLayer
    config: LabConfig
    runs: tuple[PanelRun, ...]
    clusters: tuple[DiagnosedCluster, ...] = ()
    reused: int = Field(default=0, ge=0)
    seconds: float = Field(default=0, ge=0)
    spend: SpendTotal = Field(default_factory=SpendTotal)
    # Design note 139 §3: the failed validation whose combination this diagnoses (none: the
    # loop's start); design note 141 §1: the located turn of each graded episode, by episode
    # id. Both omitted when unset.
    of_step: int | None = Field(default=None, ge=0, exclude_if=_unset)
    turns: dict[str, LocatedTurn] = Field(
        default_factory=dict[str, LocatedTurn], exclude_if=lambda value: not value
    )


class LoopPlanned(Frozen):
    """Design note 138 §3: a learning loop's plan: the phase it runs (none: nothing is left),
    the layers it skips and why, and the planner's answer, or the fixed plan and why the
    planner's was discarded; the dossier the planner read, line by line."""

    type: Literal["LoopPlanned"] = "LoopPlanned"
    loop: int = Field(ge=1)
    phase: LabLayer | None
    attempts: int = Field(ge=0)
    options: tuple[str, ...] = ()
    skipped: tuple[SkippedLayer, ...] = ()
    summary: str
    focus: str = ""
    hypotheses: tuple[str, ...] = ()
    avoid: tuple[str, ...] = ()
    source: Literal["planner", "fixed"]
    discarded: str = ""
    dossier: tuple[str, ...] = ()
    expected_minutes: float | None = Field(default=None, ge=0, exclude_if=_unset)
    tokens: int = Field(default=0, ge=0)
    # Design note 143: the agent the loop changes at all four layers, and its store; both
    # omitted when unset.
    agent: str | None = Field(default=None, exclude_if=_unset)
    store: str | None = Field(default=None, exclude_if=_unset)


class AttemptProposed(Frozen):
    """Design note 138 §4: an attempt's analysis and its change, before its panel: the
    configuration it builds on and the candidate (none: refused before its panel, and why),
    the change in lines, and how many of its reflection calls hit their token limit."""

    type: Literal["AttemptProposed"] = "AttemptProposed"
    step: int = Field(ge=0)
    layer: LabLayer
    attempt: int = Field(ge=1)
    surface: ChangeSurface
    analysis: Analysis | None
    parent: LabConfig
    candidate: LabConfig | None
    refused: str = ""
    lines: tuple[str, ...] = ()
    truncated: int = Field(default=0, ge=0)
    tokens: int = Field(default=0, ge=0)
    # Design note 141 §2: the attempt's variants, the chosen one's candidate first among them
    # when the screen chose it; each with its change in lines. Omitted when empty.
    variants: tuple["Variant", ...] = Field(default=(), exclude_if=lambda value: not value)
    # Design note 159 §8 (B159.9): what a step run again reads back with the change, so it asks
    # no learner twice: the learner's round, what the ask spent and the episodes it played, and
    # the variant the screen chose. §6 (B159.16): the run a copied change was proposed in. All
    # omitted when unset, so recorded proposals keep their hashes.
    round: str | None = Field(default=None, exclude_if=_unset)
    spend: SpendTotal | None = Field(default=None, exclude_if=_unset)
    episodes: int | None = Field(default=None, exclude_if=_unset)
    chosen: int | None = Field(default=None, exclude_if=_unset)
    source: str | None = Field(default=None, exclude_if=_unset)

    @property
    def aim(self) -> str | None:
        return self.analysis.aim if self.analysis is not None else None


class Variant(Frozen):
    """Design note 141 §2: one of an attempt's variants: its number (from 1), its candidate
    (none: refused before its screen, and why) and its change in lines."""

    variant: int = Field(ge=1)
    candidate: LabConfig | None
    lines: tuple[str, ...] = ()
    refused: str = ""


class ScreenRan(Frozen):
    """Design note 141 §2 (B141.2, B141.6, B141.10): one variant's replay screen before an
    attempt's panel: its points, each arm's right answers per point, the fixes (failure points
    where the candidate was right more often than the start) and breaks (canaries where it was
    wrong more often), and whether it was screened out. It never adopts and never enters a
    loop's figures (B141.3)."""

    type: Literal["ScreenRan"] = "ScreenRan"
    step: int = Field(ge=0)
    attempt: int = Field(ge=1)
    variant: int = Field(ge=1)
    candidate: LabConfig
    start: LabConfig
    points: tuple[ScreenPoint, ...]
    answers: tuple[PointAnswers, ...]
    fixes: int = Field(ge=0)
    breaks: int = Field(ge=0)
    screened_out: bool
    chosen: bool = False
    tokens: int = Field(default=0, ge=0)
    seconds: float = Field(default=0, ge=0)
    reason: str = ""
    # Design note 159 §8 (B159.9): the screen's verdict, without its points and answers (they
    # are this event's own), which a step run again reads instead of screening again; omitted
    # when unset.
    verdict: ScreenVerdict | None = Field(default=None, exclude_if=_unset)
    # Design note 166, part 1 (B166.1): a change set's screen in a loop of the harness: the
    # change set's record, the loop, what it read, and (B166.7) the start's answers this
    # screen asked itself, a point of `points` each (`start_points`), which a later screen
    # of the same start configuration reads and does not ask again. Each omitted when unset.
    change_set: str | None = Field(default=None, exclude_if=_unset)
    loop: int | None = Field(default=None, exclude_if=_unset)
    reading: ScreenReading | None = Field(default=None, exclude_if=_unset)
    start_points: tuple[ScreenPoint, ...] = Field(default=(), exclude_if=lambda v: not v)
    start_answers: tuple[PointAnswers, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 169, part 7 (B169.26, B169.13): under version 2, the start's second answers
    # at the screened points (each point's, in the order of `points`), the start read against
    # itself, and whether the change's reading is ambiguous. Each omitted when unset.
    start_again: tuple[PointAnswers, ...] = Field(default=(), exclude_if=lambda v: not v)
    itself: ScreenReading | None = Field(default=None, exclude_if=_unset)
    ambiguous: bool = Field(default=False, exclude_if=lambda v: not v)
    # Design note 169, part 5 (B169.16): under version 2, the tools the agent's source cases
    # show it writing (every guard candidate's and failure point's, not only those screened):
    # the risks a guard point may cover. Omitted when unset.
    risks: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)


class PhaseFinished(Frozen):
    """Design note 138 §6: a phase's end: its steps, the step it adopted (none), the finding
    in one sentence, the decision's gain and 95% interval, the gain it could detect on the
    items it played, and whether its layer is settled and why."""

    type: Literal["PhaseFinished"] = "PhaseFinished"
    loop: int = Field(ge=1)
    layer: LabLayer
    steps: tuple[int, ...] = ()
    adopted: int | None = None
    finding: str
    gain: float | None = None
    low: float | None = None
    high: float | None = None
    detectable: float | None = None
    settled: bool = False
    settled_reason: str = ""
    minutes: float = Field(default=0, ge=0)
    episodes: int = Field(default=0, ge=0)
    # Design note 139 §4: the positive branches, the step whose measurement decided the
    # adoption (a confirmation or a validation; none: nothing adopted), and a failed validation
    # whose combination is passed on as a note; all omitted when unset.
    positive: tuple[int, ...] = Field(default=(), exclude_if=lambda value: not value)
    adopted_by: int | None = Field(default=None, ge=0, exclude_if=_unset)
    unconfirmed: int | None = Field(default=None, ge=0, exclude_if=_unset)


class ScenariosRan(Frozen):
    """Design note 143 §2, B143.9, B143.14: a run of the processes: every scenario of a layout
    played once with one configuration, each journey with its visits, each visit with its
    grade, agent, seats, hand-overs, seconds and located failure. A loop's start is copied
    from the run it reuses (`source`); a run after an adoption names its suspected breaks and
    the screen's predictions beside what happened; a repeat names the steps it withdrew."""

    type: Literal["ScenariosRan"] = "ScenariosRan"
    purpose: ScenariosPurpose
    layout: str
    config: LabConfig
    journeys: tuple[JourneyRecord, ...]
    seconds: float = Field(default=0, ge=0)
    step: int | None = Field(default=None, ge=0, exclude_if=_unset)
    source: str | None = Field(default=None, exclude_if=_unset)
    breaks: tuple[BreakCheck, ...] = Field(default=(), exclude_if=lambda value: not value)
    checks: tuple[PredictionCheck, ...] = Field(default=(), exclude_if=lambda value: not value)
    withdrawn: tuple[int, ...] = Field(default=(), exclude_if=lambda value: not value)


class AgentsRanked(Frozen):
    """B143.11: the agents ranked on a loop's start: most located failures first, then the
    most seconds a visit; the agent the loop takes (none: every agent is set aside, and the
    chain stops), and why in words."""

    type: Literal["AgentsRanked"] = "AgentsRanked"
    loop: int = Field(ge=1)
    ranks: tuple[AgentRank, ...]
    chosen: str | None
    reason: str
    # Design note 156 §4 (D2, B156.17): the runner's clock when the loop was ranked, so a loop
    # resumed after a restart counts its minutes from here; omitted when unset, so recorded
    # envelopes keep their hashes.
    began: float | None = Field(default=None, exclude_if=_unset)


class AgentLoopFinished(Frozen):
    """B143.12, B143.15: a learning loop's end for its agent: its steps, the steps adopted
    and those withdrawn by a settled break, the finding in counts, its minutes, episodes and
    screen asks, the agent's failures at its start (journey, store and kind, for the set-aside
    rule) and whether it adopted nothing."""

    type: Literal["AgentLoopFinished"] = "AgentLoopFinished"
    loop: int = Field(ge=1)
    agent: str
    store: str
    steps: tuple[int, ...] = ()
    adopted: tuple[int, ...] = ()
    withdrawn: tuple[int, ...] = ()
    finding: str
    minutes: float = Field(default=0, ge=0)
    episodes: int = Field(default=0, ge=0)
    asks: int = Field(default=0, ge=0)
    failures: tuple[str, ...] = ()
    nothing_adopted: bool = False
    # Design note 150 §9: who adopted, recorded from 19 Nov 2026; omitted when unset, so
    # recorded envelopes keep their hashes.
    adopted_by: Adopter | None = Field(default=None, exclude_if=_unset)
    # Design note 159, step 3 (B159.72): the experiment's rate of verified learning so far,
    # in words, as the run's report leads with it; omitted when unset.
    rate: str | None = Field(default=None, exclude_if=_unset)


class ModelsShortlisted(Frozen):
    """Design note 144 §3 (B144.1, B144.5): the models step's shortlist for an agent's first
    loop: the catalogue's options, each chosen with its reason, those left out with theirs,
    and whether the planner or the fixed rule chose (and why the fixed rule, when it did)."""

    type: Literal["ModelsShortlisted"] = "ModelsShortlisted"
    loop: int = Field(ge=1)
    agent: str
    store: str
    catalogue: tuple[str, ...] = ()
    chosen: tuple[ShortlistedOption, ...] = ()
    left_out: tuple[ShortlistedOption, ...] = ()
    source: Literal["planner", "fixed"]
    reason: str = ""


# `no_improvement` (two loops in a row that adopted nothing) stays for the runs that recorded
# it; since note 144 §9 (B144.17, amended 27 Oct) nothing writes it.
# Design note 154 §3 (B154.6): `nothing_measurable`, added.
# Design note 159, step 3: `no_candidate` (B159.51: no diagnosis can be tried),
# `no_diagnosis` (B159.52: the diagnostic agent returned none two loops in a row) and
# `not_admitted` (B159.58: the meter did not admit an agent), added.
# Design note 159, steps 4 and 5 (B159.83): `stopped` (the lab agent's `stop`) and
# `max_experiment_runs` (the last experiment run the ceiling allows has ended), added.
ChainStopReason = Literal[
    "no_improvement", "no_open_agent", "deadline", "nothing_measurable", "no_candidate",
    "no_diagnosis", "not_admitted", "stopped", "max_experiment_runs",
]  # fmt: skip


class ChainStopped(Frozen):
    """Design note 144 §6 (B144.17, B144.18): the chain stopped for the agents: the loop that
    would have played next, the reason and the reason in words, the loops played and the
    minutes left before the deadline (none without one)."""

    type: Literal["ChainStopped"] = "ChainStopped"
    loop: int = Field(ge=1)
    reason: ChainStopReason
    text: str
    loops: int = Field(ge=0)
    minutes_left: float | None = None


class ChainResumed(Frozen):
    """Design note 159, the open items (B159.47): a run that recorded the chain's stop for its
    deadline, or that ended at once because the chain had stopped, was started again under a
    deadline that lets its loop fit: the loop it now plays, the deadline in force from here
    (none: no deadline) and the reason in words. What the run recorded before it stays as a
    record; the run is no longer finished, and its stop no longer stops the chain."""

    type: Literal["ChainResumed"] = "ChainResumed"
    loop: int = Field(ge=1)
    until: str | None = None
    text: str


class LoopContinued(Frozen):
    """Design note 159, "The clock of a loop" (B159.104): a later attempt of the job took a
    loop of the harness up again on a run that held events and was not finished: the loop,
    and the seconds since the run's last event, when no attempt was running (waiting for
    models, a pause, the time between a failed attempt and the next). The loop's clock shows
    them as stopped and counts them in no stage and in no rate's hours (B159.103)."""

    type: Literal["LoopContinued"] = "LoopContinued"
    loop: int = Field(ge=1)
    stopped_seconds: float = Field(ge=0)


class MemoryUpdated(Frozen):
    """Design note 144 §1: the experiment memory as a loop leaves it: every agent's memory,
    the top open agent (none: no agent is open), the harness step's refused plugins and
    whether the plugin route is closed, and the stores whose environment search found nothing
    in its band."""

    type: Literal["MemoryUpdated"] = "MemoryUpdated"
    loop: int = Field(ge=1)
    agents: tuple[AgentMemory, ...] = ()
    next: str | None = None
    refused_plugins: int = Field(default=0, ge=0)
    plugin_route_closed: bool = False
    barren_stores: tuple[str, ...] = ()


class PlaysRecorded(Frozen):
    """Design note 154 §2 (B154.3): a run of the processes played more than once: the plays
    after its first (the `ScenariosRan` of the same purpose, which every decision reads), each
    of every journey of the layout. A loop's start copies its source's (`source`)."""

    type: Literal["PlaysRecorded"] = "PlaysRecorded"
    purpose: ScenariosPurpose
    layout: str
    plays: tuple[tuple[JourneyRecord, ...], ...]
    source: str | None = Field(default=None, exclude_if=_unset)


class ReferenceRecorded(Frozen):
    """Design note 157 §3 (B157.10, B157.11): the plays of the experiment's start every run
    after an adoption is checked against, on the scenarios' layout, the first first. The first
    loop records them once its start has `reference_plays`; each later loop copies its start's
    run's (`source`), so its log stands alone."""

    type: Literal["ReferenceRecorded"] = "ReferenceRecorded"
    layout: str
    plays: tuple[tuple[JourneyRecord, ...], ...]
    source: str | None = Field(default=None, exclude_if=_unset)


class LoopChecked(Frozen):
    """Design note 157 §3 (B157.14 to B157.16): a loop's run after its adoptions, every play,
    against the reference, visit by visit: each visit's verdict, those broken that its start
    did not already read broken, and the steps reverted for them (every step the loop adopted
    when one is broken, else none)."""

    type: Literal["LoopChecked"] = "LoopChecked"
    loop: int = Field(ge=1)
    verdicts: tuple[VisitVerdict, ...]
    broken: tuple[VisitVerdict, ...] = ()
    reverted: tuple[int, ...] = ()


class ModelTried(Frozen):
    """Design note 157 §4 (B157.22): a models step's best option, past its screen and its
    replays, played on the evaluation layout and compared visit by visit with the noise floor
    (the starting checkpoint of the run the spec names, `floor`): its step, the agent, the
    configuration tried, every play, each visit's verdict and those broken. A step resumed
    after it reads it for the same candidate."""

    type: Literal["ModelTried"] = "ModelTried"
    step: int = Field(ge=0)
    agent: str
    candidate: LabConfig
    floor: str
    plays: tuple[tuple[JourneyRecord, ...], ...]
    verdicts: tuple[VisitVerdict, ...]
    broken: tuple[VisitVerdict, ...] = ()


class VisitsReplayed(Frozen):
    """Design note 156 §3 (B156.8 to B156.14): a positive step replayed on the visits it
    targets: its step and layer, the agent, each target, its replays with the change and
    without (in the same order, paired by the customer's seed), and the verdict."""

    type: Literal["VisitsReplayed"] = "VisitsReplayed"
    step: int = Field(ge=0)
    layer: LabLayer
    agent: str
    # The configuration with the change; a resumed step reads the replays only for the same.
    candidate: LabConfig
    targets: tuple[VisitTarget, ...]
    changed: tuple[tuple[VisitRecord, ...], ...]
    unchanged: tuple[tuple[VisitRecord, ...], ...]
    verdict: ReplayVerdict
    # Design note 158 (B158.21, B158.22): a class loop's held-out tasks' replays, or its canary
    # tasks'; omitted when unset, so recorded replays keep their hashes.
    # Design note 159 §6 (B159.14): or its pinned set's. Step 3 (B159.67): or a change set's
    # trial on its class's learning tasks.
    # Design note 170 (B170.20): or a registered confirmation's fresh groups.
    purpose: Literal["held_out", "canaries", "pinned", "trial", "audit", "confirmation"] | None = (
        Field(default=None, exclude_if=_unset)
    )
    # Design note 166, part 2 (B166.10): the runs that hold the plays of the arm without the
    # change, when it was read from the environment's record and not played; omitted when
    # unset.
    unchanged_from: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)
    # Design note 166, part 4 (B166.18): the look of a held-out reading these replays were
    # played for, from 1, when the lab agent sized the measurement; omitted when unset.
    look: int | None = Field(default=None, ge=1, exclude_if=_unset)
    # Design note 169, part 3 (B169.7, B169.9, B169.21): under version 2, each target's
    # replicate numbers (the customers' seeds) in the order played, the cohort the plays were
    # assigned for, and the identity they were played with. Each omitted when unset.
    assigned: tuple[tuple[int, ...], ...] = Field(default=(), exclude_if=lambda v: not v)
    cohort: str = Field(default="", exclude_if=lambda v: not v)
    identity: PlayIdentity | None = Field(default=None, exclude_if=_unset)


class SurveyRecorded(Frozen):
    """Design note 158 §2 (B158.7 to B158.11): one agent's survey: its train tasks played
    alone, once each, without hand-over notes, on the start's configuration: the tasks drawn,
    each visit with its grade, located failure and ending, and the run it was copied from (none
    when this run played it)."""

    type: Literal["SurveyRecorded"] = "SurveyRecorded"
    agent: str
    store: str
    tasks: tuple[str, ...]
    visits: tuple[VisitRecord, ...]
    seconds: float | None = Field(default=None, exclude_if=_unset)
    source: str | None = Field(default=None, exclude_if=_unset)
    # Design note 159, the open items (B159.48): the configuration the survey was played on,
    # recorded from 11 Dec 2026; omitted when unset, so recorded surveys keep their hashes. A
    # survey without it is never copied from the record.
    config: LabConfig | None = Field(default=None, exclude_if=_unset)


class ObservationRecorded(Frozen):
    """Design note 167, part 4 (B167.23): one agent's later observe under the evidence
    protocol, as a batch of its own: the configuration it was played on, how often each task
    was played, and each visit with the run and episode that hold it. The survey before it
    stays as recorded: it is the baseline."""

    type: Literal["ObservationRecorded"] = "ObservationRecorded"
    loop: int = Field(ge=1)
    experiment_run: int = Field(ge=1)
    agent: str
    store: str
    config: LabConfig
    plays: int = Field(ge=1)
    visits: tuple[VisitRecord, ...]


class ConfirmationRegistered(Frozen):
    """Design note 170, part 1 (B170.11): an experiment run's confirmation, registered before
    any of it is played: everything its claim depends on, and the registration's digest."""

    type: Literal["ConfirmationRegistered"] = "ConfirmationRegistered"
    loop: int = Field(ge=1)
    experiment_run: int = Field(ge=1)
    registration: ConfirmationRegistration
    digest: str


class ConfirmationRead(Frozen):
    """Design note 170, parts 3 and 4 (B170.14, B170.16): the one look of a registered
    confirmation: its reading, its slices and its claim, with the seconds and tokens its plays
    took."""

    type: Literal["ConfirmationRead"] = "ConfirmationRead"
    loop: int = Field(ge=1)
    experiment_run: int = Field(ge=1)
    registration: str
    reading: ConfirmationReading
    seconds: float = Field(default=0.0, ge=0.0)
    tokens: int = Field(default=0, ge=0)


class MechanismRegistered(Frozen):
    """Design note 173, experiment C (B173.14, B173.15): the design, recorded before anything
    is played: the agent and its store, the spec's sizes, the five arms with their
    configurations, the learning tasks by family and the pilot's, the families no task holds,
    and the minutes by stage C expects at its prior."""

    type: Literal["MechanismRegistered"] = "MechanismRegistered"
    agent: str
    store: str
    spec: MechanismSpec
    arms: tuple[MechanismArm, ...]
    targets: tuple[MechanismTarget, ...]
    pilot: tuple[str, ...]
    missing: tuple[str, ...] = ()
    expected: tuple[StageMinutes, ...]
    text: str


class MechanismPlayed(Frozen):
    """B173.16, B173.17: one round of C's plays: the pilot (round 0) or a main round, its
    replicate, the tasks it played and each arm's visits, by arm then task (the arms in
    `ARMS`' order), with its wall seconds."""

    type: Literal["MechanismPlayed"] = "MechanismPlayed"
    round: int = Field(ge=0)
    replicate: int = Field(ge=1)
    tasks: tuple[str, ...]
    arms: tuple[Arm, ...]
    visits: tuple[tuple[VisitRecord, ...], ...]
    seconds: float = Field(ge=0.0)


class MechanismPriced(Frozen):
    """B173.16: what the pilot priced, and the minutes past which C stops with no verdict."""

    type: Literal["MechanismPriced"] = "MechanismPriced"
    priced: Priced
    stop_minutes: float = Field(ge=0.0)


class MechanismRead(Frozen):
    """B173.17 to B173.20: C's reading after a round, `minutes` into C."""

    type: Literal["MechanismRead"] = "MechanismRead"
    reading: MechanismReading
    minutes: float = Field(ge=0.0)


class RankedCandidate(Frozen):
    """Design note 168 (B168.17): one diagnosis the loop could try: its record, its failure
    class, its agent, its place in the ranking from 1, the count it was ranked by and its
    held-out cases, a number only."""

    record: str
    statement: str
    agent: str
    rank: int = Field(ge=1)
    failed: int = Field(ge=0)
    held_out: int = Field(ge=0)
    # Design note 169 (B169.18, B169.19): under version 2, its score's range a minute, its
    # affected work per 1,000, its held-out groups, its line (both lines of what a verified
    # claim needs) and, for a candidate kept for exploration, why. Each omitted when unset.
    score: tuple[float, float] | None = Field(default=None, exclude_if=_unset)
    affected_per_1000: float | None = Field(default=None, exclude_if=_unset)
    groups: int | None = Field(default=None, ge=0, exclude_if=_unset)
    line: str = Field(default="", exclude_if=lambda v: not v)
    explore: str = Field(default="", exclude_if=lambda v: not v)


class LeftOutCandidate(Frozen):
    """Design note 168 (B168.17): one diagnosis the loop could not try, and why, in words."""

    record: str
    statement: str
    why: str


class CandidatesRanked(Frozen):
    """Design note 168 (B168.17): the diagnoses a learning loop of the harness chose from,
    recorded once where it chose: the record chosen (none when none could be tried), what
    the ranking counted (failed held-out cases, or under note 167 the failed learning work of
    the survey), each candidate with its place, and each left out with why."""

    type: Literal["CandidatesRanked"] = "CandidatesRanked"
    loop: int = Field(ge=1)
    experiment_run: int = Field(ge=0)
    chosen: str | None = None
    by: Literal["held_out", "source"] = "held_out"
    candidates: tuple[RankedCandidate, ...] = ()
    left_out: tuple[LeftOutCandidate, ...] = ()
    # The spec's evidence protocol (`harness.evidence`, note 167) when it set one; omitted
    # when unset. The log holds no other mark of it.
    protocol: int | None = Field(default=None, exclude_if=_unset)
    # Design note 169 (B169.20): under version 2, the neighbours whose order is not decided,
    # the cheapest observation that could decide it, the simple ranking's order and the
    # candidates that share failed work (each pair with how much). Each omitted when unset.
    undecided: tuple[tuple[str, str], ...] = Field(default=(), exclude_if=lambda v: not v)
    next_observation: str = Field(default="", exclude_if=lambda v: not v)
    simple: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    shared: tuple[tuple[str, str, int], ...] = Field(default=(), exclude_if=lambda v: not v)


class ClassNamed(Frozen):
    """Design note 158 §1 (B158.14 to B158.16): the failure class a learning loop learns,
    recorded once before its step; a loop resumed reads it."""

    type: Literal["ClassNamed"] = "ClassNamed"
    loop: int = Field(ge=1)
    failure_class: FailureClass
    tokens: int = Field(default=0, ge=0)
    # Design note 159 §6 (B159.16): the run the class was copied from; omitted when unset.
    source: str | None = Field(default=None, exclude_if=_unset)
    # Design note 159, step 3 (B159.63): the record id of the diagnosis the class was built
    # from; omitted when unset.
    diagnosis: str | None = Field(default=None, exclude_if=_unset)


class PinnedSetRecorded(Frozen):
    """Design note 159 §6 (B159.12, B159.13): one agent's pinned set: each task its survey
    passed, played `plays` times alone on `config` (the start's configuration); the plays, a
    row a task; the tasks passed at least `least` times; and the run it was copied from (none
    when this run played it)."""

    type: Literal["PinnedSetRecorded"] = "PinnedSetRecorded"
    agent: str
    store: str
    config: LabConfig
    tasks: tuple[str, ...]
    plays: tuple[tuple[VisitRecord, ...], ...]
    least: int = Field(ge=1)
    pinned: tuple[str, ...]
    seconds: float | None = Field(default=None, exclude_if=_unset)
    source: str | None = Field(default=None, exclude_if=_unset)


class PartitionsAssigned(Frozen):
    """Design note 159 §2 (B159.30): the units of work control drew into the learning and the
    held-out partition, by the seed; only the rows this assignment added."""

    type: Literal["PartitionsAssigned"] = "PartitionsAssigned"
    seed: int
    rows: tuple[Partition, ...]


class DiagnosisRecorded(Frozen):
    """Design note 159 §3 (B159.35, B159.36): a diagnosis the diagnostic agent returned, its
    record id (the digest of its content), the experiment and experiment run it belongs to,
    and what its class query selects on the two partitions once control has counted it."""

    type: Literal["DiagnosisRecorded"] = "DiagnosisRecorded"
    record: str
    diagnosis: Diagnosis
    experiment: str
    experiment_run: int = Field(ge=0)
    loop: int | None = Field(default=None, exclude_if=_unset)
    counts: ClassCounts | None = Field(default=None, exclude_if=_unset)
    # The agent's metered use: its iterations and its calls to the second model.
    iterations: int | None = Field(default=None, exclude_if=_unset)
    sub_calls: int | None = Field(default=None, exclude_if=_unset)


class MoveMade(Frozen):
    """Design note 159, step 3 (B159.60): one move of a learning loop of the harness, recorded
    once when it ends: its number in the loop's fixed order, its tool, why it was made or
    skipped, the record it returned, and its seconds and tokens."""

    type: Literal["MoveMade"] = "MoveMade"
    loop: int = Field(ge=1)
    move: Move
    # Steps 4 and 5 (B159.95): the experiment run the move belongs to, recorded under the
    # lab agent; omitted when unset (step 3's one experiment run, 1), so recorded moves keep
    # their hashes.
    experiment_run: int | None = Field(default=None, ge=1, exclude_if=_unset)


class PlanRecorded(Frozen):
    """Design note 159, step 3 (B159.64): the performance agent's plan for a diagnosis, or its
    answer that the diagnosis is not supported; its record id (the digest of its content),
    the experiment and experiment run it belongs to, and the records it answers."""

    type: Literal["PlanRecorded"] = "PlanRecorded"
    record: str
    loop: int = Field(ge=1)
    experiment: str
    experiment_run: int = Field(ge=0)
    plan: ImprovementPlan
    answers: tuple[str, ...] = ()


class ChangeSetRecorded(Frozen):
    """Design note 159, step 3 (B159.65): a change set control checked and registered: its
    surfaces and lines, the candidate configuration of its agent that carries it, and the
    plan it answers."""

    type: Literal["ChangeSetRecorded"] = "ChangeSetRecorded"
    record: str
    loop: int = Field(ge=1)
    experiment: str
    experiment_run: int = Field(ge=0)
    change_set: ChangeSetRecord
    candidate: LabConfig
    answers: tuple[str, ...] = ()


class ResultRecorded(Frozen):
    """Design note 159, step 3 (B159.68): what a learning loop measured for its diagnosis and
    change set, with the verdict in words; recorded once a loop that chose a diagnosis."""

    type: Literal["ResultRecorded"] = "ResultRecorded"
    record: str
    loop: int = Field(ge=1)
    experiment: str
    experiment_run: int = Field(ge=0)
    result: LoopResult


class MemoryWritten(Frozen):
    """Design note 159, step 3 (B159.70): one entry the tracker agent wrote to a memory bank
    in a loop, as the `memory` server acknowledged it."""

    type: Literal["MemoryWritten"] = "MemoryWritten"
    loop: int = Field(ge=1)
    entry: MemoryEntry


class ExperimentRunStarted(Frozen):
    """Design note 159, steps 4 and 5 (B159.95): one start of the lab agent within an
    experiment, recorded by the loop that opens it: its number, the most the experiment may
    have, and the strategy in force as it opens (its version and its parts)."""

    type: Literal["ExperimentRunStarted"] = "ExperimentRunStarted"
    loop: int = Field(ge=1)
    experiment: str
    experiment_run: int = Field(ge=1)
    of: int = Field(ge=1)
    strategy: Strategy
    # Design note 169, part 8 (B169.29): under version 2, the protocol, the start, the lab
    # runner (kind, model, effort), the caps, the strategy's digest and each agent's
    # configuration digest. Each omitted when unset.
    protocol: int | None = Field(default=None, exclude_if=_unset)
    start: str = Field(default="", exclude_if=lambda v: not v)
    lab_runner: tuple[tuple[str, str], ...] = Field(default=(), exclude_if=lambda v: not v)
    caps: tuple[tuple[str, int], ...] = Field(default=(), exclude_if=lambda v: not v)
    strategy_digest: str = Field(default="", exclude_if=lambda v: not v)
    digests: tuple[tuple[str, str], ...] = Field(default=(), exclude_if=lambda v: not v)


class ExperimentRunEnded(Frozen):
    """Design note 159, steps 4 and 5 (B159.95, B159.99): an experiment run's end, recorded by
    its last loop: why it ended, the strategy version it ran on, its loops, the points its
    adopted change sets gained on held-out cases, the hours and tokens of its moves, its rate
    in words, and the experiment's strategies compared so far, in words."""

    type: Literal["ExperimentRunEnded"] = "ExperimentRunEnded"
    loop: int = Field(ge=1)
    experiment: str
    experiment_run: int = Field(ge=1)
    reason: str
    strategy: int = Field(ge=1)
    loops: int = Field(ge=0)
    gain_points: float = 0.0
    hours: float = Field(default=0.0, ge=0)
    tokens: int = Field(default=0, ge=0)
    per_hour: float = 0.0
    rate: str = ""
    strategies: str = ""
    # Design note 162 §6 (B162.14, B162.17): the points of adoptions no check covered, the
    # loops its end check reverted, and the check's line; `gain_points` and `per_hour` are of
    # checked gains only. Omitted when unset.
    provisional_points: float = Field(default=0.0, exclude_if=lambda value: not value)
    reverted: tuple[int, ...] = Field(default=(), exclude_if=lambda value: not value)
    check: str = Field(default="", exclude_if=lambda value: not value)
    # Design note 166, part 4 (B166.26, B166.29): why each provisional gain is provisional,
    # every decision of the experiment run in words (who decided, the reason, the rule's line
    # and what the checks found), and those where the lab agent and the rule differed. Each
    # omitted when empty.
    provisional_why: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)
    decisions: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)
    differed: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)
    # Design note 169, part 5: under version 2, the experiment run's report in lines
    # (coverage, claims, the screen's record). Omitted when empty.
    report: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)


# Design note 166, part 4: `asked` is a check the lab agent asked for with the move `check`
# (it reverts nothing), `revert` the record of an adoption the lab agent withdrew with the
# move `revert` (it played nothing).
CheckKind = Literal["early", "end", "repeat", "asked", "revert"]


class CheckStarted(Frozen):
    """Design note 162 (B162.11, B162.13): a check of the processes begins: the loop whose run
    records it, its experiment run, whether a signal called for it inside the loop (`early`)
    or the experiment run's end did (`end`), and the loops whose adoptions it covers. The
    clock reads the check's stage from it."""

    type: Literal["CheckStarted"] = "CheckStarted"
    loop: int = Field(ge=1)
    experiment: str = ""
    experiment_run: int = Field(ge=0)
    kind: CheckKind
    covers: tuple[int, ...] = ()


class CheckPlayed(Frozen):
    """Design note 162 (B162.11 to B162.15): the processes played on one configuration and
    read against the reference, visit by visit. `covers` are the loops whose adoptions the
    configuration holds; `plays` are each play's journeys (a later batch holds only the
    journeys still worth playing, B162.12) and `batches` the plays of each batch. A `repeat`
    follows a check that read broken: the newest covered loop (`withdrawn`) was taken out
    before it and only the journeys of the broken visits were played. `checked` are the loops
    this record makes checked (its `covers`, when nothing is broken), `reverted` the loops it
    reverts, and `in_effect` the configuration in effect after it."""

    type: Literal["CheckPlayed"] = "CheckPlayed"
    loop: int = Field(ge=1)
    experiment: str = ""
    experiment_run: int = Field(ge=0)
    kind: CheckKind
    covers: tuple[int, ...] = ()
    config: LabConfig
    reference_plays: int = Field(ge=0)
    plays: tuple[tuple[JourneyRecord, ...], ...] = ()
    batches: tuple[int, ...] = ()
    verdicts: tuple[VisitVerdict, ...] = ()
    broken: tuple[VisitVerdict, ...] = ()
    signals: tuple[Signal, ...] = Field(default=(), exclude_if=lambda value: not value)
    withdrawn: int | None = Field(default=None, exclude_if=_unset)
    checked: tuple[int, ...] = ()
    reverted: tuple[int, ...] = ()
    in_effect: LabConfig
    text: str = ""
    # Design note 166, part 4 (B166.21): the reason of a revert that the lab agent decided.
    reason: str = Field(default="", exclude_if=lambda value: not value)


class ReviewRecorded(Frozen):
    """Design note 159, steps 4 and 5 (B159.92): the diagnostic agent's review of a diagnosis
    or a plan: its record id (the digest of its content), the experiment and experiment run
    it belongs to, and the record it answers."""

    type: Literal["ReviewRecorded"] = "ReviewRecorded"
    record: str
    loop: int = Field(ge=1)
    experiment: str
    experiment_run: int = Field(ge=1)
    review: Review
    answers: tuple[str, ...] = ()


class StrategyRevised(Frozen):
    """Design note 159, steps 4 and 5 (B159.97): a new version of the lab agent's strategy,
    recorded as the first move of an experiment run after the first and in force from it."""

    type: Literal["StrategyRevised"] = "StrategyRevised"
    loop: int = Field(ge=1)
    experiment: str
    experiment_run: int = Field(ge=1)
    strategy: Strategy


class BaselineKept(Frozen):
    """Design note 154 §7 (B154.13): a learning loop of an experiment pinned to a version of
    its baseline found the workspace's content changed since that version (a rebuilt rollout,
    a route, an agent's artefacts) and keeps the version its experiment started with: the
    lineage, the version kept, its run, and the fields that changed."""

    type: Literal["BaselineKept"] = "BaselineKept"
    baseline: str
    version: int = Field(ge=1)
    run: str
    changed: tuple[str, ...] = ()


class ProcessStepRecord(Frozen):
    """One step of a process as a change records it: an agent's, or a person's, named by the
    environment's word for the role. Exactly one of the two."""

    agent: str | None = None
    person: str | None = None

    @model_validator(mode="after")
    def _one_doer(self) -> Self:
        if (self.agent is None) == (self.person is None):
            raise ValueError("a process step names an agent or a person, exactly one")
        return self


class ProcessChanged(Frozen):
    """Design note 146 (B146.18, B146.23): a process's steps as a change makes them. `trial`
    while the change is tried, `adopted` once it holds from then on, `withdrawn` when a trial
    ends without adoption: the process is then as it was before the trial, and the event
    carries no steps. `candidate` names the artefact that proposed it, when one did."""

    type: Literal["ProcessChanged"] = "ProcessChanged"
    process: str = Field(min_length=1)
    steps: tuple[ProcessStepRecord, ...] = ()
    status: Literal["trial", "adopted", "withdrawn"]
    candidate: str | None = None
    reason: str = ""

    @model_validator(mode="after")
    def _steps_fit_status(self) -> Self:
        if self.status == "withdrawn" and self.steps:
            raise ValueError("a withdrawn change carries no steps: the process is as before")
        if self.status != "withdrawn" and not self.steps:
            raise ValueError("a change on trial or adopted carries the process's steps")
        return self


class EpisodeAborted(Frozen):
    """Design note 138 §2: control stopped an episode whose panel had stopped; it is never
    graded, counted or retried."""

    type: Literal["EpisodeAborted"] = "EpisodeAborted"
    episode_id: str
    agent: str
    department: str
    task_id: str
    reason: str


class LabInterrupted(Frozen):
    """The run stopped for a person (design note 102): a defect, a spent gateway budget or a
    meter that lost records (note 103). It is not finished: running it again resumes after its
    last recorded step."""

    type: Literal["LabInterrupted"] = "LabInterrupted"
    reason: InterruptReason
    step: int = Field(ge=0)
    text: str


class LabStopped(Frozen):
    """A layer stopped, or (no layer) the run did; the run's stop carries the meter's total."""

    type: Literal["LabStopped"] = "LabStopped"
    layer: LabLayer | None
    reason: StopReason
    step: int = Field(ge=0)
    text: str
    spend: SpendTotal | None = None
    # Design note 103: model calls the gateway refused during the run that named no account;
    # reported, not a defect. Omitted when unset.
    refused_unattributed: int | None = Field(default=None, ge=0, exclude_if=_unset)


class LabMeasured(Frozen):
    """The final configuration against the baseline on the sealed set, fresh seeds."""

    type: Literal["LabMeasured"] = "LabMeasured"
    final: LabConfig
    baseline: LabConfig
    sealed: SealedEvidence
    spend: SpendTotal


# --- Baseline conditions (design note 119), in the workspace's baselines log ---------------


class BaselineVersionAdopted(Frozen):
    """A person adopts the next version of a baseline (B119.1), or the system records a new
    scan an experiment needs (`source`, note 134). `content` is the version's configuration
    and scan; `content_id` its digest, `behaviour_id` the same without the task catalogue,
    which keys its baseline condition."""

    type: Literal["BaselineVersionAdopted"] = "BaselineVersionAdopted"
    baseline: str
    version: int = Field(ge=1)
    parent: int | None = Field(default=None, ge=1)
    reason: BaselineReason
    # The experiment run and candidates taken in, the scan's digests, or the earlier version.
    cites: tuple[str, ...] = ()
    content: Document
    content_id: str
    behaviour_id: str
    # The fields that differ from the parent, per layer and per scan field.
    diff: tuple[str, ...] = ()
    note: str = ""
    # Design note 134: a version no person adopted, the system's scan for an experiment
    # (`generated`) or a production environment's record (`extracted`, not built yet).
    # Omitted for a person's version, so recorded envelopes keep their hash.
    source: BaselineSource | None = Field(default=None, exclude_if=_unset)

    @model_validator(mode="after")
    def _cited(self) -> Self:
        if self.reason in ("incorporate", "rollback") and not self.cites:
            raise ValueError(f"cites: a version adopted to {self.reason} names what it takes in")
        if self.source is not None and self.reason != "new_scan":
            raise ValueError(f"source: a {self.source} version is a new scan, not {self.reason}")
        if self.version > 1 and self.parent is None:
            raise ValueError("parent: a version after the first names its parent")
        return self


class ConditionItemRecorded(Frozen):
    """One episode of a baseline condition: a version's behaviour on one profile, one task's
    content and one repeat (note 119). Recorded once; a second record of the same item is
    refused."""

    type: Literal["ConditionItemRecorded"] = "ConditionItemRecorded"
    condition: str
    baseline: str
    version: int = Field(ge=1)
    profile: str
    part: ConditionPart
    department: str
    task_id: str
    task_digest: str
    repeat: int = Field(ge=0)
    block: int | None = Field(default=None, ge=0)
    episode_id: str
    run: str
    trajectory: str
    outcome: ItemOutcome
    reason: str = ""
    tokens: tuple[RoleTokens, ...] = ()
    cost_usd: float | None = Field(default=None, ge=0)
    seconds: float | None = Field(default=None, ge=0)


class ConditionFingerprinted(Frozen):
    """What a condition was measured with (note 119): the fingerprint later readings are
    compared with, recorded before its first item and again when a person's new scan of the
    same behaviour clears a flag."""

    type: Literal["ConditionFingerprinted"] = "ConditionFingerprinted"
    condition: str
    fingerprint: Document


class ConditionDerived(Frozen):
    """A condition re-priced, re-folded or re-graded from stored data; nothing played."""

    type: Literal["ConditionDerived"] = "ConditionDerived"
    condition: str
    kind: DerivationKind
    source: str
    items: int = Field(ge=0)


class ConditionFlagged(Frozen):
    """A fingerprint field that reaches an episode changed: claims against the condition are
    refused until a person records a new scan (B119.3)."""

    type: Literal["ConditionFlagged"] = "ConditionFlagged"
    condition: str
    fields: tuple[str, ...]
    change: ChangeClass = "ask"
    text: str = ""


class ConditionWaived(Frozen):
    """A person accepts changed fields for a condition; never a changed model version."""

    type: Literal["ConditionWaived"] = "ConditionWaived"
    condition: str
    fields: tuple[str, ...]
    reason: str


class SentinelRecorded(Frozen):
    """A baseline replay an experiment ran on measured held-out tasks, for the drift estimate
    every experiment's replays pool into (B119.11)."""

    type: Literal["SentinelRecorded"] = "SentinelRecorded"
    condition: str
    run: str
    department: str
    task_id: str
    episode_id: str
    passed: bool
    condition_passed: tuple[bool, ...]


class BlockLooked(Frozen):
    """An experiment used a held-out block (note 104 §4, B119.6); past the look limit only
    with a person's approval."""

    type: Literal["BlockLooked"] = "BlockLooked"
    draw: str
    block: int = Field(ge=0)
    run: str
    approved: bool = False


# --- The layer comparison (design note 105), in an experiment run --------------------------


class JourneyStarted(Frozen):
    """Design note 127 §5: a journey begins, before any of its steps; they carry its id."""

    type: Literal["JourneyStarted"] = "JourneyStarted"
    journey: str
    template: str
    steps: tuple[Document, ...]  # each step's company, task and agent, in order
    seed: int
    # Design note 150 §9: the case's title, copied from the workspace's process; omitted when
    # unset.
    title: str | None = Field(default=None, exclude_if=_unset)


class JourneyCompleted(Frozen):
    """Design note 127 §5: the steps' episodes, outcomes and handover notes, in order, and
    the journey's outcome (a pass when every step passed)."""

    type: Literal["JourneyCompleted"] = "JourneyCompleted"
    journey: str
    episodes: tuple[str, ...]
    outcomes: tuple[str, ...]
    notes: tuple[str, ...] = ()
    outcome: Literal["pass", "fail", "tamper", "ungradable"]
    seconds: float | None = None
    cost_usd: float | None = None


class ComparisonRegistered(Frozen):
    """Everything a claim depends on, before any episode (B105.2)."""

    type: Literal["ComparisonRegistered"] = "ComparisonRegistered"
    experiment: str
    seed: int
    registration: Document
    digest: str


class CandidateFrozen(Frozen):
    """A layer's frozen candidate from the baseline, or none, with what optimising spent."""

    type: Literal["CandidateFrozen"] = "CandidateFrozen"
    layer: LabLayer
    candidate: LabConfig | None
    spend: SpendTotal
    round: str | None = None
    note: str = ""


class ComparisonLayerStarted(Frozen):
    """Design note 145 (step 0): a layer's optimiser starts on the frozen baseline: the agent
    it learns for, the agent's department, and the lab runner that writes the change (none:
    the profile's own learner route). Recorded before the layer's first learner call; the
    layer's `CandidateFrozen` ends it. The floor reads it as the agent being studied."""

    type: Literal["ComparisonLayerStarted"] = "ComparisonLayerStarted"
    layer: LabLayer
    agent: str
    department: str
    lab_runner: str | None = Field(default=None, exclude_if=_unset)


class ComparisonBlockStarted(Frozen):
    """Design note 145 (step 0): a held-out block starts: its number in the recorded order,
    how many blocks the cap allows, the tasks it holds and the layers whose candidates play
    it. Recorded before the block's first episode; its `ComparisonBlockPlayed` ends it. The
    floor reads it as those candidates on trial ("block 3 of 20")."""

    type: Literal["ComparisonBlockStarted"] = "ComparisonBlockStarted"
    block: int = Field(ge=0)
    blocks: int = Field(ge=1)
    tasks: int = Field(ge=0)
    layers: tuple[LabLayer, ...]


class ComparisonBlockPlayed(Frozen):
    type: Literal["ComparisonBlockPlayed"] = "ComparisonBlockPlayed"
    block: int = Field(ge=0)
    pairs: tuple[ComparisonPair, ...]
    spend: SpendTotal


class ComparisonArmStopped(Frozen):
    type: Literal["ComparisonArmStopped"] = "ComparisonArmStopped"
    layer: LabLayer
    block: int = Field(ge=0)
    decision: ArmDecision
    tasks: int = Field(ge=0)
    wins: int = Field(ge=0)
    losses: int = Field(ge=0)
    p_better: float
    futility: float | None = None


class ComparisonClaimed(Frozen):
    type: Literal["ComparisonClaimed"] = "ComparisonClaimed"
    claims: tuple[ComparisonClaim, ...]


class HandOverRecorded(Frozen):
    """What the run hands the next run of its experiment (note 105 §7)."""

    type: Literal["HandOverRecorded"] = "HandOverRecorded"
    handover: Document


# --- The configuration frontier (design note 123), in an experiment run --------------------


class ConfigurationFrontierRegistered(Frozen):
    """The run's registration, before any episode (B123.4): the spec's digest, the profile,
    the rule, the token cap and per agent its arms, held-out tasks and start configuration."""

    type: Literal["ConfigurationFrontierRegistered"] = "ConfigurationFrontierRegistered"
    experiment: str
    seed: int
    spec: str
    profile: str
    dev: bool = False
    statistics: CfStatistics
    budget_tokens: int = Field(ge=1)
    reserve_share: float = Field(ge=0, lt=1)
    agents: tuple[RegisteredAgent, ...] = Field(min_length=1)
    # Design note 122 §2: the customer simulators and the draw's digest; omitted without a
    # pool, so a registration without one keeps its form.
    customers: Customers = Field(default_factory=Customers, exclude_if=lambda v: not v.pooled)
    draw: str | None = Field(default=None, exclude_if=lambda v: v is None)


class ArmTuned(Frozen):
    """An arm's tuning, frozen (B123.6): its tuned configuration, or none when no round found
    anything better (the tuned arm is then the plain one); the episodes and tokens it spent."""

    type: Literal["ArmTuned"] = "ArmTuned"
    agent: str
    arm: int = Field(ge=0)
    tuned: LabConfig | None
    note: str = ""
    episodes: int = Field(ge=0)
    tokens: int = Field(ge=0)


class ConfigurationBlockPlayed(Frozen):
    """One block of an agent's held-out tasks: every running configuration's play of each."""

    type: Literal["ConfigurationBlockPlayed"] = "ConfigurationBlockPlayed"
    agent: str
    block: int = Field(ge=1)
    plays: tuple[CfPlay, ...]


class ConfigurationStopped(Frozen):
    """A configuration off the agent's frontier after a block (B123.7): its frontier
    probability fell below the futility threshold."""

    type: Literal["ConfigurationStopped"] = "ConfigurationStopped"
    agent: str
    config: str
    block: int = Field(ge=1)
    probability: float = Field(ge=0, le=1)


class EvaluationEnded(Frozen):
    """An agent's evaluation ended before its cap: its budget cannot hold the next block."""

    type: Literal["EvaluationEnded"] = "EvaluationEnded"
    agent: str
    why: Literal["budget"]


class ConfigurationFrontierClaimed(Frozen):
    type: Literal["ConfigurationFrontierClaimed"] = "ConfigurationFrontierClaimed"
    agents: tuple[str, ...]


# --- The model frontier (design note 106), in an experiment run ----------------------------


class FrontierBatchPlayed(Frozen):
    type: Literal["FrontierBatchPlayed"] = "FrontierBatchPlayed"
    role: str
    batch: int = Field(ge=0)
    outcomes: tuple[FrontierOutcome, ...]
    spend: SpendTotal


class FrontierArmDropped(Frozen):
    type: Literal["FrontierArmDropped"] = "FrontierArmDropped"
    role: str
    batch: int = Field(ge=0)
    arm: str
    reason: DropReason
    by: str | None = None
    probability: float | None = None
    e_success: float | None = None
    e_cost: float | None = None


class FrontierChosen(Frozen):
    type: Literal["FrontierChosen"] = "FrontierChosen"
    role: str
    pick: str
    utility: dict[str, float]
    h_ranges: dict[str, HRange]
    probabilities: dict[str, float]
    lock: str
    draw: str
    # Why the role's search stopped, so a report from the log can say it.
    stopped: FrontierStop | None = Field(default=None, exclude_if=_unset)


class ConstitutionChanged(Frozen):
    type: Literal["ConstitutionChanged"] = "ConstitutionChanged"
    path: str
    digest_before: str
    digest_after: str
    reason: str


Payload = Annotated[
    RunStarted
    | ClockAdvanced
    | TaskQueued
    | AgentPlaced
    | AgentMoved
    | EpisodeStarted
    | EpisodeCompleted
    | EpisodeGraded
    | CustomerSurveyed
    | EpisodeRecounted
    | ArtefactRegistered
    | ConstitutionChanged
    | CandidateProposed
    | CandidateEvaluated
    | GateDecided
    | ArtefactPromoted
    | PromotionDeclined
    | RolledBack
    | ExperimentStarted
    | SealedMeasured
    | EnvironmentProposed
    | EnvironmentScored
    | EnvironmentSearched
    | EnvironmentAdopted
    | VerifierTouchAttempted
    | DayStarted
    | DayEnded
    | TaskWithdrawn
    | CaseHandedOff
    | PlanMade
    | MemoryRecorded
    | InputRecorded
    | TriageDecided
    | AdapterTrained
    | PluginProposed
    | PluginTested
    | PluginRungs
    | PluginApproved
    | AdapterProposed
    | AdapterApproved
    | AdapterRefused
    | AdapterRetired
    | MetaEvaluated
    | PersonRequested
    | EpisodeReviewed
    | PanelAnswered
    | PanelSplit
    | RequestAcknowledged
    | RequestWithdrawn
    | EvaluationScored
    | LabPlanned
    | LabStepped
    | LabStopped
    | LabMeasured
    | LabInterrupted
    | LabStepStarted
    | PhaseDiagnosed
    | LoopPlanned
    | AttemptProposed
    | ScreenRan
    | PhaseFinished
    | ScenariosRan
    | AgentsRanked
    | AgentLoopFinished
    | ModelsShortlisted
    | ChainStopped
    | ChainResumed
    | LoopContinued
    | MemoryUpdated
    | BaselineKept
    | PlaysRecorded
    | VisitsReplayed
    | SurveyRecorded
    | ObservationRecorded
    | ConfirmationRegistered
    | ConfirmationRead
    | MechanismRegistered
    | MechanismPlayed
    | MechanismPriced
    | MechanismRead
    | CandidatesRanked
    | PinnedSetRecorded
    | PartitionsAssigned
    | DiagnosisRecorded
    | MoveMade
    | ExperimentRunStarted
    | ExperimentRunEnded
    | CheckStarted
    | CheckPlayed
    | ReviewRecorded
    | StrategyRevised
    | PlanRecorded
    | ChangeSetRecorded
    | ResultRecorded
    | MemoryWritten
    | ClassNamed
    | ReferenceRecorded
    | LoopChecked
    | ModelTried
    | EpisodeAborted
    | BaselineVersionAdopted
    | ConditionItemRecorded
    | ConditionFingerprinted
    | ConditionDerived
    | ConditionFlagged
    | ConditionWaived
    | SentinelRecorded
    | BlockLooked
    | JourneyStarted
    | JourneyCompleted
    | ComparisonRegistered
    | CandidateFrozen
    | ComparisonLayerStarted
    | ComparisonBlockStarted
    | ComparisonBlockPlayed
    | ComparisonArmStopped
    | ComparisonClaimed
    | HandOverRecorded
    | FrontierBatchPlayed
    | FrontierArmDropped
    | FrontierChosen
    | ConfigurationFrontierRegistered
    | ArmTuned
    | ConfigurationBlockPlayed
    | ConfigurationStopped
    | EvaluationEnded
    | ConfigurationFrontierClaimed
    | SealedMeasurementStarted
    | SealedMeasurementEnded
    | ProcessChanged,
    Field(discriminator="type"),
]

# Design note 060: a real person only, or a real or a simulated one.
# Design note 119: only a real person adopts a baseline version or waives a condition's flag;
# note 134: the system records a generated version (`_sourced`).
# Design note 163 §8: only a person approves, refuses or retires an adapter version.
HUMAN_ONLY = frozenset(
    {
        "ConstitutionChanged", "PluginApproved", "BaselineVersionAdopted", "ConditionWaived",
        "AdapterApproved", "AdapterRefused", "AdapterRetired",
    }
)  # fmt: skip
PERSON_ONLY = frozenset(
    {"PromotionDeclined", "EpisodeReviewed", "RequestAcknowledged", "PanelAnswered"}
)


def _sourced(envelope: "Envelope") -> bool:
    """Design note 134: the system records a generated or extracted version (B134.1)."""
    payload = envelope.payload
    return (
        isinstance(payload, BaselineVersionAdopted)
        and payload.source is not None
        and envelope.actor.kind == "system"
    )


class Envelope(Frozen):
    seq: int = Field(ge=0)
    run: str
    at: AwareDatetime
    actor: Actor
    payload: Payload
    prev: str
    hash: str

    @field_validator("at")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _human_only(self) -> Self:
        if self.payload.type in HUMAN_ONLY and self.actor.kind != "human" and not _sourced(self):
            raise ValueError(f"{self.payload.type} may only be recorded by a human")
        if self.payload.type in PERSON_ONLY and self.actor.kind not in PERSONS:
            raise ValueError(f"{self.payload.type} may only be recorded by a person")
        return self


Log = tuple[Envelope, ...]


def envelope_hash(
    seq: int, run: str, at: datetime, actor: Actor, payload: Payload, prev: str
) -> str:
    body = {
        "seq": seq,
        "run": run,
        "at": _iso(at),
        "actor": actor.model_dump(mode="json"),
        "payload": payload.model_dump(mode="json"),
        "prev": prev,
    }
    return sha256_hex(canonical_json(body))


def computed_hash(envelope: Envelope) -> str:
    return envelope_hash(
        envelope.seq, envelope.run, envelope.at, envelope.actor, envelope.payload, envelope.prev
    )


def append(log: Log, *, run: str, at: datetime, actor: Actor, payload: Payload) -> Log:
    """A new log with one more envelope, chained to the last."""
    seq = len(log)
    prev = log[-1].hash if log else GENESIS
    at_utc = at.astimezone(UTC)
    envelope = Envelope(
        seq=seq,
        run=run,
        at=at_utc,
        actor=actor,
        payload=payload,
        prev=prev,
        hash=envelope_hash(seq, run, at_utc, actor, payload, prev),
    )
    return (*log, envelope)


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat().replace("+00:00", "Z")


def envelope_json(envelope: Envelope) -> str:
    data = envelope.model_dump(mode="json")
    data["at"] = _iso(envelope.at)
    return canonical_json(data)
