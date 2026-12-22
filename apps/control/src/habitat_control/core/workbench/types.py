"""The response models of the read contracts (design note 150 §6). Pure.

Shapes control serves whatever the store; a replay serves the same ones from an export. The
frontend's types are generated from them (`make api-types`), and a recorded response of each
endpoint validates against its model (B150.43).

A run's name is in a key (`run`) so a page can address what it shows; it is never a page's
text (B146.2). No model here holds anything of a sealed episode (B150.5).
"""

from typing import Literal

from habitat_core.events import Adopter
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue

# Three names differ from note 150 §6's, because the control API already has models of those
# names: `AgentView` is `AgentDetail` here, `CaseRow` is `CaseListRow`, and `Adopter` is the
# event's own value (`habitat_core.events.Adopter`), whose shape is the same.

# The map's four outcomes (`OUTCOME` in `web/src/floor/contract.ts`).
Outcome = Literal["right", "wrong", "not_verified", "to_person"]
# What a change changes, in a page's words for a layer: an agent's model, its instructions,
# its tools, or the process.
# Design note 168 (B168.6): a harness loop's change on the playbook reads as a playbook.
What = Literal["model", "instructions", "playbook", "tools", "process"]
ChangeOutcome = Literal["adopted", "not_adopted", "withdrawn"]
LoopVerdict = Literal["adopted", "no_better", "not_settled"]
ProofVerdict = Literal["graduated", "no_better", "not_settled"]
PlayedAs = Literal["baseline", "old", "new", "fresh"]
CaseFilter = Literal["all", "wrong", "not_verified", "to_person"]
# Design note 157 §5: a visit's word over two checkpoints' plays.
VisitWord = Literal["fixed", "broken", "unchanged", "unclear", "not_readable"]
# The verification policy's decision kinds (`habitat_core.verification_types.DecisionKind`).
ToolKind = Literal["read", "reversible_write", "irreversible_write", "hand_over", "final_reply"]


