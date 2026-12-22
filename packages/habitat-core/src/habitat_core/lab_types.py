"""The layer experiment's values that its events carry (design note 098). Pure.

Kept apart from `habitat_core.lab`, which folds the events, so `habitat_core.events` can name
these types without importing the fold.
"""

from typing import Literal

from pydantic import Field, JsonValue

from .canonical import canonical_json, sha256_hex
from .domain import Value

# The four layers the experiment compares, in the order the report lists them. `prompt` is the
# context layer's instructions; `environment` is the curriculum learners train on.
LabLayer = Literal["model", "prompt", "harness", "environment"]
LAB_LAYERS: tuple[LabLayer, ...] = ("model", "prompt", "harness", "environment")
StepLayer = Literal["baseline", "model", "prompt", "harness", "environment"]
# Design note 131: `adopt` is the adoption of the probe sweep's largest frontier gain. Design
# note 138: `planned` is a step of a loop's phase under the phased schedule. Design note 139:
# `confirm` is a lone positive branch's confirmation on fresh pairs, `validate` the validation
# of two or more positive branches' combination; either decides the loop's adoption.
Phase = Literal["baseline", "probe", "thompson", "adopt", "planned", "confirm", "validate"]
# Design note 138: how a run chooses its steps: note 098's Thompson draw across layers, or one
# phase per learning loop in a fixed order of layers.
Schedule = Literal["thompson", "phases"]
# Design note 138: the order of the layers' phases (24 Oct 2026).
PHASE_ORDER: tuple[LabLayer, ...] = ("model", "prompt", "harness", "environment")
# Design note 138 §4: what an attempt's analysis may choose to change.
ChangeSurface = Literal["resolve", "triage", "playbook", "settings", "code", "curriculum"]
# Design note 102: `failed` is a step whose round or panel hit a defect; the run is then
# interrupted for a person. Note 103: `stopped` is a step the meter cut short, its spend
# recorded without a decision.
StepOutcome = Literal[
    "measured",
    "promoted",
    "promoted_efficiency",
    "no_gain",
    "regressed",
    "nothing_proposed",
    "failed",
    "stopped",
    # Design note 131: a probe the rule would promote, waiting for the sweep's ranking.
    "eligible",
    # Design note 139: a branch the step rule passes, not yet adopted (its loop's end decides),
    # and a confirmation or validation that did not hold.
    "positive",
    "not_confirmed",
    # Design note 144 §2: a later loop's models step, the agent's model settled earlier.
    "settled",
]
# Design note 102: why a round stopped before its budget's end. `allowance` is control's
# refusal of an episode past the round's allowance; note 103 adds the meter's refusal, a
# spent gateway budget and a refused reflection call.
RoundStop = Literal["allowance", "meter", "gateway_budget", "reflection"]
# Design note 102: why a run was interrupted for a person; note 103 adds the last two.
InterruptReason = Literal["defect", "gateway_budget", "meter_incomplete"]
StopReason = Literal[
    "no_learning", "patience", "max_steps", "exhausted", "unaffordable", "budget", "done"
]
# Design note 103 adds the judges' and the simulated people's calls, which count against the
# run's budget like every other model call it makes.
SpendFamily = Literal["episodes", "learners", "designer", "measurement", "judges", "people"]
SPEND_FAMILIES: tuple[SpendFamily, ...] = (
    "episodes", "learners", "designer", "measurement", "judges", "people",
)  # fmt: skip
# Design note 103: discovery (a round's episodes, reflection, the designer and the search's
# rollouts), evaluation (the baseline and the panels), measurement (the sealed measurement).
SpendPurpose = Literal["discovery", "evaluation", "measurement"]
# Design note 103: the run's meter reads the gateway's usage stream, or, without one, the
# episodes' archives and the learners' reports (partial: failed episodes and interrupted
# reflection are missing).
MeterSource = Literal["usage_stream", "archives"]
SPEND_PURPOSES: tuple[SpendPurpose, ...] = ("discovery", "evaluation", "measurement")


class AgentPieces(Value):
    """Design note 143 §3: what one agent runs with in an environment: its context, harness
    profile, model option (none: the profile's own route) and the curriculum its context was
    learned on (variant ids)."""

    context: str
    harness: str | None = None
    option: str | None = None
    curriculum: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)


