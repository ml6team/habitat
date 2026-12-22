"""The contract between control and the learners (design notes 023 and 027). Pure values.

Learners submit episodes to control's job API and receive archives of train and
validation episodes with their training reward; control starts a learner with a request
and reads back what it proposes. Neither side imports the other: both import these.

Since design note 100 every learner's result carries what its own models used, per role:
the learner counts each call's usage report, and control prices it.
"""

import re
from collections.abc import Iterable, Mapping
from typing import Literal, Self, cast

from pydantic import Field, JsonValue, model_validator

from .context import MODULES, AgentContext, Exemplar, PlaybookItem
from .digest import PolicyDigest
from .domain import ModelEndpoint, ToolSpec, Value
from .envelope import HarnessEnvelope, ImproversEnvelope, SessionOffers
from .environment import BAND, EnvVariant
from .episodes import EpisodeArchive, Outcome, Usage
from .events import JudgeHost
from .harness import HarnessProfile, HarnessSettings
from .improver_kinds import ImproverKind
from .improvers import ImproverConfig, MetaConfig
from .judging import JudgeScore, ReviewNote
from .lab_types import Analysis, ChangeSurface, LabLayer, LocatedTurn, RoundStop
from .ladder import RungResult
from .playbook import ItemCount
from .plugins import Plugin, TestOutcome
from .reward import Reward
from .weakness import Cluster, Surface
from .workshop import BundlePlugin

LearnSplit = Literal["train", "validation"]


def _empty(value: object) -> bool:
    """Fields added later are omitted when empty, so a result reads as it did (note 100)."""
    return value == ()


def _none(value: object) -> bool:
    return value is None


def _zero(value: object) -> bool:
    return value == 0


def _false(value: object) -> bool:
    return value is False


# The causes control's job API names when it refuses an episode with 409 (note 102).
RefusalCause = Literal["allowance_spent", "meter", "gateway_budget"]
STOPS: dict[str, RoundStop] = {
    "allowance_spent": "allowance",
    "meter": "meter",
    "gateway_budget": "gateway_budget",
}


class AdmitRequest(Value):
    """`POST /jobs/admit` (design note 103): a learner or the environment designer asks before
    each model call. The call's size is the prompt's estimated input tokens (characters over
    4) and its maximum output (the endpoint's `max_tokens`, else 8,192); `used_*` is what the
    caller counted its own calls using so far this round, which covers the usage stream's
    lag. Control prices it and answers 200 or 409 with the cause `meter`."""

    role: str
    input_tokens: int = Field(ge=0)
    max_output_tokens: int = Field(ge=0)
    used_input_tokens: int = Field(default=0, ge=0)
    used_cached_input_tokens: int = Field(default=0, ge=0)
    used_output_tokens: int = Field(default=0, ge=0)


class Admitted(Value):
    admitted: Literal[True] = True


# Design note 103: a call's maximum output when its endpoint sets none.
DEFAULT_MAX_OUTPUT = 8192
CHARS_PER_TOKEN = 4