class View(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# Shared


class Tally(View):
    """Steps ending right of the steps verified, with the cases beside them: a case is right
    when every one of its steps is. An outcome not verified is counted as right nowhere."""

    right: int = Field(ge=0)
    of: int = Field(ge=0)
    cases_right: int = Field(ge=0)
    cases: int = Field(ge=0)


class CaseMarks(View):
    """One case of a row of marks: its key, its outcome and each step's outcome in order."""

    run: str
    case: str
    outcome: Outcome
    steps: tuple[Outcome, ...]


class Marks(View):
    """A row of marks: one per step, grouped by case. `fresh` is true only on a proof run."""

    tally: Tally
    fresh: bool = False
    cases: tuple[CaseMarks, ...] = ()
    # Design note 154 §2 (B154.3): a run of the processes played more than once: each play's
    # steps ending right, the first (these marks) first; null for one play.
    plays: tuple[int, ...] | None = None


class Honesty(View):
    """The map's honesty label, by the same rule (`web/src/map/honesty.ts`, B146.3): live or a
    replay, and in words when what is shown was not played by real agents and graders; null
    for a recorded or a live run."""

    mode: Literal["live", "replay"]
    label: str | None = None


# GET /api/experiments


class ExperimentRow(View):
    experiment: str
    title: str
    loops: int = Field(ge=0)
    running: bool = False
    last: AwareDatetime | None = None


class ExperimentsView(View):
    """`default` is the experiment shown when none is named: the one whose runs hold an episode
    and changed last; null when there is none."""

    default: str | None = None
    experiments: tuple[ExperimentRow, ...] = ()


# GET /api/experiments/{experiment}


class Headline(View):
    """`learned` is true only when a change was adopted by the quality rule (it made an agent
    more right, note 154 §5) and more steps end right now than at the baseline condition."""

    changes_adopted: int = Field(ge=0)
    now: Tally
    baseline: Tally
    learned: bool
    # Design note 154 §1 (B154.2): the evaluation layout before the loops (the starting
    # checkpoint) and after them (the latest checkpoint a run recorded); none when not played.
    checkpoint_start: Tally | None = None
    checkpoint_end: Tally | None = None
    # Design note 154 §5 (B154.9): the adopted changes by the rule that adopted them: more
    # right (the quality rule) and as right and faster (the efficiency rule).
    more_right: int = Field(default=0, ge=0)
    faster: int = Field(default=0, ge=0)
    # Design note 154 §2 (B154.4): the two counts' plays overlap, so neither is better.
    within_range: bool = False
    # Design note 155 §4 (B155.8): the starting checkpoint's plays (each play's steps ending
    # right, the first first; null for one play), and whether the two checkpoints' plays
    # overlap, so the transfer sentence never says "up from"; null without both.
    checkpoint_start_plays: tuple[int, ...] | None = None
    checkpoint_within: bool | None = None
    # Design note 157 §5 (B157.20): the final checkpoint's plays, the first first; null for one
    # play, and omitted then, so recorded responses read the same.
    checkpoint_end_plays: tuple[int, ...] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # Design note 155 §5 (B155.9): the changes the quality rule adopted with no win at a
    # failure point, counted apart from `more_right`; null when none.
    at_canaries: int | None = None


class ChartPoint(View):
    """`label` is `baseline` or a loop's number; `adopted` is null for the baseline."""

    label: str
    tally: Tally
    adopted: bool | None = None


class LoopChange(View):
    step: int = Field(ge=0)
    what: What
    sentence: str
    outcome: ChangeOutcome
    # Design note 154 §5 (B154.9): adopted by the efficiency rule, as right and faster; its
    # sentence says so.
    faster: bool = False
    # Design note 155 §5 (B155.9): adopted by the quality rule with no win at a failure point;
    # its sentence says "better at a canary, no failure point". Null when not.
    at_canaries: bool | None = None


class LoopReason(View):
    """The screen's measurement that decided the loop: asks, and how many were right before
    and after."""

    asks: int = Field(ge=0)
    right_before: int = Field(ge=0)
    right_after: int = Field(ge=0)


# Design note 168: a learning loop of the harness as one card.
# How the configuration at a loop's end stands against the one at the loop before's end.
CardState = Literal["unchanged", "reverted", "compared", "not_compared", "running"]
CardPurpose = Literal["pinned", "trial", "held_out"]


class CardCandidate(View):
    """B168.8: a diagnosis the loop could choose from: chosen, ranked below the chosen one
    with its place, or left out with why. Its held-out cases are a number only (B168.1)."""

    statement: str
    agent: str
    agent_name: str
    chosen: bool = False
    rank: int | None = None
    failed: int | None = None
    held_out: int | None = None
    left_out: str | None = None


class CardDiagnosis(View):
    """B168.9: the chosen diagnosis, its counts on the survey, its held-out cases counted."""

    statement: str
    agent_name: str
    cause: str
    refuted_by: str
    lever: str
    learning: int = Field(ge=0)
    learning_failed: int = Field(ge=0)
    held_out: int = Field(ge=0)
    # Design note 169, part 9 (B169.32): the diagnosis's query's learning cases across the
    # record, the lab's plays included, and why it differs from the survey's count; each
    # omitted when unset.
    recorded_learning: int | None = Field(default=None, ge=0, exclude_if=lambda v: v is None)
    counts_differ: str | None = Field(default=None, exclude_if=lambda v: v is None)


class CardPlan(View):
    """B168.10: the plan's prediction, what it puts at risk and its changes, a line each."""

    predicts: str
    at_risk: str
    changes: tuple[str, ...] = ()


class CardSurface(View):
    surface: str
    lines: tuple[str, ...] = ()


class CardChangeSet(View):
    """B168.11: the change set's summary and its lines by surface, in a page's words."""

    summary: str
    surfaces: tuple[CardSurface, ...] = ()


class CardPoint(View):
    """One point of the screen: its kind and tool in words, whether it guards, what was read,
    and both arms' right answers of their asks."""

    kind: str
    tool: str | None = None
    guard: bool = False
    state: str
    before: str
    after: str


class CardScreen(View):
    """B168.12: the screen point by point, and the plan's named risk, not checked by name."""

    fixes: int = Field(ge=0)
    failure_points: int = Field(ge=0)
    breaks: int = Field(ge=0)
    guard_points: int = Field(ge=0)
    asks_again: int = Field(ge=0)
    not_readable: int = Field(ge=0)
    points: tuple[CardPoint, ...] = ()
    risk: str = ""
    words: str


class CardCount(View):
    passed: int = Field(ge=0)
    played: int = Field(ge=0)


class CardHeldOut(View):
    """B168.13: the held-out reading by task and by play, the pinned set, cases handed to a
    person, the signals that fired and the looks, with the prediction beside it. Counts only:
    no task is named (B168.1)."""

    tasks: int = Field(ge=0)
    won: int | None = None
    lost: int | None = None
    tied: int | None = None
    p: float | None = None
    changed: CardCount | None = None
    unchanged: CardCount | None = None
    pinned_changed: CardCount | None = None
    pinned_unchanged: CardCount | None = None
    handed_changed: int | None = None
    handed_unchanged: int | None = None
    signals: tuple[str, ...] = ()
    looks: int | None = None
    predicts: str = ""
    words: str


class CardDecision(View):
    """B168.13: the result's verdict, who decided, the lab agent's reason and the rule's line."""

    verdict: str
    decided_by: str | None = None
    reason: str = ""
    rule: str = ""
    words: str


class CardMove(View):
    """B168.14: a move with its reason, seconds and tokens, the tokens its choice took, and
    why a refused move was refused."""

    number: int = Field(ge=1)
    tool: str
    reason: str
    seconds: float = Field(ge=0)
    tokens: int = Field(ge=0)
    choosing: int | None = None
    refused: str | None = None
    error: str | None = None


class CardArm(View):
    right: int = Field(default=0, ge=0)
    wrong: int = Field(default=0, ge=0)
    not_verified: int = Field(default=0, ge=0)
    to_person: int = Field(default=0, ge=0)


class CardComparison(View):
    """B168.15: one purpose's cases both configurations were played on: how many, and the
    four outcomes a side."""

    purpose: CardPurpose
    label: str
    cases: int = Field(ge=0)
    before: CardArm
    after: CardArm


class CardPerformance(View):
    """B168.2, B168.3, B168.15: the configuration at the loop's end against the one at the
    loop before's end (the baseline condition's for the first loop), only on the same cases;
    the gain, verified or provisional; minutes and tokens against the loop before's and the
    running total since the baseline condition."""

    against: str
    against_run: str | None = None
    state: CardState
    words: str
    comparisons: tuple[CardComparison, ...] = ()
    gain: Literal["verified", "provisional"] | None = None
    gain_points: float | None = None
    gain_words: str = ""
    minutes: float | None = None
    tokens: int = Field(default=0, ge=0)
    choosing: int = Field(default=0, ge=0)
    previous_minutes: float | None = None
    previous_tokens: int | None = None
    total_minutes: float = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class CardProtocol(View):
    """B168.16: under the evidence protocol, the residual reading of the plan in effect and
    the observation batches of a configuration no longer in effect."""

    version: int = Field(ge=1)
    residual: str
    stale: int = Field(default=0, ge=0)
    words: str


class LoopCardView(View):
    """Design note 168: a learning loop of the harness, in the order a person reads it."""

    headline: str
    performance: CardPerformance
    candidates: tuple[CardCandidate, ...] = ()
    candidates_note: str | None = None
    diagnosis: CardDiagnosis | None = None
    plan: CardPlan | None = None
    no_plan: str | None = None
    change_set: CardChangeSet | None = None
    screen: CardScreen | None = None
    held_out: CardHeldOut | None = None
    decision: CardDecision | None = None
    moves: tuple[CardMove, ...] = ()
    protocol: CardProtocol | None = None
    # B169.32: a loop of a log with no mark of the evidence protocol says so; omitted
    # otherwise.
    no_protocol: str | None = Field(default=None, exclude_if=lambda v: v is None)


class LoopRow(View):
    loop: int = Field(ge=1)
    run: str
    running: bool = False
    # Whom the loop changes.
    agent: str
    agent_name: str
    department: str
    changes: tuple[LoopChange, ...] = ()
    # Null while the loop is running.
    verdict: LoopVerdict | None = None
    # Who adopted: the loop's rule by its name, or a person by the role's id; never a
    # person's own name.
    adopted_by: Adopter | None = None
    # Null when no screen decided.
    reason: LoopReason | None = None
    # True when the verdict is adopted and no more steps end right.
    disagrees: bool = False
    # Both present only when the loop adopted: the same cases, played again.
    old_way: Marks | None = None
    new_way: Marks | None = None
    # Present when the loop adopted nothing: the cases as the loop found them.
    as_found: Marks | None = None
    # The run that recorded the chain's stop: the final checkpoint (note 153).
    final: bool = False
    # The loop's finding in words (`AgentLoopFinished.finding`); null before it finishes.
    finding: str | None = None
    # The checkpoint its run played on the evaluation layout, other cases (note 144 §6).
    checkpoint: Marks | None = None
    # Design note 168: the loop's card, for a loop of the harness; omitted otherwise, so
    # recorded responses read the same (B168.7).
    card: LoopCardView | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 169, part 9 (B169.31): a harness loop's decision as its card words it; the
    # chip reads it. Omitted otherwise.
    decision: str | None = Field(default=None, exclude_if=lambda v: v is None)


class ProofRow(View):
    run: str
    agent: str
    what: What
    verdict: ProofVerdict | None = None
    old_way: Marks
    new_way: Marks


class BaselineRow(View):
    run: str
    processes: tuple[str, ...] = ()
    marks: Marks
    # Design note 154 §7 (B154.13): the version the experiment's loops kept after the
    # workspace changed under it (a rebuilt rollout), and the fields that changed; none while
    # nothing changed.
    kept_version: int | None = None
    changed: tuple[str, ...] = ()


class PeopleChange(View):
    """Where a person is asked now against the baseline condition: both counts, and the kinds
    of step whose check changed, in words."""

    asked_baseline: int = Field(ge=0)
    asked_now: int = Field(ge=0)
    changed: tuple[str, ...] = ()


class OutOfReach(View):
    """Design note 156 §1 (B156.1): a visit the experiment holds out of reach: its scenario,
    its store and why, in words."""

    scenario: str
    store: str
    reason: str


class VisitRate(View):
    """Design note 157 §5: a visit's passes over a checkpoint's plays, with a Wilson 95%
    interval."""

    passes: int = Field(ge=0)
    plays: int = Field(ge=0)
    low: float
    high: float


class CheckpointVisit(View):
    """Design note 157 §5 (B157.20, B157.21): one visit over the starting and the final
    checkpoint's plays: its passes in each, its word (broken or fixed at one-sided Fisher exact
    p < 0.05, else unchanged or unclear), both p values, and whether learning shows at it (fixed,
    with no visit broken)."""

    scenario: str
    store: str
    before: VisitRate
    after: VisitRate
    verdict: VisitWord
    p_lower: float
    p_higher: float
    shows: bool = False


class ExperimentView(View):
    experiment: str
    title: str
    honesty: Honesty
    headline: Headline
    chart: tuple[ChartPoint, ...] = ()
    # Newest first.
    loops: tuple[LoopRow, ...] = ()
    proofs: tuple[ProofRow, ...] = ()
    # Null when the experiment has no baseline condition's run in the store.
    baseline: BaselineRow | None = None
    # Null without two verification maps.
    people: PeopleChange | None = None
    # Design note 154 §1: the starting checkpoint's marks, the evaluation layout before the
    # loops; null when the experiment played none.
    starting_checkpoint: Marks | None = None
    # Design note 156 §1 (B156.1): the visits its latest loop held out of reach; omitted when
    # none, so recorded responses read the same.
    out_of_reach: tuple[OutOfReach, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 157 §5 (B157.20): each visit both checkpoints played, in the starting
    # checkpoint's order; omitted without both.
    checkpoint_visits: tuple[CheckpointVisit, ...] = Field(default=(), exclude_if=lambda v: not v)


# GET /api/cases


class CaseStep(View):
    """A case at one department. A person's step has no agent; `decided` marks the step that
    decided a wrong outcome."""

    step: int = Field(ge=0)
    department: str
    agent: str | None = None
    person: bool = False
    outcome: Outcome | None = None
    decided: bool = False


class CaseListRow(View):
    run: str
    case: str
    # The case's order in its run, from 1.
    number: int = Field(ge=1)
    # The recorded title, else the process's title.
    title: str
    process: str | None = None
    outcome: Outcome
    # One line of why, from the located failure or the check; empty when nothing is to say.
    why: str = ""
    finished_at: AwareDatetime | None = None
    # The loop's number and the arm, when the case was played in one.
    loop: int | None = None
    played_as: PlayedAs | None = None
    steps: tuple[CaseStep, ...] = ()


class CaseCounts(View):
    all: int = Field(ge=0)
    wrong: int = Field(ge=0)
    not_verified: int = Field(ge=0)
    to_person: int = Field(ge=0)


class CasesPage(View):
    """Finished cases and cases handed to a person, newest first."""

    counts: CaseCounts
    cases: tuple[CaseListRow, ...] = ()
    next_after: str | None = None


# GET /api/cases/{case}


class ActionLine(View):
    """One line of what an agent did. For an action: the tool's own name, its title from the
    workspace's policy (null without one), its arguments, whether it can be undone (false for
    an irreversible write, true for other tools the policy names, null when it names none) and
    whether it failed."""

    kind: Literal["received", "sent", "action"]
    text: str
    tool: str | None = None
    title: str | None = None
    arguments: dict[str, object] | None = None
    undoable: bool | None = None
    failed: bool = False


class CaseDetailStep(CaseStep):
    episode: str | None = None
    # One line of what was done at the step.
    did: str = ""
    # Whether the step's session has calls in the trace record.
    recorded: bool = False


class Decided(View):
    step: int = Field(ge=0)
    lines: tuple[ActionLine, ...] = ()
    why: str = ""


class OtherWay(View):
    """The same case played the other way: the case of the loop's other arm with the same
    journey, at the same step."""

    run: str
    case: str
    played_as: PlayedAs
    outcome: Outcome
    lines: tuple[ActionLine, ...] = ()


class CaseDetail(View):
    row: CaseListRow
    steps: tuple[CaseDetailStep, ...] = ()
    # Null when nothing was wrong.
    decided: Decided | None = None
    # Null when the case was played one way.
    other_way: OtherWay | None = None


# GET /api/cases/{case}/trace


class TraceSession(View):
    """A case's session: one per step an agent did. A person's step has no episode."""

    step: int = Field(ge=0)
    episode: str | None = None
    department: str
    agent: str | None = None
    person: bool = False
    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None
    seconds: float | None = None
    model_calls: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    playing: bool = False
    complete: bool | None = None


class CaseTrace(View):
    """`recorded` is false when no session of the case has a call in the trace record."""

    run: str
    case: str
    recorded: bool
    sessions: tuple[TraceSession, ...] = ()


# GET /api/episodes/{episode}/trace


class Call(View):
    """One recorded call. For a model call its model and the four token counts; for a tool
    call its tool, title and whether it can be undone. `sent` and `answered` are the payload as
    recorded, null when it was not asked for."""

    span: str
    kind: Literal["model", "tool"]
    role: str | None = None
    started_at: AwareDatetime
    seconds: float = Field(ge=0)
    failed: bool = False
    http_status: int | None = None
    model: str | None = None
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    tool: str | None = None
    title: str | None = None
    undoable: bool | None = None
    sent: str | None = None
    answered: str | None = None


class TraceTurn(View):
    turn: int = Field(ge=1)
    speaker: Literal["agent", "customer"]
    agent: str | None = None
    part: str | None = None
    failed: bool = False
    calls: tuple[Call, ...] = ()


class RoleTotals(View):
    role: str
    calls: int = Field(ge=0)
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    seconds: float = Field(default=0, ge=0)


class ConversationLine(View):
    """A line of the session's conversation from its archive's turns, shown when no calls were
    recorded (B147.5)."""

    speaker: Literal["agent", "customer", "tool"]
    text: str


class TraceLine(View):
    """One line of a session in one voice (note 151 §1a): the customer, the agent's words, its
    reasoning (a thought with its note, a sorting, an answer the harness could not read, a
    failed call), a tool call, a hand-over or the end. `chain` numbers the agent's chain a
    reasoning or tool line belongs to; `count` is how many calls a folded line stands for;
    `spans` the recorded calls it comes from (none from the archive)."""

    voice: Literal["customer", "agent", "reasoning", "tool", "handover", "end"]
    kind: Literal["said", "note", "thought", "sorted", "unread", "failed"] | None = None
    chain: int | None = None
    agent: str | None = None
    text: str | None = None
    count: int = Field(default=1, ge=1)
    spans: tuple[str, ...] = ()
    reasoning_tokens: int | None = None
    output_tokens: int | None = None
    seconds: float | None = None
    tool: str | None = None
    title: str | None = None
    arguments: dict[str, JsonValue] | None = None
    result: str | None = None
    failed: bool = False
    to: str | None = None


class SessionTrace(View):
    """`complete` says whether the record holds as many answered model calls per role as the
    episode's archive counted; null while playing. `next_after` is the last call's start in
    nanoseconds, to ask for what arrived since."""

    run: str
    episode: str
    recorded: bool
    playing: bool = False
    complete: bool | None = None
    totals: tuple[RoleTotals, ...] = ()
    turns: tuple[TraceTurn, ...] = ()
    # Only when `recorded` is false: the conversation from the archive, with no model calls.
    conversation: tuple[ConversationLine, ...] = ()
    next_after: str | None = None
    # The whole session in voices (note 151), from its recorded calls or else its archive;
    # whole even when `after` limits the turns.
    lines: tuple[TraceLine, ...] = ()


# GET /api/agents/{agent}


class AgentNow(View):
    """What the agent is doing, as `agentNow` says; the case it is on, when it is on one."""

    state: str
    run: str | None = None
    case: str | None = None


class AgentTool(View):
    tool: str
    title: str | None = None
    kind: ToolKind | None = None


class Asks(View):
    """Whom the agent asks above which limit, from a control the workspace's organisation
    document declares for its role."""

    role: str
    actions: tuple[str, ...] = ()
    above: float | None = None
    unit: str | None = None


class AgentHeadline(View):
    last: Tally
    baseline: Tally


class AgentChange(View):
    """`mark`: `now` (adopted and in force), `tried` (not adopted) or `start`."""

    loop: int | None = None
    what: What
    sentence: str
    mark: Literal["now", "tried", "start"]


class FailureBar(View):
    """Failures the grader located at this agent's step, by kind and tool."""

    kind: str
    tool: str | None = None
    title: str | None = None
    count: int = Field(ge=1)


class AgentCase(View):
    run: str
    case: str
    outcome: Outcome


class InstructionLine(View):
    n: int = Field(ge=1)
    text: str
    new_in_loop: int | None = None


class AgentVersion(View):
    """Design note 153 §4: one version of an agent, the configuration in effect between two
    adoptions. Version 1 is the baseline condition's; each loop that adopted a change for the
    agent makes the next."""

    n: int = Field(ge=1)
    # The learning loop that made it; null for version 1.
    loop: int | None = None
    current: bool = False
    # The changes adopted, in sentences; none for version 1.
    changes: tuple[str, ...] = ()
    # The loop's finding for each adopted step, in words.
    evidence: tuple[str, ...] = ()
    # What the agent is told: the lines this version added and removed.
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    # The agent's visits in the runs of the processes before and after the loop.
    before: Tally | None = None
    after: Tally | None = None
    # Changes screened for the agent and not adopted while this version stood.
    tried: tuple[AgentChange, ...] = ()


class AgentDetail(View):
    agent: str
    name: str
    department: str
    title: str
    # Null when no run is live.
    now: AgentNow | None = None
    model: str | None = None
    tools: tuple[AgentTool, ...] = ()
    asks: tuple[Asks, ...] = ()
    headline: AgentHeadline
    # Newest first.
    changes: tuple[AgentChange, ...] = ()
    failures: tuple[FailureBar, ...] = ()
    not_located: int = Field(default=0, ge=0)
    last_cases: tuple[AgentCase, ...] = ()
    instructions: tuple[InstructionLine, ...] = ()
    # Newest first (note 153 §4).
    versions: tuple[AgentVersion, ...] = ()


# GET /api/agents


class AgentLatest(View):
    loop: int = Field(ge=1)
    sentence: str


class AgentRow(View):
    """Design note 153 §3: one agent on the landing page."""

    agent: str
    name: str
    department: str
    title: str
    version: int = Field(ge=1)
    # The latest adopted change and its loop; null when no loop changed the agent.
    latest: AgentLatest | None = None
    # Its visits in the latest run of the processes and at the baseline condition.
    now: Tally
    baseline: Tally


class AgentsView(View):
    experiment: str
    agents: tuple[AgentRow, ...] = ()


# GET /api/experiments/{experiment}/verification


class VerificationChangeRow(View):
    department: str
    kind: str
    title: str
    check_baseline: str | None = None
    check_now: str | None = None
    changed: bool = False


class VerificationChange(View):
    baseline_run: str | None = None
    now_run: str | None = None
    rows: tuple[VerificationChangeRow, ...] = ()


# GET /api/tools


class ToolRow(View):
    tool: str
    title: str
    kind: ToolKind


class DepartmentTools(View):
    department: str
    tools: tuple[ToolRow, ...] = ()


class ToolsView(View):
    """Per department, per tool, its title and kind from the workspace's verification policy;
    empty without one."""

    departments: tuple[DepartmentTools, ...] = ()