class LabConfig(Value):
    """What the agent runs with: its context, harness profile and model option (none: the
    profile's own routes), and the curriculum learners train on (variant ids). Design note
    106: `options` puts each module it names on its own option, the model frontier's pick;
    omitted when empty, so recorded configurations keep their ids. Design note 143 §3:
    `agents` holds each agent's pieces in an environment of stores (the Shop's seats among
    them); a configuration that holds them leaves its own context empty, and one without them
    omits the field, so recorded configurations keep their ids."""

    context: str = ""
    harness: str | None = None
    option: str | None = None
    curriculum: tuple[str, ...] = ()
    options: dict[str, str] = Field(
        default_factory=dict[str, str], exclude_if=lambda value: not value
    )
    # Design note 132 §8: the digest of the agent's routes behind `option: None` on the run's
    # profile, so two profiles' routes are two configurations; omitted when unset, so
    # recorded configurations keep their ids.
    routes: str | None = Field(default=None, exclude_if=lambda value: value is None)
    agents: dict[str, AgentPieces] = Field(
        default_factory=dict[str, AgentPieces], exclude_if=lambda value: not value
    )

    def pieces(self, agent: str) -> AgentPieces:
        """Design note 143: one agent's pieces; a configuration without `agents` is one
        agent's own."""
        found = self.agents.get(agent)
        if found is not None:
            return found
        return AgentPieces(
            context=self.context, harness=self.harness, option=self.option,
            curriculum=self.curriculum,
        )  # fmt: skip

    def with_pieces(self, agent: str, pieces: AgentPieces) -> "LabConfig":
        """Design note 143: the configuration with one agent's pieces replaced."""
        return self.model_copy(update={"agents": {**self.agents, agent: pieces}})

    def of_agent(self, agent: str) -> "LabConfig":
        """Design note 143: one agent's pieces as a configuration of its own, the shape the
        learners, the screen and the registry read for a single agent."""
        found = self.pieces(agent)
        return LabConfig(
            context=found.context, harness=found.harness, option=found.option,
            curriculum=found.curriculum, routes=self.routes,
        )  # fmt: skip


def lab_config_id(config: LabConfig) -> str:
    return "sha256:" + sha256_hex(canonical_json(config.model_dump(mode="json")))


class PanelItem(Value):
    """One episode of the panel: a validation task at one seed."""

    department: str
    task_id: str
    seed: int = Field(ge=0)


class PanelRun(Value):
    """One panel episode's result: what pairing and the meter need, nothing more."""

    department: str
    task_id: str
    seed: int = Field(ge=0)
    passed: bool
    graded: bool = True
    spend_usd: float | None = None
    tokens: int = Field(default=0, ge=0)
    seconds: float = Field(default=0, ge=0)
    episode_id: str = ""
    # Design note 138 §8: the team's agents' tokens alone (`tokens` counts the customer
    # simulator's too, for the budget); omitted when unset, so recorded runs keep their hashes.
    team_tokens: int | None = Field(default=None, ge=0, exclude_if=lambda v: v is None)

    @property
    def item(self) -> PanelItem:
        return PanelItem(department=self.department, task_id=self.task_id, seed=self.seed)


class ArmStats(Value):
    """One configuration on the panel: success, money, tokens and time."""

    episodes: int = Field(ge=0)
    passes: int = Field(ge=0)
    rate: float = Field(ge=0, le=1)
    spend_usd: float | None
    tokens: int = Field(ge=0)
    seconds: float = Field(ge=0)
    usd_per_episode: float | None
    usd_per_resolved: float | None
    tokens_per_episode: float | None
    seconds_per_episode: float | None
    # Design note 138 §8: the team's tokens an episode, when every run recorded them; omitted
    # when unset.
    team_tokens_per_episode: float | None = Field(default=None, exclude_if=lambda v: v is None)


class Paired(Value):
    """A candidate against the incumbent on the same panel items."""

    n: int = Field(ge=0)
    candidate: ArmStats
    incumbent: ArmStats
    gain: float
    se: float = Field(ge=0)
    p_better: float = Field(ge=0, le=1)
    low: float
    high: float


class Confirmation(Value):
    """Design note 137 (B137.1, B137.6): both arms on the panel's discordant items, each at its
    seed plus the panel's repeats, so the customers are new to both; the candidate is
    confirmed only when it wins more of these pairs than it loses."""

    candidate: tuple[PanelRun, ...]
    incumbent: tuple[PanelRun, ...]
    wins: int = Field(ge=0)
    losses: int = Field(ge=0)
    held: bool


class Curtailed(Value):
    """Design note 137 (B137.7): a candidate's panel stopped once neither route could adopt
    it: the items that finished, the items on the panel, and the gain had the candidate won
    every unfinished item its incumbent failed and lost none."""

    played: int = Field(ge=0)
    of: int = Field(ge=1)
    bound: float = Field(ge=-1, le=1)