def estimated_tokens(text: str) -> int:
    """A prompt's input tokens, estimated from its characters (note 088's default)."""
    return max(1, len(text) // CHARS_PER_TOKEN)


class JobRefused(Value):
    """The body of the job API's 409: why a round's episode was refused (note 102)."""

    cause: RefusalCause
    text: str


class LearnTask(Value):
    """A task a learner may see: never a sealed one."""

    department: str
    task_id: str
    split: LearnSplit
    # Design note 027: a train task on an adopted variant; none means the base environment.
    variant: EnvVariant | None = None
    # Design note 137 (B137.12): how much the task's outcome varies in the run, for the
    # round's minibatch draws; omitted when unset, so a request without it keeps its form.
    weight: float | None = Field(default=None, gt=0, le=1, exclude_if=lambda v: v is None)


class TaskList(Value):
    train: tuple[LearnTask, ...]
    validation: tuple[LearnTask, ...]


class JobRequest(Value):
    department: str
    task_id: str
    seed: int = 0
    # Design note 040: none runs the agent's active context, so a harness round holds it fixed.
    context: AgentContext | None = None
    variant: EnvVariant | None = None
    # Which part of a round asked: an arm's name, or "baseline". Control counts by it.
    tag: str = ""
    # Design note 040 (D5): a harness candidate; none runs the agent's active profile.
    profile: HarnessProfile | None = None


class EpisodeMeasures(Value):
    """What an episode cost and how it ended, as the scorecard counts it (design note 082)."""

    input_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    # Wall-clock seconds of the episode; none when the runner did not time it.
    seconds: float | None = Field(default=None, ge=0)
    termination: str
    # Closed by the customer or the agent, not cut off by the harness (note 059).
    closed: bool
    handed_off: bool
    # Whether gold calls for a handoff, from the grader; none until it reports it.
    handoff_warranted: bool | None = None
    interventions: dict[str, int] = Field(default_factory=dict[str, int])


class SelectionLimits(Value):
    """The gate's limits a round's validation is held to before a candidate is put forward
    (design note 082): cost per episode (gate.yaml version 0) or per resolved task, and the
    handoff guard on all handoffs or on unwarranted ones. None skips that check (tokens: a
    version 1 file without a token limit, note 082 amended 10 Oct 2026)."""

    basis: Literal["per_episode", "per_resolved_task"]
    tokens: float | None = Field(ge=0)
    seconds: float | None = Field(default=None, ge=0)
    handoffs: float | None = Field(default=None, ge=0, le=1)
    unwarranted_handoffs: float | None = Field(default=None, ge=0, le=1)


class JobResult(Value):
    episode_id: str
    context: str
    split: LearnSplit
    outcome: Outcome
    reward: Reward
    handed_off: bool
    tokens: int = Field(ge=0)
    archive: EpisodeArchive
    environment: str | None = None
    # Whether the runtime's reported final state matches gold: the verdict an environment
    # that graded itself would give (note 028). Never used to score a learner.
    wrapped_pass: bool = False
    # Design note 040: the harness profile the episode ran with.
    profile: str | None = None
    # Design note 082: the judges' verdicts (none when `judge_host` is none: judges off), the
    # episode's measures, and people's reviews of earlier train episodes on the same task.
    judges: tuple[JudgeScore, ...] = ()
    judge_host: JudgeHost | None = None
    measures: EpisodeMeasures | None = None
    reviews: tuple[ReviewNote, ...] = ()


class VariantCheck(Value):
    """Is this variant solvable? Asked of the grader through control (note 027)."""

    variant: EnvVariant
    tag: str = ""


class VariantVerdict(Value):
    """The grader's answer: a verdict and reasons, never a gold call, argument or state."""

    solvable: bool
    outcome: Outcome
    reasons: tuple[str, ...] = ()


SearchPolicy = Literal["designer", "abmcts", "bandit"]


class SearchBudget(Value):
    """Per target task: rollouts and designer calls; `k` rollouts per evaluation."""

    rollouts: int = Field(ge=1)
    designs: int = Field(ge=0)
    k: int = Field(default=4, ge=1)


class SearchRequest(Value):
    """What control asks of an environment round (`python -m habitat_envsearch search`).
    Arms run in order on the same seed and share the baseline; the bandit draws from the
    variants the arms before it produced, and from `pool`."""

    department: str
    round: str
    arms: tuple[SearchPolicy, ...] = Field(min_length=1)
    seed: int = 0
    agent: str
    context: AgentContext
    tasks: tuple[str, ...] = Field(min_length=1)
    budget: SearchBudget
    band: tuple[float, float] = BAND
    keep: int = Field(default=1, ge=1)
    verdict: Literal["replay", "wrapped"] = "replay"
    policy: str
    tools: tuple[ToolSpec, ...]
    state_schema: str = ""
    designer: ModelEndpoint | None = None
    # Variants the arm starts from: the other arms' for the bandit, the planted component.
    pool: tuple[EnvVariant, ...] = ()
    jobs_url: str
    # Design note 144 §9 (B144.32): with no variant in the band, the curriculum is the usable
    # variant nearest it (`nearest_to_band`); off by default, and omitted when off.
    nearest_outside_band: bool = Field(default=False, exclude_if=_false)


class Proposal(Value):
    variant: EnvVariant
    parent: str | None
    operator: Literal["write", "revise", "planted"]


class ArmResult(Value):
    """One arm's proposals in order and its curriculum. Control counts rollouts and checks
    from its own ledger; designer calls are the search's own count."""

    arm: SearchPolicy
    proposals: tuple[Proposal, ...]
    curriculum: tuple[str, ...]
    designs: int = Field(ge=0)
    # Design note 144 §9 (B144.32): the curriculum is the usable variants nearest the band,
    # none lying in it; omitted when not.
    outside_band: bool = Field(default=False, exclude_if=_false)


class SearchResult(Value):
    arms: tuple[ArmResult, ...]
    # Design note 100: the designer's calls under its role (`design.envsearch`); omitted
    # when none.
    usage: tuple[Usage, ...] = Field(default=(), exclude_if=_empty)
    # Design note 103: why the search stopped before its budget's end (the meter refused a
    # designer call, or the designer's key is past its gateway budget); omitted when none.
    stopped: RoundStop | None = Field(default=None, exclude_if=_none)


class ContextRequest(Value):
    """What control asks of a context round (`python -m habitat_learn context`)."""

    agent: str
    round: str
    active: AgentContext
    modules: tuple[str, ...] = Field(min_length=1)
    train: tuple[LearnTask, ...]
    validation: tuple[LearnTask, ...]
    budget: int = Field(ge=1)
    minibatch: int = Field(default=3, ge=1)
    seed: int = 0
    selection: Literal["pareto", "current_best"] = "pareto"
    reflection: ModelEndpoint
    jobs_url: str
    run_dir: str | None = None
    # Design note 048: the `gepa` config's text before GEPA's reflection template; none
    # leaves GEPA's default template exactly as it was.
    reflection_preamble: str | None = None
    # Design note 082: the gate's limits, for the learner's own account of what it must keep.
    limits: SelectionLimits | None = None
    # Design note 102: between equal minibatch scores, a child must cost this share less to be
    # accepted; none keeps strict improvement, as every recorded round ran.
    tie_saving: float | None = Field(default=None, ge=0, lt=1, exclude_if=_none)
    # Design note 107 §7: the round's components in GEPA's order, module names and the
    # sections a learner writes (none: `modules`, as before); the tools the agent's departments
    # offer (for guides); its departments (for scopes); the harness's default instructions for
    # the optional modules a parent may lack.
    components: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    tools: tuple[ToolSpec, ...] = Field(default=(), exclude_if=_empty)
    departments: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    defaults: dict[str, str] = Field(default_factory=dict[str, str], exclude_if=_empty)
    # Design note 130 §9: how many of a batch's episodes may play at once (control sets it
    # from the agent's backends' pacing); one, as before, is omitted.
    parallel: int = Field(default=1, ge=1, exclude_if=lambda value: value == 1)

    @model_validator(mode="after")
    def _known_components(self) -> Self:
        unknown = [c for c in self.components if c not in (*MODULES, *LEARNER_SECTIONS)]
        if unknown or len(set(self.components)) != len(self.components):
            raise ValueError(f"components must be distinct modules or sections: {unknown}")
        return self

    def searched(self) -> tuple[str, ...]:
        """The components GEPA walks, in order."""
        return self.components or self.modules


class ProposedContext(Value):
    """One candidate of the round: its instructions for the optimised modules, its parents, and
    the sections it searched (design note 107; none: the round did not search that section)."""

    instructions: dict[str, str]
    parents: tuple[int, ...]
    validation: float | None = None
    tool_guides: dict[str, str] | None = Field(default=None, exclude_if=_none)
    playbook: tuple[PlaybookItem, ...] | None = Field(default=None, exclude_if=_none)
    exemplars: tuple[Exemplar, ...] | None = Field(default=None, exclude_if=_none)


class ContextResult(Value):
    """GEPA's candidates in order (index 0 is the active context) and the best by validation."""

    candidates: tuple[ProposedContext, ...] = Field(min_length=1)
    best: int = Field(ge=0)
    episodes: int = Field(ge=0)
    # Design note 100: what the learner's own models used, per role; omitted when none.
    usage: tuple[Usage, ...] = Field(default=(), exclude_if=_empty)
    # Design note 102: the iterations the round finished, and why it stopped before its
    # budget's end, if it did; both omitted when unset.
    iterations: int = Field(default=0, ge=0, exclude_if=_zero)
    stopped: RoundStop | None = Field(default=None, exclude_if=_none)
    # Design note 107 §4: the playbook's counts from the round's paired train replays.
    counts: tuple[ItemCount, ...] = Field(default=(), exclude_if=_empty)


class DigestRequest(Value):
    """What control asks of a digest draft (`python -m habitat_learn digest`, design note 107
    §6): one department's policy text and the reflection model that drafts it."""

    department: str
    policy: str
    reflection: ModelEndpoint


class DigestDraft(Value):
    """A model's first draft of a digest, for a person to edit and check; never registered.
    `digest` is none when the answer could not be read as one; `problems` holds why, and the
    coverage check's report when it could."""

    department: str
    digest: PolicyDigest | None = None
    text: str
    problems: tuple[str, ...] = ()
    usage: tuple[Usage, ...] = Field(default=(), exclude_if=_empty)


# Design note 107 §7: the sections a context learner writes, and the order GEPA walks them.
LEARNER_SECTIONS: tuple[str, ...] = ("playbook", "exemplars", "tool_guides")


def context_components(
    modules: Iterable[str], has_processes: bool, sub_agents: Iterable[str]
) -> tuple[str, ...]:
    """A context round's components: the playbook, the exemplars, resolve, the guides, then
    triage where a department has processes and the sub-agents the profile turns on. A module
    that never runs is never searched (review A9)."""
    own, helpers = set(modules), set(sub_agents)
    return (
        "playbook",
        "exemplars",
        *(("resolve",) if "resolve" in own else ()),
        "tool_guides",
        *(("triage",) if "triage" in own and has_processes else ()),
        *(m for m in ("planner", "verifier") if m in helpers),
    )


class HarnessRequest(Value):
    """What control asks of a harness round (`python -m habitat_learn harness`, note 042).
    The context stays the agent's active one; the envelope's harness section is what the
    learner must keep its candidates within."""

    agent: str
    round: str
    active: HarnessProfile
    envelope: HarnessEnvelope
    train: tuple[LearnTask, ...]
    validation: tuple[LearnTask, ...]
    budget: int = Field(ge=1)
    minibatch: int = Field(default=3, ge=1)
    seed: int = 0
    selection: Literal["pareto", "current_best"] = "pareto"
    reflection: ModelEndpoint
    jobs_url: str
    run_dir: str | None = None
    # Design note 048: the `optimize_anything` config's additions to objective and background.
    objective_addition: str | None = None
    background_addition: str | None = None
    # Design note 065: what the agent's sessions offer and its context window, so a candidate
    # that names a tool no session has, or a retrieval the window cannot hold, runs no job.
    sessions: SessionOffers | None = None
    # Design note 082: the gate's limits, which the objective states.
    limits: SelectionLimits | None = None
    # Design note 102: as `ContextRequest.tie_saving`.
    tie_saving: float | None = Field(default=None, ge=0, lt=1, exclude_if=_none)
    # Design note 109: the workshop. The parent's version 2 plugins (the `bundle` component),
    # the coding agent's endpoint (`reflect.code`; none: the round searches settings only),
    # the tools the agent's departments offer, the people's suites by plugin name (public),
    # and the plugins a person approved, which proposals may not change.
    bundle: dict[str, BundlePlugin] = Field(
        default_factory=dict[str, BundlePlugin], exclude_if=_empty
    )
    coding: ModelEndpoint | None = Field(default=None, exclude_if=_none)
    tools: tuple[ToolSpec, ...] = Field(default=(), exclude_if=_empty)
    suites: dict[str, str] = Field(default_factory=dict[str, str], exclude_if=_empty)
    approved: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    # Design note 131: the order a round that searches code walks its two components,
    # `settings` and `bundle`; omitted when empty (bundle first, as note 109 has it).
    components: tuple[Literal["settings", "bundle"], ...] = Field(default=(), exclude_if=_empty)
    # Design note 130 §9: as `ContextRequest.parallel`.
    parallel: int = Field(default=1, ge=1, exclude_if=lambda value: value == 1)


class ProposedHarness(Value):
    """One candidate of a harness round: its settings, its parents' indices, and the bundle of
    version 2 plugins it names when the round searched code (design note 109)."""

    settings: HarnessSettings
    parents: tuple[int, ...]
    validation: float | None = None
    bundle: dict[str, BundlePlugin] | None = Field(default=None, exclude_if=_none)


class RoutedCluster(Value):
    """A cluster as the round reports it: the cluster and the surface it was routed to."""

    cluster: Cluster
    surface: Surface


class HarnessResult(Value):
    """The round's valid candidates in order (index 0 is the active profile) and the best."""

    candidates: tuple[ProposedHarness, ...] = Field(min_length=1)
    best: int = Field(ge=0)
    episodes: int = Field(ge=0)
    # Design note 100: what the learner's own models used, per role; omitted when none.
    usage: tuple[Usage, ...] = Field(default=(), exclude_if=_empty)
    # Design note 102: the iterations the round finished, and why it stopped before its
    # budget's end, if it did; both omitted when unset.
    iterations: int = Field(default=0, ge=0, exclude_if=_zero)
    stopped: RoundStop | None = Field(default=None, exclude_if=_none)
    # Design note 109: every cluster the round mined with its surface, and the plugins retired
    # from the best because they never fired in its selection episodes.
    clusters: tuple[RoutedCluster, ...] = Field(default=(), exclude_if=_empty)
    retired: tuple[str, ...] = Field(default=(), exclude_if=_empty)


# --- The testing ladder through the job API (design note 109 §6) -------------------------------


class LadderRequest(Value):
    """A learner asks control to climb a bundle proposal up the ladder's offline rungs: the
    child bundle and its parent. Control computes the round's clusters itself."""

    bundle: dict[str, BundlePlugin]
    parent: dict[str, BundlePlugin] = Field(default_factory=dict[str, BundlePlugin])


class LadderResult(Value):
    """The climb: passed or not, the reasons a person and the coding agent read, every rung's
    result, and the plugin artefact ids the bundle's plugins were registered under."""

    passed: bool
    reasons: tuple[str, ...] = ()
    rungs: tuple[RungResult, ...] = ()
    plugins: dict[str, str] = Field(default_factory=dict[str, str])


# --- Plugin tests (design note 052) ---------------------------------------------------------


class PluginTestRequest(Value):
    """A learner asks control to test a plugin candidate against its constitution suite."""

    plugin: Plugin
    tag: str = ""


class PluginTestResult(Value):
    """Control's answer from the sandbox's report, as it recorded it in `PluginTested`."""

    candidate: str
    passed: bool
    outcome: TestOutcome
    suite: str
    cases: int = Field(ge=0)
    failed: int = Field(ge=0)
    failures: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    seconds: float = Field(default=0.0, ge=0)


# --- The meta level (design note 049) --------------------------------------------------------


class MetaRequest(Value):
    """What control asks of a meta round (`python -m habitat_learn meta`): search configs of
    `kind`, starting from the active one, scored by probe rounds through the job API."""

    round: str
    kind: ImproverKind
    target: ImproverConfig
    meta: MetaConfig
    probe_agent: str
    probe_kind: ImproverKind | None = None
    seeds: tuple[int, ...] = Field(min_length=2)
    budget: int = Field(ge=1)
    envelope: ImproversEnvelope
    caps: dict[ImproverKind, int] = Field(default_factory=dict[ImproverKind, int])
    reflection: ModelEndpoint
    jobs_url: str
    run_dir: str | None = None


class ProposedConfig(Value):
    config: ImproverConfig
    parents: tuple[int, ...]
    validation: float | None = None


class MetaResult(Value):
    """The round's valid configs in order (index 0 is the active one) and the best."""

    candidates: tuple[ProposedConfig, ...] = Field(min_length=1)
    best: int = Field(ge=0)
    evaluations: int = Field(ge=0)
    # Design note 100: what the learner's own models used, per role; omitted when none.
    usage: tuple[Usage, ...] = Field(default=(), exclude_if=_empty)


class MetaEvaluationRequest(Value):
    """`POST /jobs/meta-evaluations`: one probe round under `config` on `seed`."""

    config: ImproverConfig
    seed: int = Field(ge=0)
    tag: str = ""


class MetaEvaluationResult(Value):
    """A probe round's facts: its gain and rollouts from control's ledger, and what the
    meta-improver's reflection model reads about it."""

    config: str
    kind: ImproverKind
    seed: int
    probe_run: str
    probe_round: str
    start: str
    best: str | None
    gain: float
    rollouts: int = Field(ge=0)
    score: float
    alarms: int = Field(default=0, ge=0)
    proposed: int = Field(default=0, ge=0)
    # Level 1: validation pass rates of the start and the best; level 2: direct scores.
    start_score: float | None = None
    best_score: float | None = None
    # The share of the round's train episodes that passed (level 1 only).
    train_rate: float | None = None


# --- What a learner's models used (design note 100) -----------------------------------------


def _field(report: object, name: str) -> object:
    """A field of a usage report: a key of DSPy's history entry, or an attribute of LiteLLM's
    answer."""
    if isinstance(report, Mapping):
        return cast(Mapping[str, object], report).get(name)
    return getattr(report, name, None)


def _tokens(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def reported_usage(role: str, reports: Iterable[object]) -> Usage | None:
    """One role's calls from the usage each call reported, in the shape LiteLLM answers and
    DSPy keeps in a model's history: `prompt_tokens` (cached included),
    `prompt_tokens_details.cached_tokens` and `completion_tokens`. Every report is one call; a
    report without counts (none, or a cache hit's empty one) adds a call and no tokens. None
    when there was no call."""
    calls = input_tokens = cached = output = 0
    for report in reports:
        calls += 1
        input_tokens += _tokens(_field(report, "prompt_tokens"))
        cached += _tokens(_field(_field(report, "prompt_tokens_details"), "cached_tokens"))
        output += _tokens(_field(report, "completion_tokens"))
    if not calls:
        return None
    return Usage(
        role=role,
        calls=calls,
        input_tokens=input_tokens,
        cached_input_tokens=cached,
        output_tokens=output,
    )


def _plus[N: (int, float)](a: N | None, b: N | None) -> N | None:
    return None if a is None and b is None else (a or 0) + (b or 0)


def summed_usage(usages: Iterable[Usage]) -> tuple[Usage, ...]:
    """Usage per role, summed, in the order the roles first appear."""
    found: dict[str, Usage] = {}
    for usage in usages:
        seen = found.get(usage.role)
        found[usage.role] = (
            usage
            if seen is None
            else Usage(
                role=usage.role,
                calls=seen.calls + usage.calls,
                input_tokens=seen.input_tokens + usage.input_tokens,
                cached_input_tokens=seen.cached_input_tokens + usage.cached_input_tokens,
                output_tokens=seen.output_tokens + usage.output_tokens,
                latencies=(*seen.latencies, *usage.latencies),
                prompts=(*seen.prompts, *usage.prompts),
                throttled=_plus(seen.throttled, usage.throttled),
                waited=_plus(seen.waited, usage.waited),
            )
        )
    return tuple(found.values())


# --- Design note 138: a loop's planner and a phase's attempts ---------------------------------

# A plan's summary and an attempt's analysis are short, so a person reads them on the page.
PLAN_SUMMARY_LIMIT = 600
PLAN_LINE_LIMIT = 300


class ModelCard(Value):
    """Design note 144 §3: one model option of the catalogue as the planner reads it: its
    name, its card in words (family, size, reasoning level, thinking budget, context window,
    answer limit) and the experiment memory's screens of it for other agents, line by line."""

    option: str
    card: str
    screens: tuple[str, ...] = ()


class ModelChoice(Value):
    """Design note 144 §3: an option the planner shortlisted, with its reason in a sentence."""

    option: str
    reason: str = Field(default="", max_length=PLAN_LINE_LIMIT)


class PlanRequest(Value):
    """What control asks of a learning loop's planner (`python -m habitat_learn plan`,
    design note 138 §3): the loop, the phase the schedule chose and its attempts, and the
    dossier control built from the record alone. Design note 144 §3: in an agent's first loop
    the planner also shortlists at most `shortlist` model options from the catalogue's
    `models`, reading the agent's card; all omitted when unset."""

    round: str
    loop: int = Field(ge=1)
    phase: LabLayer | None
    attempts: int = Field(ge=0)
    dossier: tuple[str, ...]
    reflection: ModelEndpoint
    jobs_url: str
    shortlist: int = Field(default=0, ge=0, exclude_if=lambda v: not v)
    agent_card: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    models: tuple[ModelCard, ...] = Field(default=(), exclude_if=_empty)
    # Design note 156, D7: a loop over the processes names its writing steps in order (one
    # hypothesis each) instead of a phase of attempts; omitted when unset.
    steps: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    # Design note 158 (B158.16): the planner is also asked to name one failure class of at
    # least this many tasks from the survey in the dossier; omitted when unset.
    classes: int = Field(default=0, ge=0, exclude_if=lambda v: not v)


class ClassChoice(Value):
    """Design note 158 (B158.14): the failure class a planner names: its statement in the
    department's terms, its tasks (failed survey tasks), the layer of its one step and why."""

    statement: str = Field(max_length=PLAN_LINE_LIMIT)
    tasks: tuple[str, ...] = ()
    layer: str = ""
    reason: str = Field(default="", max_length=PLAN_LINE_LIMIT)


class PlanResult(Value):
    """The planner's answer, or why it was discarded (B138.2): a discarded answer leaves the
    plan's fields empty and control runs the fixed plan. Design note 144 §3: the options it
    shortlisted, each with its reason, or none and why; both omitted when unset."""

    summary: str = Field(default="", max_length=PLAN_SUMMARY_LIMIT)
    focus: str = Field(default="", max_length=PLAN_LINE_LIMIT)
    hypotheses: tuple[str, ...] = ()
    avoid: tuple[str, ...] = ()
    discarded: str = ""
    truncated: int = Field(default=0, ge=0)
    usage: tuple[Usage, ...] = Field(default=(), exclude_if=_empty)
    models: tuple[ModelChoice, ...] = Field(default=(), exclude_if=_empty)
    models_reason: str = Field(default="", max_length=PLAN_LINE_LIMIT, exclude_if=lambda v: not v)
    # Design note 158 (B158.14): the failure class it named, when asked; omitted when unset.
    failure_class: ClassChoice | None = Field(default=None, exclude_if=lambda v: v is None)


class AttemptRequest(Value):
    """What control asks of one attempt (`python -m habitat_learn attempt`, design note 138
    §4): the layer and the attempt's number; the start's context and profile; the failed
    train episodes the analysis reads (the diagnosis's, or an environment search's rollouts);
    the surfaces it may change; the plan's focus, this attempt's hypothesis and what to avoid;
    earlier attempts' aims and outcomes, line by line; the reflection model and, for code,
    the coding model with note 109's workshop fields."""

    round: str
    layer: Literal["prompt", "harness", "environment"]
    attempt: int = Field(ge=1)
    agent: str
    surfaces: tuple[ChangeSurface, ...] = Field(min_length=1)
    context: AgentContext
    profile: HarnessProfile
    envelope: HarnessEnvelope | None = None
    failures: tuple[JobResult, ...]
    passes: tuple[JobResult, ...] = ()
    focus: str = ""
    hypothesis: str = ""
    avoid: tuple[str, ...] = ()
    earlier: tuple[str, ...] = ()
    reflection: ModelEndpoint
    jobs_url: str
    modules: tuple[str, ...] = ()
    defaults: dict[str, str] = Field(default_factory=dict[str, str], exclude_if=_empty)
    sessions: SessionOffers | None = None
    coding: ModelEndpoint | None = Field(default=None, exclude_if=_none)
    bundle: dict[str, BundlePlugin] = Field(
        default_factory=dict[str, BundlePlugin], exclude_if=_empty
    )
    tools: tuple[ToolSpec, ...] = Field(default=(), exclude_if=_empty)
    suites: dict[str, str] = Field(default_factory=dict[str, str], exclude_if=_empty)
    approved: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    run_dir: str | None = None
    # Design note 141 §2: how many changes a settings or playbook attempt proposes for the
    # screen to rank (one: no screen); §1 (B141.9): each failed episode's located turn, by
    # episode id, which the analysis reads. Both omitted at their defaults.
    variants: int = Field(default=1, ge=1, le=5, exclude_if=lambda v: v == 1)
    turns: dict[str, LocatedTurn] = Field(default_factory=dict[str, LocatedTurn], exclude_if=_empty)
    # Design note 144 §10 (B144.38): where the screen measures the change, in words, one line
    # per failure point and canary; omitted when none.
    screened_at: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    # Design note 156 (B156.21): the agent's own departments, which an attempt may scope a
    # change to when no failed episode names them (an agent on the efficiency route).
    departments: tuple[str, ...] = Field(default=(), exclude_if=_empty)


class AttemptVariant(Value):
    """Design note 141 §2: one more change an attempt proposes for the same aim, and its lines."""

    instructions: dict[str, str] = Field(default_factory=dict[str, str], exclude_if=_empty)
    playbook: tuple[PlaybookItem, ...] | None = Field(default=None, exclude_if=_none)
    settings: HarnessSettings | None = Field(default=None, exclude_if=_none)
    lines: tuple[str, ...] = ()


class AttemptResult(Value):
    """One attempt's analysis and change, or why it was refused before any episode (B138.3):
    a prompt attempt's new instructions per module or playbook; a harness attempt's settings,
    or its bundle of version 2 plugins with the ids the ladder registered them under; the
    change in lines; how many reflection calls hit their token limit."""

    analysis: Analysis | None = None
    surface: ChangeSurface | None = None
    instructions: dict[str, str] = Field(default_factory=dict[str, str], exclude_if=_empty)
    playbook: tuple[PlaybookItem, ...] | None = Field(default=None, exclude_if=_none)
    settings: HarnessSettings | None = Field(default=None, exclude_if=_none)
    bundle: dict[str, BundlePlugin] | None = Field(default=None, exclude_if=_none)
    plugins: dict[str, str] = Field(default_factory=dict[str, str], exclude_if=_empty)
    refused: str = ""
    lines: tuple[str, ...] = ()
    truncated: int = Field(default=0, ge=0)
    usage: tuple[Usage, ...] = Field(default=(), exclude_if=_empty)
    # Design note 141 §2: the attempt's other variants, after its first change; omitted when
    # none.
    variants: tuple[AttemptVariant, ...] = Field(default=(), exclude_if=_empty)


# --- Rounds on the learn service (design note 072) ------------------------------------------

# Note 121 removed the `lessons` and `code` commands with the lessons writer and the code
# proposer; every command left asks control's job API for episodes, with the round's token.
# Design note 138 adds a loop's planner and a phase's attempt, which ask it only to admit
# their reflection calls (and, for code, to climb the ladder).
RoundCommand = Literal["context", "harness", "meta", "plan", "attempt"]
RoundState = Literal["running", "succeeded", "failed", "interrupted"]
ROUND_COMMANDS: tuple[RoundCommand, ...] = ("context", "harness", "meta", "plan", "attempt")
ROUND_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,99}")
ROUND_REQUESTS: dict[RoundCommand, type[Value]] = {
    "context": ContextRequest,
    "harness": HarnessRequest,
    "meta": MetaRequest,
    "plan": PlanRequest,
    "attempt": AttemptRequest,
}
ROUND_RESULTS: dict[RoundCommand, type[Value]] = {
    "context": ContextResult,
    "harness": HarnessResult,
    "meta": MetaResult,
    "plan": PlanResult,
    "attempt": AttemptResult,
}


class RoundStart(Value):
    """`POST /rounds/{round}`: the learner to run, its request, and the job API's token."""

    command: str
    request: dict[str, JsonValue]
    token: str | None = None


class RoundStatus(Value):
    """What the learn service knows of a round. `attempt` names the attempt by a digest of
    its token; the token itself is never stored or answered."""

    round: str
    command: RoundCommand
    state: RoundState
    attempt: str
    result: dict[str, JsonValue] | None = None
    reason: str = ""


def round_id_problem(round_id: str) -> str | None:
    """Why a round id cannot name a round (a directory on the learn service), or None."""
    if ROUND_ID.fullmatch(round_id) is None:
        return f"the round id must match {ROUND_ID.pattern}"
    return None