class Draw(Value):
    """Why a layer was or was not chosen: its posterior, the draw and the value per dollar."""

    layer: LabLayer
    mean: float
    sd: float
    theta: float
    cost_usd: float
    value: float
    eligible: bool


class SpendLine(Value):
    """Tokens and dollars of one role in one family."""

    family: SpendFamily
    role: str
    calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    usd: float | None = None


class SpendTotal(Value):
    """A step's or a run's spend: priced dollars, all tokens, tokens no price covered; by
    family: episodes (the agent and the customer simulator), learners (reflection), the
    environment designer, the sealed measurement, the judges and the simulated people; by
    purpose (design note 103), omitted when empty so recorded events keep their hashes."""

    usd: float = Field(default=0, ge=0)
    tokens: int = Field(default=0, ge=0)
    unpriced_tokens: int = Field(default=0, ge=0)
    by_family: dict[SpendFamily, float] = Field(default_factory=dict[SpendFamily, float])
    by_purpose: dict[SpendPurpose, float] = Field(
        default_factory=dict[SpendPurpose, float], exclude_if=lambda value: not value
    )


class Estimates(Value):
    """What the runner expected things to cost when the run was planned (dollars)."""

    episode_usd: float = Field(ge=0)
    episode_tokens: int = Field(ge=0)
    round_usd: float = Field(ge=0)
    measurement_usd: float = Field(ge=0)
    steps_usd: dict[LabLayer, float] = Field(default_factory=dict[LabLayer, float])


class Innovation(Value):
    """What one promotion changed, read from the artefacts by the shell (note 098)."""

    step: int = Field(ge=0)
    layer: LabLayer
    title: str
    lines: tuple[str, ...] = ()


# --- Design note 131: the frontier, and what a chained iteration carries over ---------------


class LabFrontierPoint(Value):
    """A configuration on the panel: its pass rate and its cost per episode on each axis."""

    rate: float = Field(ge=0, le=1)
    costs: dict[str, float] = Field(default_factory=dict[str, float])


class FrontierGain(Value):
    """A step's frontier evidence: the axes, both points, the relative frontier gain, and
    whether the candidate was eligible (note 098's rule promoted it and it is not dominated),
    with the outcome that rule gave."""

    axes: tuple[str, ...]
    candidate: LabFrontierPoint
    incumbent: LabFrontierPoint
    gain: float
    eligible: bool
    rule: StepOutcome | None = None


class Prior(Value):
    """A layer's prior on its next-step gain, carried from the previous iteration."""

    mean: float
    sd: float = Field(gt=0)


Piece = Literal["option", "harness", "context"]


class CarriedPiece(Value):
    """One piece of the start: its value at the previous iteration's start and end, its
    compound frontier gain, the discounted gain, and whether it was carried."""

    piece: Piece
    previous: str | None
    final: str | None
    gain: float
    discounted: float
    carried: bool
    reason: str


class SettledOption(Value):
    """A model option found no better against a configuration's context, harness and
    curriculum (`against`, their digest)."""

    option: str
    against: str
    outcome: StepOutcome


class TaskRate(Value):
    """A train task's base pass rate under a context, from a run's episodes."""

    department: str
    task_id: str
    passes: int = Field(ge=0)
    graded: int = Field(ge=1)

    @property
    def rate(self) -> float:
        return self.passes / self.graded


class Carried(Value):
    """What a chained iteration took from the one before it (design note 131)."""

    previous: str
    # This iteration's number in the chain, from 1: the first carries nothing, so at least 2.
    iteration: int = Field(ge=2)
    start: LabConfig
    pieces: tuple[CarriedPiece, ...] = ()
    optimism: float = Field(ge=0, le=1)
    optimism_reason: str
    priors: dict[LabLayer, Prior] = Field(default_factory=dict[LabLayer, Prior])
    settled: tuple[SettledOption, ...] = ()
    failing: tuple[TaskRate, ...] = ()


# --- Design note 138: a quick scan in phases ---------------------------------------------------


class EarlyStop(Value):
    """Why a candidate's panel stopped before its last item (design note 138 §2): no route
    could adopt it (`futility`) or the quality route already would (`efficacy`), with the
    items finished of the panel's, the two predictive probabilities at the look (the
    efficiency route's none while the candidate was not faster) and the episodes aborted."""

    rule: Literal["futility", "efficacy"]
    finished: int = Field(ge=0)
    of: int = Field(ge=1)
    p_quality: float = Field(ge=0, le=1)
    p_efficiency: float | None = Field(default=None, ge=0, le=1)
    aborted: int = Field(default=0, ge=0)


class OptionSettings(Value):
    """Design note 136 §2: what a model option ran with, as the run's profile resolved it."""

    backend: str
    model: str
    reasoning: str | None = None
    temperature: float | None = None
    context_window: int | None = None
    # Design note 144 §3: the option's card for the shortlist, its thinking budget and answer
    # limit; both omitted when unset, so recorded plans keep their hashes.
    thinking_budget: int | None = Field(default=None, exclude_if=lambda v: v is None)
    max_tokens: int | None = Field(default=None, exclude_if=lambda v: v is None)


class DiagnosedCluster(Value):
    """One failure cluster of a diagnosis (note 109 §2): its signature in words, where a fix
    would go (note 109 §3), and the train episodes and tasks that show it."""

    signature: str
    surface: str
    support: int = Field(ge=1)
    tasks: tuple[str, ...] = ()
    episodes: tuple[str, ...] = ()


class Analysis(Value):
    """An attempt's analysis of failed train episodes (design note 138 §4): the pattern it
    names, the episodes that show it, the surface it changes and what the change should fix."""

    pattern: str
    evidence: tuple[str, ...] = ()
    surface: ChangeSurface
    aim: str = Field(max_length=300)


class SkippedLayer(Value):
    """A layer a loop's plan did not run (design note 138 §5), and the finding it rests on."""

    layer: LabLayer
    reason: str


# --- Design note 139: branches, their confirmation and their validation ----------------------


class LeftOut(Value):
    """A positive branch a combination left out, and why ("the same component as intervention 2,
    which gained more")."""

    step: int = Field(ge=0)
    why: str


class CombinedPart(Value):
    """One piece of a combination and the branch step it came from: "playbook item p3",
    "resolve instructions", "setting max_steps", "plugin return_guard"."""

    piece: str
    step: int = Field(ge=0)


# --- Design note 141: the failing turn and the replay screen ------------------------------------

# B141.5: the kind of a located turn. A failed episode's first failing action is located by the
# first rule that holds: a wrong write, the next action after an unrecovered tool error, an
# unwarranted transfer, a missing write's decision once its ids appeared (after the customer's
# agreement, else after the visit's last new information, design note 144 §10.1), the first
# message after the last tool call. A passed episode's decisive write (its first expected
# write), or, without one, the turn it kept the customer (its last reply), is a canary's turn.
# Design note 143 (B143.7): `misroute`, a team's missing write that no seat holding its tool
# ever held: located at the hand-over that seated a colleague without the tool, or at the front
# desk's own decision when it never handed over.
TurnKind = Literal[
    "wrong_write",
    "tool_error",
    "transfer",
    "missing_write",
    "communication",
    "decisive_write",
    "kept",
    "misroute",
]
# The kinds one decision can show (note 141 §2): failure points the screen asks again.
SCREENED_FAILURES: tuple[TurnKind, ...] = ("wrong_write", "transfer", "tool_error", "misroute")


class LocatedTurn(Value):
    """B141.5, B141.9: a graded episode's located decision: its kind, the agent's action number
    in the episode (replies and tool calls, from 1), the index of that action in the record's
    transcript (the prefix asked again is everything before it), the seat that acted (a team
    episode's role; none for a solo agent), the tool, and the turn in words ("went wrong at
    action 8: modify_pending_order_items with item ids no expected action names")."""

    kind: TurnKind
    action: int = Field(ge=1)
    # Design note 144 §10.1 (B144.36): a missing write's decision after the visit's last turn
    # has no turn of its own: `turn` is then the transcript's length (the prefix asked again is
    # the whole transcript) and `action` the next action number. Read it by slicing
    # (`transcript[:turn]`), never by indexing.
    turn: int = Field(ge=0)
    seat: str | None = None
    tool: str | None = None
    text: str = ""
    # Design note 143 (B143.7): at a misroute, the seats that hold the missing write's tool;
    # omitted otherwise, so recorded turns keep their form.
    owners: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)


# Design note 141 §2: what the grader's judge says of one proposed action against the task's
# expected actions. `refused`: the harness held or refused it (a plugin's guard, a verifier).
# Design note 143 (B143.7): at a misroute, a hand-over to a seat holding the missing write's
# tool is `expected_handover`, to any other `wrong_handover`.
ActionClass = Literal[
    "expected_write",
    "wrong_write",
    "warranted_transfer",
    "unwarranted_transfer",
    "read",
    "message",
    "refused",
    "none",
    "expected_handover",
    "wrong_handover",
    # Design note 144 §4a: a reply proposing the due write, and a read split by whether the
    # conversation made it before the decision.
    "expected_proposal",
    "new_read",
    "repeated_read",
]


class ScreenPoint(Value):
    """Note 141 §2: one decision the screen asks again: a diagnosis episode, its task, the
    located turn, and whether it is a failure point (a canary otherwise)."""

    episode: str
    department: str
    task_id: str
    seed: int = Field(ge=0)
    turn: LocatedTurn
    failure: bool
    # Design note 143: the run whose archive holds the episode (none: the screen's own run),
    # the journey and the visit's number in it, and the agent whose decision it is; each
    # omitted when unset, so recorded points keep their hashes.
    run: str | None = Field(default=None, exclude_if=lambda v: v is None)
    journey: str | None = Field(default=None, exclude_if=lambda v: v is None)
    visit: int | None = Field(default=None, ge=0, exclude_if=lambda v: v is None)
    agent: str | None = Field(default=None, exclude_if=lambda v: v is None)


class PointAnswers(Value):
    """B141.6: one point asked `asks` times of each arm: how many answers the judge found right,
    each arm's answers' classes in order, and the tokens the answers used."""

    point: int = Field(ge=0)
    asks: int = Field(ge=1)
    start_right: int = Field(ge=0)
    candidate_right: int = Field(ge=0)
    start_classes: tuple[ActionClass, ...] = ()
    candidate_classes: tuple[ActionClass, ...] = ()
    start_tokens: int = Field(default=0, ge=0)
    candidate_tokens: int = Field(default=0, ge=0)
    # Design note 143 §4: each ask's seconds in order, per arm; omitted when unrecorded.
    start_seconds: tuple[float, ...] = Field(default=(), exclude_if=lambda v: not v)
    candidate_seconds: tuple[float, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 144 §4b (B144.10): each ask's answer, in ask order: the call it proposed
    # (`name {"arg": ...}`) or its reply's first 300 characters; omitted when unrecorded.
    start_answers: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    candidate_answers: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)


Json = JsonValue


# --- Design note 143: an environment's processes, a loop per agent, the screen deciding ----------

# What a run of the processes was played for: the baseline condition's, a loop's start copied
# from the run before it, the run after a loop adopted, the run repeated after a withdrawn
# intervention, and the checkpoint on the evaluation layout.
# Design note 154 §1: `starting_checkpoint`, the baseline condition's configuration on the
# evaluation layout, played once by the experiment's first loop.
ScenariosPurpose = Literal[
    "baseline", "start", "after", "repeat", "checkpoint", "starting_checkpoint"
]
VisitOutcome = Literal["pass", "fail", "tamper", "ungradable"]
# The layers of a loop's steps, in the order a loop takes them (note 143 §4).
AGENT_STEPS: tuple[LabLayer, ...] = ("model", "prompt", "harness", "environment")
# The route a screen passed by: better at the decisions, or as right and faster.
ScreenRoute = Literal["quality", "efficiency"]


class VisitFailure(Value):
    """Where a failed visit went wrong: the agent whose decision it was (a seat of a team) and
    the located turn (note 141 §1, its kind a misroute at a team, B143.7)."""

    agent: str
    turn: LocatedTurn


class VisitRecord(Value):
    """One visit of a journey as a run of the processes played it: the store and its task,
    the store's agent (its front desk at a team), the episode and the run holding its archive,
    the grade, its seconds, the seats that held it in order, its hand-overs and misroutes, and
    its located failure."""

    store: str
    task: str
    agent: str
    episode: str
    run: str
    outcome: VisitOutcome
    seconds: float | None = None
    seats: tuple[str, ...] = ()
    handovers: int = Field(default=0, ge=0)
    misroutes: int = Field(default=0, ge=0)
    failure: VisitFailure | None = None
    tokens: int = Field(default=0, ge=0)
    # Design note 156 §2: the session's ending when it was the loop guard, the context window
    # or the step limit (an ending the seated agent owns); omitted otherwise, so recorded
    # visits keep their hashes.
    ending: str | None = Field(default=None, exclude_if=lambda v: v is None)

    @property
    def agents(self) -> tuple[str, ...]:
        """The agents that took part: the seats in order, else the store's agent."""
        return tuple(dict.fromkeys(self.seats)) if self.seats else (self.agent,)


class JourneyRecord(Value):
    """One scenario's journey in a run of the processes: its visits in order, passing only
    when every visit passed (B127.4)."""

    scenario: str
    journey: str
    outcome: VisitOutcome
    visits: tuple[VisitRecord, ...] = Field(min_length=1)
    seconds: float | None = None


class AgentRank(Value):
    """B143.11: one agent's place in a ranking: its store, its located failures in the run
    ranked, its seconds a visit (the visits it took part in), whether it is set aside, and why
    in words."""

    agent: str
    store: str
    failures: int = Field(ge=0)
    seconds: float | None = None
    set_aside: bool = False
    why: str = ""
    # Design note 156 §1: with more than one play of the start, the most plays one visit
    # failed in at the agent, its failures over every play, and that visit in words; each
    # omitted when unset, so recorded ranks keep their hashes.
    reproducible: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)
    over_plays: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)
    pattern: str = Field(default="", exclude_if=lambda v: not v)


class ScreenVerdict(Value):
    """B143.13: an intervention measured at the decisions it targets: its points, each
    point's answers (both arms, paired by ask number), the wins and losses over the discordant
    pairs and their one-sided exact binomial p-values, the failure points it fixed and the
    canaries it broke (right less often than the start), the seconds a decision of each arm
    and the sign test's p, and whether it is positive and by which route."""

    points: tuple[ScreenPoint, ...] = ()
    answers: tuple[PointAnswers, ...] = ()
    asks: int = Field(default=10, ge=1)
    wins: int = Field(default=0, ge=0)
    losses: int = Field(default=0, ge=0)
    p_better: float = Field(default=1.0, ge=0, le=1)
    p_worse: float = Field(default=1.0, ge=0, le=1)
    fixed: int = Field(default=0, ge=0)
    broken: int = Field(default=0, ge=0)
    start_seconds: float | None = None
    candidate_seconds: float | None = None
    p_faster: float | None = Field(default=None, ge=0, le=1)
    positive: bool = False
    route: ScreenRoute | None = None
    reason: str = ""
    # Design note 144 §4c: the step's failure points no arm answered right in any ask (their
    # `point_key`), the same on every verdict of the step; omitted when none. Design note 155:
    # only a writing step judges, and only where the start was asked at least the screen's
    # asks; the models step names none.
    unmeasurable: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 144 §4c: false when every failure point of the step is unmeasurable, so the
    # step reads "not measurable at its decisions", never "no gain"; omitted when true.
    measurable: bool = Field(default=True, exclude_if=lambda v: v)
    # Design note 154 §4 (B154.7, B154.8): decided by the sequential test, and whether it
    # crossed a bound; one between the bounds when it stopped is not settled.
    sequential: bool = Field(default=False, exclude_if=lambda v: not v)
    settled: bool = Field(default=True, exclude_if=lambda v: v)
    # Design note 155 §2 (B155.3): the start asked again at the failure points no arm had
    # answered right, its answers only (the candidate's fields empty); read by the judgement of
    # `unmeasurable`, never by the wins and losses. The same on every verdict of the step.
    topped_up: tuple[PointAnswers, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 155 §5 (B155.9): positive on the quality route with none of its wins at a
    # failure point.
    canary_only: bool = Field(default=False, exclude_if=lambda v: not v)


class FailurePattern(Value):
    """Design note 156 §1: a visit an agent failed (its scenario and store) over the plays of
    a loop's start: the plays it failed in, of how many, and its kind in each, in play order
    (`ending` for a session the agent's ending closed, §2, with the endings named)."""

    agent: str
    scenario: str
    store: str
    plays: int = Field(ge=1)
    of: int = Field(ge=1)
    kinds: tuple[str, ...] = ()
    endings: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)

    @property
    def visit(self) -> str:
        return f"{self.scenario}/{self.store}"


class VisitTarget(Value):
    """Design note 156 §3: a visit a positive step is replayed on: its scenario, its journey
    and number in it, its store and task, and the play that failed it (its run and episode,
    whose customer notes before it the replays read)."""

    scenario: str
    journey: str
    visit: int = Field(ge=0)
    store: str
    task: str
    run: str
    episode: str
    agent: str


class ReplayVerdict(Value):
    """Design note 156 §3: a positive step's visit replays judged: each arm's passes of its
    replays, the pairs won and lost (the change's replay passed and the start's did not, or
    the reverse), each arm's mean seconds a visit, whether the step is adopted, and why in
    words."""

    replays: int = Field(ge=0)
    passed_with: int = Field(ge=0)
    passed_without: int = Field(ge=0)
    wins: int = Field(ge=0)
    losses: int = Field(ge=0)
    seconds_with: float | None = None
    seconds_without: float | None = None
    route: ScreenRoute
    adopted: bool
    text: str
    # Design note 157 §1, §2: the sign test's one-sided p on the untied pairs (the quality
    # route) and the margin on mean seconds the verdict read; both omitted when unset, so
    # verdicts recorded under note 156 keep their hashes.
    p: float | None = Field(default=None, exclude_if=lambda v: v is None)
    margin: float | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 159 §6: the pairs both arms passed, over which the two means of seconds are
    # taken from now on, and each arm's replays that ended with the case handed to a person;
    # omitted when unset, so verdicts recorded before keep their hashes.
    both_passed: int | None = Field(default=None, exclude_if=lambda v: v is None)
    to_person_with: int | None = Field(default=None, exclude_if=lambda v: v is None)
    to_person_without: int | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 166, part 3 (B166.12): the tasks won, lost and tied, a task won when the
    # change passed more of its replays than the start; `p` is then the test's over the
    # tasks. Omitted when unset, so verdicts recorded before keep their hashes.
    tasks_won: int | None = Field(default=None, exclude_if=lambda v: v is None)
    tasks_lost: int | None = Field(default=None, exclude_if=lambda v: v is None)
    tasks_tied: int | None = Field(default=None, exclude_if=lambda v: v is None)


VisitWord = Literal["fixed", "broken", "unchanged", "unclear", "not_readable"]


class VisitPasses(Value):
    """Design note 157 §5: one visit (`scenario/store`) over a set of plays: how many of the
    plays it was played in it passed, with a Wilson 95% interval."""

    visit: str
    passes: int = Field(ge=0)
    plays: int = Field(ge=0)
    low: float
    high: float


class VisitVerdict(Value):
    """Design note 157 §3, §5 (B157.19): one visit read over two sets of plays: its passes in
    each, the one-sided Fisher exact p that the later passes it less often and more often, and
    the word: broken or fixed at p < 0.05, else unchanged when the rates are less than 0.2
    apart, else unclear."""

    visit: str
    before: int = Field(ge=0)
    before_plays: int = Field(ge=0)
    after: int = Field(ge=0)
    after_plays: int = Field(ge=0)
    verdict: VisitWord
    p_lower: float
    p_higher: float
    # Design note 162 §2 (B162.2): whether any reading of the check's plays could have been
    # broken against the reference's count; omitted when true, so an older verdict reads as it
    # did.
    readable: bool = Field(default=True, exclude_if=lambda value: value)


class PredictionCheck(Value):
    """B143.15: an adopted intervention's predicted fix beside the run that followed: the
    failure point it won (journey, store, kind) and what that visit did next: passed, failed
    elsewhere, or failed at the same decision."""

    step: int = Field(ge=0)
    journey: str
    store: str
    kind: TurnKind
    held: Literal["passed", "failed_elsewhere", "failed_again"]
    # Design note 144 §4e (B144.13): where a failed prediction's visit failed against the
    # point's decision (same, later or earlier) and both action numbers; omitted when passed.
    where: Literal["same", "later", "earlier"] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    action_was: int | None = Field(default=None, ge=1, exclude_if=lambda v: v is None)
    action_now: int | None = Field(default=None, ge=1, exclude_if=lambda v: v is None)


class BreakCheck(Value):
    """B143.14: a journey that passed in the loop's start and failed at the loop's agent in
    the run after it, settled by asks at its new failure decision: each adopted step's verdict
    there against its own start, and the steps withdrawn for a significant loss."""

    journey: str
    store: str
    point: ScreenPoint
    verdicts: dict[int, ScreenVerdict] = Field(default_factory=dict[int, ScreenVerdict])
    withdrawn: tuple[int, ...] = ()


class LayoutVisit(Value):
    """B143.8: one visit of a layout: its store, its task (an open base task), and the
    processes its gold writes exercise."""

    store: str
    task: str
    processes: tuple[str, ...] = ()


class LayoutJourney(Value):
    """B143.8: one scenario of a layout: its journey's id and its visits in order."""

    scenario: str
    journey: str
    visits: tuple[LayoutVisit, ...] = Field(min_length=1)


class AgentCoverage(Value):
    """B143.8: one agent's processes against a layout: those it holds, those the layout's
    visits exercise (each with the visit that does), and the gaps."""

    agent: str
    store: str
    holds: tuple[str, ...] = ()
    exercised: dict[str, tuple[str, ...]] = Field(default_factory=dict[str, tuple[str, ...]])
    gaps: tuple[str, ...] = ()


class LayoutCoverage(Value):
    """B143.8: what the scenarios' layout exercises, per agent, and the tasks it shares with
    the evaluation layout."""

    layout: tuple[LayoutJourney, ...] = ()
    evaluation: tuple[LayoutJourney, ...] = ()
    agents: tuple[AgentCoverage, ...] = ()
    shared: tuple[str, ...] = ()


# --- Design note 144: the experiment memory ----------------------------------------------------


class ShortlistedOption(Value):
    """B144.5: a model option of the catalogue, chosen for the shortlist or left out, with its
    label and the reason in one sentence."""

    option: str
    label: str
    reason: str


class OptionScreen(Value):
    """§1: a model option as a models step screened it for an agent: the loop, whether it was
    positive or adopted, its wins, losses and canaries asked, and its seconds a decision."""

    option: str
    label: str
    loop: int = Field(ge=1)
    positive: bool = False
    adopted: bool = False
    wins: int = Field(default=0, ge=0)
    losses: int = Field(default=0, ge=0)
    canaries: int = Field(default=0, ge=0)
    seconds: float | None = None


class LayerTried(Value):
    """§1: a layer tried for an agent: the loop, the failures it was tried at (failure keys:
    journey, store and kind) and its outcome in words."""

    layer: LabLayer
    loop: int = Field(ge=1)
    failures: tuple[str, ...] = ()
    outcome: str = ""


# "unguarded": open but for its screen, which could ask no canary, so it could adopt nothing
# (B144.12); it is set aside until a run of the processes gives it a decision it got right.
MemoryStatus = Literal["open", "done", "not_measurable", "unguarded"]
SettledHow = Literal["adopted", "kept", "none_shortlisted"]


class RefusedCandidate(Value):
    """Design note 154 §6 (B154.10): a change screened for an agent and not adopted: the layer
    and loop, its label, its screen's wins and losses, and the piece it wrote at that layer
    (`candidate_key`), so the learners are told and the same piece is not screened again."""

    layer: LabLayer
    loop: int = Field(ge=1)
    label: str = ""
    key: str
    wins: int = Field(default=0, ge=0)
    losses: int = Field(default=0, ge=0)


class AgentMemory(Value):
    """§1: an agent's memory as a loop leaves it: its model (settled or not, the option in
    effect, the loop that settled it and how), every option screened for it, what each layer
    tried at which failures, the failure points no arm answered right (`point_key`), its
    loops, its configuration in effect in words, its failures in the latest run of the
    processes, and its status (B144.16) with the status in words."""

    agent: str
    store: str
    option: str | None = None
    option_label: str = ""
    settled_loop: int | None = Field(default=None, ge=1)
    settled_how: SettledHow | None = None
    screened: tuple[OptionScreen, ...] = ()
    tried: tuple[LayerTried, ...] = ()
    unmeasurable: tuple[str, ...] = ()
    loops: tuple[int, ...] = ()
    context: str = ""
    harness: str = ""
    failures: tuple[str, ...] = ()
    status: MemoryStatus = "open"
    # Design note 154 §3 (B154.5): the failure keys (scenario, store, kind) where no arm
    # answered right at any point asked; a key some arm answered right at leaves it.
    unmeasurable_failures: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 154 §6 (B154.10): the changes screened for it and not adopted.
    refused: tuple[RefusedCandidate, ...] = Field(default=(), exclude_if=lambda v: not v)
    status_text: str = ""


# --- Design note 158: learning a failure class, not a task ---------------------------------------

# How a loop's class was named: the planner's, or the fixed class when the planner's failed a
# check or none was given (B158.14, B158.15).
# Design note 159, step 3 (B159.63): `diagnosis`, a class built from a diagnosis, added.
ClassSource = Literal["planner", "fixed", "diagnosis"]


class CandidateClass(Value):
    """Design note 158 §8 (B158.12): an agent's failed survey visits of one located kind (an
    ending its own kind), by their distinct tasks in the survey's order."""

    kind: str
    tasks: tuple[str, ...] = Field(min_length=1)


class FailureClass(Value):
    """Design note 158 §1, §8 (B158.13 to B158.16): the failure class one learning loop learns:
    the agent and its store, the statement in the department's terms, the located kind it was
    grouped by (`planner` when the planner joined kinds), its tasks, its learning tasks (the
    learner sees these), its held-out tasks (it never does) with their replays a side, the
    canary tasks the survey passed, the layer its one step writes at and why, and how it was
    named (with why a planner's class was discarded)."""

    agent: str
    store: str
    statement: str
    kind: str
    tasks: tuple[str, ...]
    learning: tuple[str, ...]
    held_out: tuple[str, ...]
    canaries: tuple[str, ...] = ()
    replays: int = Field(ge=1)
    layer: LabLayer
    reason: str = ""
    source: ClassSource = "fixed"
    discarded: str = Field(default="", exclude_if=lambda v: not v)
