"""A learning loop of the harness (design note 159, "How step 3 is built").

Under a spec's `harness`, control makes a loop's eight moves in a fixed order: `observe` (the
survey), `index`, `diagnose` (the diagnostic agent), `plan` and `implement` (the performance
agent), `trial` (the change set on its class's learning tasks, whole), `run_loop` (the
held-out pairs, the pinned set and the gate) and `track` (the tracker agent). Each move is
recorded once (`MoveMade`) when it ends, with its reason, its seconds and its tokens; a loop
that ends early records the moves it did not make as skipped, with why.

Every move is a function of what the run's log holds: it reads its own records first and
makes only what is missing, so a run stopped anywhere is run again without asking an agent or
playing a visit twice. The gate, the pinned set, the run after an adoption, its check against
the reference and the revert are the class loop's (`lab_scenarios`), reused as they are.

Three measurements are played only where a loop needs them (B159.68, B159.69): an agent's
pinned set when a change set of its own has passed its trial, the reference when a loop first
adopts (at once with the run after it), and the final checkpoint when the chain adopted
something.

What the loop cannot do itself, it asks its executor for through `HarnessExecutor`: the
stack's (the learn service's agents, the `memory` server, the record) or the synthetic
world's. The loop builds no request to a service.
"""
# pyright: reportPrivateUsage=false

from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Literal, Protocol, TypedDict

from habitat_core.agent_claims import hidden_tools, plan_problem, unplayable
from habitat_core.change_screen import itself_words, reading_lines, screen_refusal
from habitat_core.classes import base_task, candidate_digest, class_targets, specifics
from habitat_core.dataset import ClassCounts, Diagnosis, QueryRefused
from habitat_core.events import (
    Adopter,
    AgentLoopFinished,
    AttemptProposed,
    CandidatesRanked,
    ChainStopped,
    ChainStopReason,
    ChangeSetRecorded,
    CheckPlayed,
    ClassNamed,
    DiagnosisRecorded,
    ExperimentRunEnded,
    LabStepped,
    LabStepStarted,
    Log,
    LoopChecked,
    LoopContinued,
    MemoryUpdated,
    MemoryWritten,
    MoveMade,
    PlanRecorded,
    ResultRecorded,
    ScenariosRan,
    ScreenRan,
    SurveyRecorded,
    VisitsReplayed,
)
from habitat_core.evidence_rank import RevertedWork
from habitat_core.experiment_memory import after_resume, deadline_of, minutes_left
from habitat_core.harness_asks import (
    AgentUse,
    LabAnswer,
    LegalMove,
    PlanAnswer,
    ReviewAnswer,
    TrackAnswer,
)
from habitat_core.harness_clock import LoopClock, loop_clock, ticks
from habitat_core.harness_loop import (
    CHANGE_SET_ASKS,
    LEVER_WORDS,
    NO_CANDIDATE,
    Candidate,
    CheckLedger,
    ClassTasks,
    Counted,
    LeftOut,
    LoopState,
    Rate,
    candidate_diagnoses,
    candidates_ranked,
    change_lines,
    change_set_problems,
    check_ledger,
    diagnosis_agent,
    early_signals,
    fired,
    gain_points,
    gain_state,
    held_out_draw,
    learning_rate,
    left_out_words,
    passes,
    provisional_reasons,
    record_id,
    replays_a_side,
    rule_line,
    short,
    source_ranked,
    stage_minutes,
    stage_words,
    trial_draw,
    trial_verdict,
    within,
)
from habitat_core.harness_records import (
    MOVES,
    ArmCount,
    Bank,
    ChangeLines,
    ChangeSetRecord,
    ImprovementPlan,
    LoopResult,
    MemoryEntry,
    Move,
    MoveTool,
    ResultVerdict,
    Strategy,
    StrategyPart,
)
from habitat_core.lab import PROMOTED, LabSpec
from habitat_core.lab_types import (
    AgentPieces,
    ChangeSurface,
    FailureClass,
    JourneyRecord,
    LabConfig,
    LabLayer,
    ScreenVerdict,
    SpendTotal,
    VisitRecord,
)
from habitat_core.scenarios import failure_keys, journeys_line, replay_verdict, store_word
from habitat_core.tracked import InterventionFacts, InterventionKeys, index, related
from pydantic import JsonValue

from habitat_control.shell.lab import Plan, StepFailedError
from habitat_control.shell.lab_ahead import play_ahead
from habitat_control.shell.lab_change_screen import ScreenOf, change_screen, screen_of
from habitat_control.shell.lab_scenarios import (
    SCENARIOS,
    SCREEN_RULE,
    HeldOut,
    ProcessesPlayed,
    Proposal,
    StartRecord,
    _after,
    _after_works,
    _broken_words,
    _check,
    _class_agents,
    _clipped,
    _done,
    _ended,
    _final_checkpoint,
    _in_effect,
    _latest_journeys,
    _measure,
    _pinned,
    _pinned_of,
    _plays,
    _record_verification,
    _recorded,
    _reference,
    _refreshed,
    _remember,
    _scenarios,
    _seen,
    _since,
    _starting_checkpoint,
    _survey,
    _until,
    _writing,
    deadline_stop,
    loop_number,
    record_reference,
    reference_works,
    replay_arms,
    screens,
)

if TYPE_CHECKING:
    from habitat_control.shell.lab import LabRunner

# In step 3 an experiment has one experiment run (one start of the lab agent), numbered 1.
EXPERIMENT_RUN: Final = 1
# How an agent the meter did not admit says so (B159.42, `shell.agents.NOT_ADMITTED`).
NOT_ADMITTED: Final = "not admitted"
# Why a move was made, where the reason is its place in the fixed order.
FIXED_ORDER: Final = "its place in the fixed order"
# What the diagnostic agent is asked for (B159.62).
DIAGNOSE_SCOPE: Final = "the organisation"
# B159.52: this many loops in a row without a diagnosis stop the chain.
BARREN_LOOPS: Final = 2


# --- The executor's port -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Indexed:
    """What the `memory` server's index added for a loop: the graded episodes it had not
    indexed and their interactions; or why it could not."""

    episodes: int = 0
    rows: int = 0
    error: str = ""


@dataclass(frozen=True, slots=True)
class DiagnoseAsk:
    """B159.62: what the diagnostic agent is asked: the organisation's failure classes, with
    the agents the spec names and the experiment's earlier results in the question's words."""

    loop: int
    experiment: str
    scope: str
    question: str
    # Steps 4 and 5: the move's number under the lab agent (0: the fixed order), and the
    # strategy's part for the diagnostic agent.
    move: int = 0
    strategy: str = ""


@dataclass(frozen=True, slots=True)
class DiagnoseAnswer:
    """The diagnoses the agent returned, each counted on both partitions with its record id;
    those refused (a class query that does not run), in words; and what the run used."""

    diagnoses: tuple[Counted, ...] = ()
    refused: tuple[str, ...] = ()
    use: AgentUse = field(default_factory=AgentUse)


@dataclass(frozen=True, slots=True)
class ClassAsk:
    """What the performance agent's two asks share (B159.64, B159.65): the loop, the agent and
    its store, the diagnosis with its record and counts, the loop's configuration, the survey
    visits of the class's learning tasks, and the experiment's earlier results in words.
    Nothing of the held-out partition but the counts (B159.56)."""

    loop: int
    experiment: str
    agent: str
    store: str
    record: str
    diagnosis: Diagnosis
    counts: ClassCounts
    config: LabConfig
    learning: tuple[VisitRecord, ...]
    earlier: tuple[str, ...] = ()
    # Steps 4 and 5: the move's number under the lab agent (0: the fixed order), and the
    # strategy's part for the performance agent.
    move: int = 0
    strategy: str = ""


@dataclass(frozen=True, slots=True)
class ChangeAsk:
    """B159.65: a change set for a plan: the step it is registered under, which ask this is,
    and why control refused the one before it (B159.54). B159.93: from a diagnosis directly
    there is no plan, and `like` holds the lines of the adopted change set to start from."""

    of: ClassAsk
    plan: ImprovementPlan | None
    plan_record: str | None
    step: int
    attempt: int = 1
    refused: str = ""
    like: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Implemented:
    """A change set as its executor returns it: the agent it changes, each change's surface
    and lines, the agent's candidate that carries it (registered one surface after another;
    none when it was not registered) and why not, the performance agent's summary and what
    its run used."""

    agent: str
    changes: tuple[ChangeLines, ...] = ()
    candidate: LabConfig | None = None
    refused: str = ""
    summary: str = ""
    use: AgentUse = field(default_factory=AgentUse)


@dataclass(frozen=True, slots=True)
class TrackQuery:
    """B159.70: what a loop showed, for the tracker agent: its diagnosis, plan, change set
    and result, and the figures control computed. No held-out task is in it (B159.56)."""

    loop: int
    experiment: str
    agent: str
    store: str
    record: str | None
    diagnosis: Diagnosis | None
    result: LoopResult
    plan: ImprovementPlan | None = None
    change_lines: tuple[str, ...] = ()
    figures: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    # Steps 4 and 5: the experiment run, the move's number under the lab agent (0: the fixed
    # order) and the strategy's part for the tracker agent. At an experiment run's end
    # (B159.98) the ask names no agent and no diagnosis, and `figures` holds the run's.
    experiment_run: int = EXPERIMENT_RUN
    move: int = 0
    strategy: str = ""


@dataclass(frozen=True, slots=True)
class ChooseAsk:
    """B159.90: what the lab agent is asked with before a move: its goals, its strategy,
    where the experiment is, the experiment run's moves so far, the records in hand, the
    moves that are legal now, why control refused the move it chose before (B159.81), and
    the entries of its own bank this experiment wrote (B159.98). Everything is in words or
    in record ids control holds; no held-out task is in it (B159.84). `chosen` counts the
    moves of this loop that were chosen so far (made, refused, or made in the lab agent's
    place); `state` is what `legal` was computed from, for an executor with no model."""

    loop: int
    experiment: str
    experiment_run: int
    move: int
    chosen: int
    goals: str
    strategy: str
    strategy_version: int
    position: tuple[str, ...]
    moves: tuple[str, ...]
    records: tuple[str, ...]
    legal: tuple[LegalMove, ...]
    state: LoopState
    refused: str = ""
    bank: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ReviewQuery:
    """B159.92: one diagnosis or plan for the diagnostic agent to review in a run of its own:
    the record as recorded and not its author's trajectory, and the experiment's other
    diagnoses, "<record id>: <class in words>", so that it can name a duplicate."""

    loop: int
    experiment: str
    move: int
    record: str
    kind: Literal["diagnosis", "plan"]
    content: Mapping[str, JsonValue]
    others: tuple[str, ...] = ()
    strategy: str = ""


@dataclass(frozen=True, slots=True)
class RememberAsk:
    """B159.97, B159.98: an entry control writes to the lab agent's bank itself: the
    strategy's new version under `strategy`, an experiment run's figures under
    `experiment-run-<experiment>-<n>`."""

    loop: int
    entry: str
    content: str
    about: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    bank: Bank = "lab_agent"


@dataclass(frozen=True, slots=True)
class Remembered:
    """The entry as the `memory` server acknowledged it, or why it was not written."""

    entry: MemoryEntry | None = None
    error: str = ""


class HarnessExecutor(Protocol):
    """What a loop of the harness asks of its executor beside `ScenariosExecutor`. An agent
    that fails, or that the meter does not admit ("not admitted: ..."), answers with its
    error and nothing else; none of these raises for it."""

    def index_loop(self, loop: int, experiment_run: int = EXPERIMENT_RUN) -> Indexed:
        """The loop's graded episodes not indexed yet, added to the index of interactions
        (the `memory` server's `index`), stamped with the experiment run."""
        ...

    def diagnose_loop(self, ask: DiagnoseAsk) -> DiagnoseAnswer:
        """The diagnostic agent's diagnoses, each counted on the learning and the held-out
        partition (B159.36)."""
        ...

    def agent_tools(self, agent: str, department: str) -> tuple[str, ...] | None:
        """Design note 171 (B171.4): the tools the agent can call at `department`; none when
        the executor cannot say."""
        ...

    def class_tasks(self, query: str, department: str) -> ClassTasks | QueryRefused:
        """The tasks at `department` of the cases a class query selects on each partition,
        with how many of each task's cases passed. For control's own use (B159.56)."""
        ...

    def plan_change(self, ask: ClassAsk) -> PlanAnswer:
        """The performance agent's plan for the diagnosis, or "not supported"."""
        ...

    def implement_change(self, ask: ChangeAsk) -> Implemented:
        """The performance agent's change set for the plan, its candidate registered."""
        ...

    def track_loop(self, ask: TrackQuery) -> TrackAnswer:
        """The tracker agent's entries for the loop, as the `memory` server acknowledged
        them."""
        ...

    def choose(self, ask: ChooseAsk) -> LabAnswer:
        """Steps 4 and 5 (B159.90): the lab agent's next move, its arguments and its reason;
        no move, with its error, when it failed."""
        ...

    def review(self, ask: ReviewQuery) -> ReviewAnswer:
        """B159.92: the diagnostic agent's review of a diagnosis or a plan."""
        ...

    def remember(self, ask: RememberAsk) -> Remembered:
        """B159.97, B159.98: an entry of control's own written to a memory bank through the
        `memory` server: added, or a new version when the bank holds the entry."""
        ...

    def contract_problem(self) -> str | None:
        """B159.113, B159.114: why no loop may start on the learn service as it is: it holds
        another harness contract than control, states none, or does not answer; nothing when
        the two agree."""
        ...


def _agents(runner: "LabRunner") -> HarnessExecutor:
    return runner.executor  # type: ignore[return-value]


# --- The loop's state, read from the log ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Loop:
    """One loop's fixed surroundings: the runner, the plan, its number and its start."""

    runner: "LabRunner"
    plan: Plan
    number: int
    start: StartRecord
    # Steps 4 and 5: the experiment run the loop belongs to, the strategy in force, and the
    # move being made (`shell.lab_moves`). In the fixed order: 1, none and none.
    experiment_run: int = EXPERIMENT_RUN
    strategy: Strategy | None = None
    choice: "Choice | None" = None

    @property
    def experiment(self) -> str:
        return self.runner.loaded.name

    @property
    def spec(self) -> LabSpec:
        return self.runner.spec

    @property
    def lab(self) -> bool:
        """Whether the lab agent chooses this loop's moves (B159.90)."""
        harness = self.spec.harness
        return harness is not None and harness.lab is not None

    @property
    def move(self) -> int:
        """The number of the move being made under the lab agent; 0 in the fixed order."""
        return self.choice.number if self.choice is not None else 0

    def part(self, agent: StrategyPart) -> str:
        """B159.97: the strategy's part for an agent; none in the fixed order."""
        return self.strategy.part(agent) if self.strategy is not None else ""

    def moves(self) -> list[Move]:
        """Every move this loop recorded, in order."""
        return [m.move for m in _since(self.runner, MoveMade)]

    def made(self) -> dict[MoveTool, Move]:
        """The moves this loop recorded, by tool (B159.60). Under the lab agent a tool may be
        chosen more than once, so only the move being made counts: a function of a move
        then makes it unless that very move is recorded."""
        if self.lab:
            return {m.tool: m for m in self.moves() if m.number == self.move}
        return {m.tool: m for m in self.moves()}

    def tokens(self) -> int:
        return sum(m.tokens for m in self.moves())

    def after(self, tool: MoveTool) -> list[object]:
        """What the run recorded after its last move of `tool` (all of it when it recorded
        none): what a move of that tool still being made has recorded so far."""
        payloads: list[object] = [e.payload for e in after_resume(self.runner.store.read())]
        last = max(
            (i for i, p in enumerate(payloads) if isinstance(p, MoveMade) and p.move.tool == tool),
            default=-1,
        )
        return payloads[last + 1 :]


@dataclass(frozen=True, slots=True)
class Choice:
    """Steps 4 and 5 (B159.90): the move being made under the lab agent: its number among the
    loop's moves, the lab agent's reason and arguments (empty for a move that is control's
    own), what the choice took, why control refused it (B159.81), and the lab agent's error
    when control made the move in its place (B159.82)."""

    number: int
    reason: str = ""
    arguments: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    seconds: float | None = None
    tokens: int | None = None
    refused: str | None = None
    fallback: str | None = None
    # B160.71: the proposals the lab server refused in the run that made this choice.
    refused_proposals: tuple[str, ...] = ()
    # Design note 169 (B169.12): the lab runner's provider refused the ask of this choice.
    provider_refused: bool = False


@dataclass(frozen=True, slots=True)
class _Class:
    """The loop's chosen diagnosis and its class, as the moves after `diagnose` read them."""

    named: ClassNamed
    counted: Counted
    survey: SurveyRecorded

    @property
    def found(self) -> FailureClass:
        return self.named.failure_class

    @property
    def agent(self) -> str:
        return self.found.agent

    @property
    def store(self) -> str:
        return self.found.store

    @property
    def layer(self) -> LabLayer:
        return self.found.layer

    def visits(self, tasks: Sequence[str]) -> tuple[VisitRecord, ...]:
        by_task = {v.task: v for v in self.survey.visits}
        return tuple(by_task[t] for t in tasks if t in by_task)


def tokens_of(use: AgentUse) -> int:
    return sum(u.input_tokens + u.output_tokens for u in use.usage)


class SecondModel(TypedDict):
    """A move's fields for what the second model cost its agent (design note 164)."""

    second_model_asks: int
    second_model_seconds: float
    second_model_cut_off: int


def second_model_of(uses: Sequence[AgentUse]) -> SecondModel:
    """B164.6: what the second model cost a move, as the move's fields: the asks of every
    ask of the agent the move made, their seconds and the answers cut off, summed."""
    return {
        "second_model_asks": sum(u.second_model_calls for u in uses),
        "second_model_seconds": round(sum(u.second_model_seconds for u in uses), 3),
        "second_model_cut_off": sum(u.second_model_cut_off for u in uses),
    }


def not_admitted(error: str | None) -> bool:
    return bool(error) and str(error).startswith(NOT_ADMITTED)


def _visit_tokens(visits: Sequence[VisitRecord]) -> int:
    return sum(v.tokens or 0 for v in visits)


def _flat(arm: Sequence[Sequence[VisitRecord]]) -> list[VisitRecord]:
    return [visit for target in arm for visit in target]


def _made(
    loop: _Loop,
    tool: MoveTool,
    began: float,
    reason: str = FIXED_ORDER,
    *,
    record: str | None = None,
    tokens: int = 0,
    episodes: int = 0,
    seconds: float | None = None,
    skipped: bool = False,
    error: str | None = None,
    text: str = "",
    uses: Sequence[AgentUse] = (),
    memo: bool = False,
) -> Move:
    """B159.60: a move recorded once, when it ends. `uses` are the uses of the asks of an
    agent the move made, for what its second model cost (B164.6). Design note 169 (B169.6):
    a `memo` is a `run_loop` that added no assignment and was answered with the reading in
    hand."""
    runner = loop.runner
    took = max(0.0, runner.clock() - began) if seconds is None else seconds
    choice = loop.choice
    move = Move(
        number=choice.number if choice is not None else MOVES.index(tool) + 1, tool=tool,
        reason=(choice.reason if choice is not None else "") or reason, record=record,
        seconds=round(took, 3), tokens=tokens, episodes=episodes, skipped=skipped, error=error,
        text=text,
        chosen_seconds=None if choice is None or choice.seconds is None
        else round(choice.seconds, 3),
        chosen_tokens=choice.tokens if choice is not None else None,
        arguments=dict(choice.arguments) if choice is not None else {},
        refused=choice.refused if choice is not None else None,
        fallback=choice.fallback if choice is not None else None,
        refused_proposals=choice.refused_proposals if choice is not None else (),
        memo=memo,
        provider_refused=choice.provider_refused if choice is not None else False,
        **second_model_of(uses),
    )  # fmt: skip
    runner.append(
        MoveMade(
            loop=loop.number, move=move, experiment_run=loop.experiment_run if loop.lab else None
        )
    )
    said = error or text or reason
    runner.progress(
        f"learning loop {loop.number}, move {move.number}, {tool}"
        f"{' (skipped)' if skipped else ''}: {said}"
    )
    return move


def _skip(loop: _Loop, after: MoveTool, reason: str, but: Sequence[MoveTool] = ()) -> None:
    """The moves after `after` the loop does not make, each recorded as skipped with why;
    those in `but` are left to be made. Under the lab agent nothing is skipped: the lab agent
    sees what the move came to and chooses the next (B159.90)."""
    if loop.lab:
        return
    made = loop.made()
    for tool in MOVES[MOVES.index(after) + 1 :]:
        if tool not in made and tool not in but:
            _made(loop, tool, loop.runner.clock(), reason, skipped=True, seconds=0.0)


def _chain(loop: _Loop) -> tuple[tuple[str, tuple[object, ...]], ...]:
    """The chain's earlier runs' payloads, newest first."""
    return tuple(
        (name, tuple(e.payload for e in log)) for name, log in _scenarios(loop.runner).chain_logs()
    )


def _all[T](loop: _Loop, kind: type[T]) -> list[T]:
    """What the experiment recorded of `kind`: this run's, then the chain's earlier runs',
    newest first."""
    mine = _recorded(loop.runner, kind)
    theirs = [p for _, payloads in _chain(loop) for p in payloads if isinstance(p, kind)]
    return [*mine, *theirs]


def _surfaces(spec: LabSpec) -> tuple[ChangeSurface, ...]:
    """The surfaces a change set may name in step 3: the instructions of the modules and the
    playbook where the spec has a context layer (its components, when it names them), and the
    harness settings where it has a harness layer."""
    found: list[ChangeSurface] = []
    prompt: tuple[ChangeSurface, ...] = ("resolve", "triage", "playbook")
    if spec.layers.prompt is not None:
        named = spec.layers.prompt.components
        found.extend(s for s in prompt if not named or s in named)
    if spec.layers.harness is not None:
        found.append("settings")
    return tuple(found)


# --- The loop ------------------------------------------------------------------------------------


def run_harness_loop(runner: "LabRunner", plan: Plan, number: int, start: StartRecord) -> None:
    """Design note 159, step 3: one learning loop of the harness, unless the chain stops
    before it; after a stop, or after the last seed's loop, the chain's end. A loop run again
    resumes after what it recorded (B159.60)."""
    # B159.50: the agents are checked before anything is played.
    _class_agents(runner, plan, note=159)
    # B159.113: and so is the learn service's copy of the harness contract.
    problem = _agents(runner).contract_problem()
    if problem is not None:
        raise StepFailedError(problem, SpendTotal())
    if runner.seed == runner.spec.seeds[0]:
        # The reading a final checkpoint is compared with: copied when the spec names one.
        _starting_checkpoint(runner, number, start)
    loop = _Loop(runner, plan, number, start)
    previous = _scenarios(runner).memory()
    stopped = _stopped_before(loop)
    if stopped is None and loop.lab:
        # Steps 4 and 5 (B159.90): the lab agent chooses the moves.
        from habitat_control.shell.lab_moves import run_lab_moves

        run_lab_moves(loop, previous)
    elif stopped is None and not _recorded(runner, AgentLoopFinished):
        _moves(loop, previous)
    if stopped is None:
        stopped = next(iter(reversed(_since(runner, ChainStopped))), None)
    # B159.69: the chain's end before the last line, so the line's rate counts it (B159.109).
    last = stopped is not None or runner.seed == runner.spec.seeds[-1]
    said = _chain_end(loop) if last else ""
    # B159.72: the run's last line leads with the rate.
    ended = _recorded(runner, AgentLoopFinished)
    parts = [experiment_rate(loop)]
    # B159.96, B159.99: the experiment run this loop ended, and the strategies so far.
    for run in _recorded(runner, ExperimentRunEnded):
        parts.append(f"experiment run {run.experiment_run} ended ({run.reason}): {run.rate}")
        if run.decisions:
            # Design note 166 (B166.29): every decision, and those where the two differed.
            parts.append("its decisions: " + " | ".join(run.decisions))
            parts.append(
                "decisions where the lab agent and the rule differed: "
                + (" | ".join(run.differed) if run.differed else "none")
            )
        if run.strategies:
            parts.append(run.strategies)
    if ended:
        parts.append(
            "the loop adopted nothing" if ended[-1].nothing_adopted
            else "the loop adopted its changes"
        )  # fmt: skip
    if stopped is not None:
        parts.append(stopped.text)
    if said:
        parts.append(said)
    _ended(runner, "; ".join(parts))


def _stopped_before(loop: _Loop) -> ChainStopped | None:
    """The chain's stop this run recorded since its last resume, or its stop for the
    deadline before this loop's first move, recorded once (B144.18, B159.47)."""
    runner = loop.runner
    recorded = _since(runner, ChainStopped)
    if recorded:
        return recorded[-1]
    if _since(runner, MoveMade):
        return None
    found = deadline_stop(runner, loop.number)
    if found is not None:
        runner.append(found)
        runner.progress(f"learning loop {loop.number}: {found.text}")
    return found


def _stop_chain(loop: _Loop, reason: ChainStopReason, text: str) -> None:
    """A stop the loop itself found (B159.51, B159.52, B159.58), recorded once after its end:
    the loops after it end at once, saying so."""
    runner = loop.runner
    if _since(runner, ChainStopped):
        return
    until = _until(runner)
    found = ChainStopped(
        loop=loop.number + 1, reason=reason, text=f"the chain stops: {text}",
        loops=len(_scenarios(runner).loop_history()) + 1,
        minutes_left=minutes_left(runner.clock(), deadline_of(until)) if until else None,
    )  # fmt: skip
    runner.append(found)
    runner.progress(f"learning loop {loop.number}: {found.text}")


def _chain_end(loop: _Loop) -> str:
    """B159.69: after the chain stops, or after the last seed's loop: the final checkpoint
    when the chain adopted something, and the memory when this run recorded none. What the
    run's end says when the chain adopted nothing; nothing otherwise."""
    runner, number, start = loop.runner, loop.number, loop.start
    # Design note 162 (B162.13): the chain's end ends its experiment run: the end check for
    # the adoptions no check covered, before anything reads the configuration in effect.
    from habitat_control.shell.lab_checks import check_spec, end_check, track_reverted

    track_reverted(loop, end_check(loop))
    adopted = any(r.adopted for r in _all(loop, AgentLoopFinished))
    undone = False
    if check_spec(loop) is not None and adopted:
        undone = _in_effect(runner, start) == _origin_config(loop)
    said = ""
    if adopted and not undone:
        if runner.spec.checkpoint_final:
            _final_checkpoint(runner, number, start)
    elif undone:
        said = (
            "every adoption was reverted by a check of the processes: no final checkpoint was "
            "played, and the chain ends with the configuration it started from"
        )
    else:
        said = (
            "the chain adopted nothing: no reference and no final checkpoint were played, and "
            "it ends with the configuration it started from"
        )
        runner.progress(said)
    mine = _recorded(runner, MemoryUpdated)
    if not mine:
        memory = _refreshed(runner, loop.plan, number, start.journeys, _scenarios(runner).memory())
        _remember(runner, loop.plan, number, _latest_journeys(runner, start), memory, None)
    return said


def _origin_config(loop: _Loop) -> LabConfig:
    """The configuration the experiment started from: its first loop's start's."""
    from habitat_control.shell.lab_checks import origin

    return origin(loop).config


def _moves(loop: _Loop, previous: MemoryUpdated | None) -> None:
    """The eight moves in their fixed order, and the loop's end."""
    surveys = _observe(loop)
    _index(loop)
    asked = _diagnose(loop, surveys)
    if not_admitted(asked.error):
        _skip(loop, "diagnose", "not made: the diagnostic agent was not admitted")
        _finish(loop, previous, None, None, f"The diagnostic agent was {asked.error}.")
        _stop_chain(loop, "not_admitted", f"the diagnostic agent was {asked.error}")
        return
    chosen, left = _choose(loop, surveys)
    if chosen is None:
        _without_a_class(loop, previous, asked, left)
        return
    result = _try(loop, chosen)
    refused = next((m for m in loop.made().values() if not_admitted(m.error)), None)
    if refused is None:
        tracked = _track(loop, chosen, result)
        refused = tracked if not_admitted(tracked.error) else None
    if loop.runner.seed == loop.spec.seeds[-1]:
        # Design note 162 (B162.13): the experiment's last loop ends its experiment run; the
        # end check before the loop's end, so the end says what the check left.
        from habitat_control.shell.lab_checks import end_check, track_reverted

        track_reverted(loop, end_check(loop))
    _finish(loop, previous, chosen, result, "")
    if refused is not None:
        _stop_chain(loop, "not_admitted", f"an agent of the harness was {refused.error}")


def _without_a_class(
    loop: _Loop, previous: MemoryUpdated | None, asked: Move, left: Sequence[LeftOut]
) -> None:
    """B159.51, B159.52: a loop that chose no diagnosis ends with nothing adopted. With
    diagnoses none of which can be tried, the chain stops; with none returned, it goes on
    unless the loop before returned none either."""
    _skip(loop, "diagnose", "not made: no diagnosis was chosen")
    if left:
        _finish(
            loop, previous, None, None,
            f"No diagnosis can be tried: {left_out_words(left)}.",
        )  # fmt: skip
        _stop_chain(loop, "no_candidate", NO_CANDIDATE)
        return
    why = asked.error or "the diagnostic agent returned no diagnosis"
    _finish(loop, previous, None, None, f"No diagnosis: {why}.")
    before = next(iter(_chain(loop)), None)
    barren = before is not None and any(
        isinstance(p, MoveMade) and p.move.tool == "diagnose" and p.move.error
        for p in before[1]
    ) and not any(isinstance(p, ClassNamed) for p in before[1])  # fmt: skip
    if barren:
        _stop_chain(
            loop, "no_diagnosis",
            f"the diagnostic agent returned no diagnosis in {BARREN_LOOPS} learning loops in "
            "a row",
        )  # fmt: skip


# --- Moves 1 and 2: observe, index ---------------------------------------------------------------


def _observe(loop: _Loop) -> dict[str, SurveyRecorded]:
    """B159.61: the first loop assigns the partitions and plays or copies each agent's
    survey; a later loop reads the chain's and plays nothing."""
    runner = loop.runner
    began = runner.clock()
    surveys = _survey(runner, loop.plan, loop.number, loop.start)
    if "observe" in loop.made():
        return surveys
    played = [s for s in surveys.values() if s.source is None]
    copied = sorted({s.source for s in surveys.values() if s.source is not None})
    visits = [v for s in played for v in s.visits]
    reason = (
        "the survey: each named agent's train tasks played alone on the start's configuration"
        if played
        else f"the record holds the survey: copied from {', '.join(copied)}"
    )
    said = "; ".join(
        f"{s.agent.title()} passed {passes(s.visits)} of {len(s.visits)} tasks"
        for s in surveys.values()
    )
    _made(
        loop, "observe", began, reason, episodes=len(visits), tokens=_visit_tokens(visits),
        seconds=max([runner.clock() - began, *(s.seconds or 0.0 for s in played)]),
        skipped=not played, text=said,
    )  # fmt: skip
    return surveys


def _index(loop: _Loop) -> None:
    """Move 2: the loop's new interactions added to the index. An index that fails is said
    and the loop goes on: the agents then read what was indexed before."""
    if "index" in loop.made():
        return
    began = loop.runner.clock()
    executor = _agents(loop.runner)
    # Under the lab agent the index is stamped with the loop's experiment run (B159.95).
    found = (
        executor.index_loop(loop.number, loop.experiment_run)
        if loop.lab
        else executor.index_loop(loop.number)
    )
    _made(
        loop, "index", began, "the loop's new interactions added to the index",
        error=found.error or None,
        text=f"{found.episodes} episodes, {found.rows} interactions added",
    )  # fmt: skip


# --- Move 3: diagnose, and the choice of a diagnosis ---------------------------------------------


def _earlier(loop: _Loop) -> tuple[str, ...]:
    """The experiment's earlier results in words, oldest first: each earlier loop's class and
    what its change set came to (B159.62, B159.64)."""
    found: list[str] = []
    for _, payloads in reversed(_chain(loop)):
        named = {p.loop: p.failure_class for p in payloads if isinstance(p, ClassNamed)}
        for p in payloads:
            if isinstance(p, ResultRecorded) and p.loop in named:
                about = named[p.loop]
                found.append(
                    f'learning loop {p.loop}: {about.agent.title()}, the class "'
                    f'{about.statement}": {p.result.text}'
                )
    # Design note 166 (B166.1): what the experiment's screens of change sets read, oldest
    # first, this loop's last.
    seen = [
        *(p for _, payloads in reversed(_chain(loop)) for p in payloads
          if isinstance(p, ScreenRan)),
        *_recorded(loop.runner, ScreenRan),
    ]  # fmt: skip
    found.extend(screen_lines(seen))
    return tuple(found)


def _in_effect_words(loop: _Loop) -> str:
    """B159.112: what the diagnostic agent is told of the configuration in effect and of the
    record's cases. The record is the environment's: it holds other experiments' cases, played
    on what they adopted, and memory entries that say so. Found in the second experiment,
    whose diagnoses read the first's last loop as the configuration in effect."""
    reverted = {n for c in _all(loop, CheckPlayed) for n in c.reverted}
    adopted = sorted(
        {
            r.loop
            for r in _all(loop, ResultRecorded)
            if r.result.verdict == "adopted" and r.loop not in reverted
        }
    )
    start = f"the start of this experiment ({loop.experiment})"
    if adopted:
        start += ", with what its learning loops " + ", ".join(map(str, adopted)) + " adopted"
    return (
        f"The configuration in effect is {start}. No adoption of another experiment is in "
        "effect, whatever a memory entry or a case of that experiment says. The cases played "
        "on this experiment's start are the surveys' (case ids that begin \"survey-\") and "
        "this experiment's own; cases of other experiments were played on other "
        "configurations: read them as what a change did there, and establish a class and its "
        "cause on cases of the configuration in effect. A class's query selects the class "
        "wherever it occurs and names no run, loop, experiment or case id: the same text is "
        "counted on the held-out cases, and a class that selects none of them cannot be tried."
    )


def _pool(loop: _Loop, *, mine: bool) -> list[Counted]:
    """The diagnoses a loop may choose from: its own (with `mine`), then the earlier loops'
    that were made on the configuration now in effect, newest first (B159.62)."""
    found: list[Counted] = []
    if mine:
        found.extend(
            Counted(record=d.record, diagnosis=d.diagnosis, counts=d.counts, loop=loop.number)
            for d in _recorded(loop.runner, DiagnosisRecorded)
            if d.counts is not None and d.loop == loop.number
        )
    for _, payloads in _chain(loop):
        start = next(
            (p for p in payloads if isinstance(p, ScenariosRan) and p.purpose == "start"), None
        )
        if start is None or start.config != loop.start.config:
            continue
        found.extend(
            Counted(record=p.record, diagnosis=p.diagnosis, counts=p.counts, loop=p.loop or 1)
            for p in payloads
            if isinstance(p, DiagnosisRecorded) and p.counts is not None
        )
    return found


def _observations_words(loop: _Loop) -> str:
    """B169.10, B169.22: each agent's current observations in a sentence: its plays on the
    configuration in effect, or that they are stale and it must be observed first."""
    from habitat_control.shell.lab_evidence import current_plays

    found: list[str] = []
    for agent, plays, stale in current_plays(loop):
        name = agent.title()
        found.append(
            f"{name}'s current plays: {plays} on the configuration in effect"
            if plays
            else f"{name}'s observations are stale ({stale} plays of an earlier configuration): "
            "observe it first; a class of it is not a candidate until then"
            if stale
            else f"{name} has no observation"
        )
    return "Current observations: " + "; ".join(found) + "."


def _stale(loop: _Loop) -> tuple[str, ...]:
    from habitat_control.shell.lab_evidence import stale_agents

    return stale_agents(loop)


def _candidates(
    loop: _Loop,
    surveys: Mapping[str, SurveyRecorded],
    *,
    mine: bool,
    of: Sequence[Counted] | None = None,
) -> tuple[tuple[Candidate, ...], tuple[LeftOut, ...]]:
    """B159.51, B159.63: the pool's candidates, ranked, and the others with why. With `of`
    (B159.94: the diagnosis of a plan that is continued), those diagnoses are read in the
    pool's place, whether or not they were tried."""
    harness = loop.spec.harness
    assert harness is not None
    pool = _pool(loop, mine=mine) if of is None else list(of)
    executor = _agents(loop.runner)
    tasks: dict[str, ClassTasks] = {}
    stores = {agent: loop.plan.stores[agent] for agent in harness.agents}
    for counted in pool:
        agent = diagnosis_agent(counted.diagnosis, stores)
        if counted.record not in tasks and agent is not None:
            # A diagnosis of no named agent is left out before its tasks are read.
            found = executor.class_tasks(counted.diagnosis.class_query, stores[agent])
            tasks[counted.record] = ClassTasks() if isinstance(found, QueryRefused) else found
    tried = (
        {r.result.diagnosis: r.loop for r in reversed(_all(loop, ResultRecorded))}
        if of is None
        else {}
    )
    return candidate_diagnoses(
        pool,
        stores=stores,
        layers=_writing(loop.spec),
        surveys={agent: survey.visits for agent, survey in surveys.items()},
        tasks=tasks,
        tried=tried,
        # Design note 167 (B167.1): under the evidence protocol, by failed work on the source.
        by_source=harness.evidence is not None,
        # Design note 169: under version 2, ranked on the source snapshot, and a class of an
        # agent whose plays are all of an earlier configuration waits for an observe.
        version=harness.evidence or 1,
        stale=_stale(loop) if (harness.evidence or 1) >= 2 else (),
        # Design note 171 (B171.5, B171.6): the experiment's reverted results, so that a
        # retry needs a changed hypothesis, a new scope or replication.
        reverted=(
            reverted_work(loop, {a: s.visits for a, s in surveys.items()})
            if (harness.evidence or 1) >= 2
            else ()
        ),
    )


def tracked_lines(loop: _Loop, in_hand: Sequence[Counted]) -> tuple[str, ...]:
    """Design note 171 (B171.7, B171.8): the experiment's change sets as tracked
    interventions, and for each diagnosis in hand the ones its keys retrieve, newest first.
    The status is the newest decision's; retrieval reads keys, never words."""
    history = [
        *(p for _, payloads in reversed(_chain(loop)) for p in payloads),
        *(e.payload for e in loop.runner.store.read()),
    ]
    ledger = check_ledger(history)
    plans = {p.record: p for p in history if isinstance(p, PlanRecorded)}
    diagnoses = {d.record: d.diagnosis for d in history if isinstance(d, DiagnosisRecorded)}
    results = {
        r.result.change_set: r for r in history
        if isinstance(r, ResultRecorded) and r.result.change_set
    }  # fmt: skip
    broken: dict[int, list[str]] = {}
    for c in history:
        if isinstance(c, CheckPlayed):
            for n in c.covers:
                broken.setdefault(n, []).extend(f"{v.visit} broke" for v in c.broken)
    facts: list[InterventionFacts] = []
    for changed in (c for c in history if isinstance(c, ChangeSetRecorded)):
        plan = plans.get(changed.answers[0]) if changed.answers else None
        diagnosis = diagnoses.get(plan.answers[0]) if plan is not None and plan.answers else None
        if plan is None or diagnosis is None:
            continue
        found = results.get(changed.record)
        tools = (*hidden_tools(plan.plan), *plan.plan.needs)
        facts.append(
            InterventionFacts(
                record=changed.record, loop=changed.loop,
                keys=InterventionKeys(
                    agent=changed.change_set.agent, lever=diagnosis.lever,
                    mechanism=diagnosis.symptom.kind if diagnosis.symptom is not None else "",
                    tools=tuple(dict.fromkeys(tools)),
                ),
                predicts=plan.plan.predicts, effect=plan.plan.effect,
                result=found.result if found is not None else None,
                harms=tuple(dict.fromkeys(broken.get(changed.loop, ()))),
                minutes=round((found.result.seconds if found is not None else 0.0) / 60, 1),
                tokens=found.result.tokens if found is not None else 0,
            )
        )  # fmt: skip
    tracked = index(facts, ledger)
    lines: list[str] = []
    for c in in_hand:
        d = c.diagnosis
        agent = diagnosis_agent(d, loop.plan.stores)
        if agent is None:
            continue
        asked = InterventionKeys(
            agent=agent, lever=d.lever, mechanism=d.symptom.kind if d.symptom else ""
        )
        lines += [f"{short(c.record)}: {t.text}" for t in related(asked, tracked)]
    return tuple(dict.fromkeys(lines))


def reverted_work(
    loop: _Loop, surveys: Mapping[str, Sequence[VisitRecord]]
) -> tuple[RevertedWork, ...]:
    """Design note 171 (B171.5): each result a check or the lab agent reverted, as the retry
    rule reads it: its agent, its diagnosis's lever and symptom kind, and the failed source
    work of its class."""
    history = [
        *(p for _, payloads in reversed(_chain(loop)) for p in payloads),
        *(e.payload for e in loop.runner.store.read()),
    ]
    ledger = check_ledger(history)
    diagnoses = {d.record: d.diagnosis for d in history if isinstance(d, DiagnosisRecorded)}
    classes = {c.loop: c for c in history if isinstance(c, ClassNamed)}
    found: list[RevertedWork] = []
    for result in (r for r in history if isinstance(r, ResultRecorded)):
        named = classes.get(result.loop)
        diagnosis = diagnoses.get(result.result.diagnosis)
        if result.loop not in ledger.reverted or named is None or diagnosis is None:
            continue
        agent = named.failure_class.agent
        failed = {v.task for v in surveys.get(agent, ()) if v.outcome != "pass"}
        found.append(
            RevertedWork(
                agent=agent, lever=diagnosis.lever,
                failed_work=tuple(
                    sorted({base_task(t) for t in named.failure_class.learning if t in failed})
                ),
                mechanism=diagnosis.symptom.kind if diagnosis.symptom is not None else "",
            )
        )  # fmt: skip
    return tuple(found)


def _diagnose(loop: _Loop, surveys: Mapping[str, SurveyRecorded]) -> Move:
    """B159.62: the diagnostic agent's diagnoses, each recorded in the loop's run with its
    counts; not asked when the experiment run holds a candidate made on the configuration
    now in effect."""
    made = loop.made()
    if "diagnose" in made:
        return made["diagnose"]
    runner, harness = loop.runner, loop.spec.harness
    assert harness is not None
    began = runner.clock()
    left, _ = _candidates(loop, surveys, mine=False)
    if left:
        took = left[0].counted
        return _made(
            loop, "diagnose", began,
            f"the experiment run holds a diagnosis not tried yet, made on this configuration "
            f'in learning loop {took.loop}: "{took.diagnosis.failure_class}"',
            record=took.record, skipped=True, seconds=0.0,
        )  # fmt: skip
    return ask_diagnostic(
        loop, began, DIAGNOSE_SCOPE,
        "Where and why does the organisation's work fail, and what is the biggest lever?",
        "the organisation's failure classes, asked of the diagnostic agent",
    )  # fmt: skip


# B159.132: what the diagnostic agent is told about whom a diagnosis is of. A diagnosis that
# names none of the spec's agents is recorded and cannot be tried (`diagnosis_agent`).
ONE_AGENT = (
    "A diagnosis is of one of these agents: write its name in `agent` and its department in "
    "`department`. A class two agents share is two diagnoses, one for each: a diagnosis that "
    "names none of them is recorded and cannot be tried."
)


def ask_diagnostic(loop: _Loop, began: float, scope: str, asked: str, reason: str) -> Move:
    """B159.62: the diagnostic agent asked `asked` (control's question in the fixed order,
    the lab agent's under it, B159.91) with the agents the spec names and the experiment's
    earlier results; each diagnosis it returned recorded in the loop's run with its counts,
    and the move."""
    runner, harness = loop.runner, loop.spec.harness
    assert harness is not None
    earlier = _earlier(loop)
    seated = ", ".join(
        f"{agent.title()} at the {store_word(loop.plan.stores[agent])}" for agent in harness.agents
    )
    question = (
        f"{asked} "
        f"Return failure classes of these agents, which may be changed: {seated}. {ONE_AGENT}"
        + (
            " The experiment's earlier results: " + " | ".join(earlier)
            if earlier
            else " The experiment has no earlier result."
        )
        + " "
        + _in_effect_words(loop)
    )
    if (harness.evidence or 1) >= 2:
        # Design note 169, part 4 (B169.10, B169.22): which agents' plays are current.
        question += " " + _observations_words(loop)
    if screens(loop.spec):
        # Design note 166, part 5 (B166.31): the environment's precedents for the agents the
        # spec names, each with its state in control's words.
        from habitat_control.shell.lab_decisions import precedent_lines

        question += (
            " Precedents, newest first, each with its state (verified; provisional and why; "
            "reverted and what broke; or what it came to): "
            + " | ".join(precedent_lines(loop, harness.agents))
        )
    answer = _agents(runner).diagnose_loop(
        DiagnoseAsk(
            loop=loop.number, experiment=loop.experiment, scope=scope, question=question,
            move=loop.move, strategy=loop.part("diagnostic"),
        )
    )  # fmt: skip
    for counted in answer.diagnoses:
        runner.append(
            DiagnosisRecorded(
                record=counted.record, diagnosis=counted.diagnosis, experiment=loop.experiment,
                experiment_run=loop.experiment_run, loop=loop.number, counts=counted.counts,
                iterations=answer.use.iterations, sub_calls=answer.use.second_model_calls,
            )
        )  # fmt: skip
    error = answer.use.error
    if not answer.diagnoses and not error:
        error = "the diagnostic agent returned no diagnosis"
    refused = f"; refused: {'; '.join(answer.refused)}" if answer.refused else ""
    return _made(
        loop, "diagnose", began, reason,
        tokens=tokens_of(answer.use), error=error if not answer.diagnoses else None,
        text=f"{len(answer.diagnoses)} diagnoses recorded{refused}", uses=(answer.use,),
    )  # fmt: skip


def _choose(
    loop: _Loop, surveys: Mapping[str, SurveyRecorded]
) -> tuple[_Class | None, tuple[LeftOut, ...]]:
    """B159.63: the candidate that selects the most failed held-out cases, its class recorded
    once (`ClassNamed`, its source the diagnosis); none when no diagnosis can be tried, with
    why each cannot."""
    runner, number = loop.runner, loop.number
    harness = loop.spec.harness
    assert harness is not None
    recorded = [c for c in _recorded(runner, ClassNamed) if c.loop == number]
    if recorded:
        named = recorded[-1]
        counted = next(c for c in _pool(loop, mine=True) if c.record == named.diagnosis)
        return _Class(named, counted, surveys[named.failure_class.agent]), ()
    candidates, left = _candidates(loop, surveys, mine=True)
    if not candidates:
        record_candidates(loop, surveys, None)
        return None, left
    return name_class(loop, surveys, candidates[0]), left


def record_candidates(
    loop: _Loop, surveys: Mapping[str, SurveyRecorded], chosen: str | None
) -> None:
    """Design note 168 (B168.17): the diagnoses the loop chose from, recorded once a loop,
    before its class: each candidate with its place, each left out with why."""
    runner, number = loop.runner, loop.number
    if any(c.loop == number for c in _recorded(runner, CandidatesRanked)):
        return
    harness = loop.spec.harness
    assert harness is not None
    ranked, left = _candidates(loop, surveys, mine=True)
    # Design note 169 (B169.20): under version 2 the ranking's factors and lines with it.
    source = (
        source_ranked(ranked, {agent: s.visits for agent, s in surveys.items()})[2]
        if (harness.evidence or 1) >= 2
        else None
    )
    runner.append(
        candidates_ranked(
            number, loop.experiment_run, ranked, left, chosen=chosen,
            by_source=harness.evidence is not None, protocol=harness.evidence, source=source,
        )
    )  # fmt: skip


def name_class(loop: _Loop, surveys: Mapping[str, SurveyRecorded], top: Candidate) -> _Class:
    """B159.63: a candidate's class recorded (`ClassNamed`, its source the diagnosis): its
    learning tasks, its held-out tasks drawn by the seed and the loop, and their replays."""
    runner, number = loop.runner, loop.number
    harness = loop.spec.harness
    assert harness is not None
    diagnosis = top.counted.diagnosis
    seed = loop.spec.seeds[0]
    held = held_out_draw(top.held_out, harness.held_out.tasks, seed, number)
    found = FailureClass(
        agent=top.agent, store=top.store, statement=diagnosis.failure_class, kind="diagnosis",
        tasks=(*top.learning, *held), learning=top.learning, held_out=held,
        replays=replays_a_side(len(held), harness.held_out.replays, harness.held_out.pairs),
        layer=top.layer,
        reason=f"the diagnosis {short(top.counted.record)} names {LEVER_WORDS[diagnosis.lever]} "
        f"as its lever: {diagnosis.reason}",
        source="diagnosis",
    )  # fmt: skip
    record_candidates(loop, surveys, top.counted.record)
    named = ClassNamed(loop=number, failure_class=found, diagnosis=top.counted.record)
    runner.append(named)
    runner.progress(
        f'learning loop {number}: {top.agent.title()}, the class "{found.statement}" (diagnosis '
        f"{short(top.counted.record)}, {top.counted.counts.text}); {len(found.learning)} "
        f"learning tasks, {len(held)} held out, {found.replays} replays a side"
    )
    return _Class(named, top.counted, surveys[top.agent])


# --- Moves 4 to 7: plan, implement, trial, run_loop ----------------------------------------------


def _class_ask(loop: _Loop, chosen: _Class) -> ClassAsk:
    earlier = _earlier(loop)
    if screens(loop.spec):
        # Design note 166, part 5 (B166.31, B166.32): the precedents of the diagnosis's
        # agent with their state, and what the agent does right.
        from habitat_control.shell.lab_decisions import class_lines

        earlier = (*earlier, *class_lines(loop, chosen))
    return ClassAsk(
        loop=loop.number, experiment=loop.experiment, agent=chosen.agent, store=chosen.store,
        record=chosen.counted.record, diagnosis=chosen.counted.diagnosis,
        counts=chosen.counted.counts, config=loop.start.config,
        learning=chosen.visits(chosen.found.learning), earlier=earlier,
        move=loop.move, strategy=loop.part("performance"),
    )  # fmt: skip


def _result_of(loop: _Loop) -> ResultRecorded | None:
    return next((r for r in _recorded(loop.runner, ResultRecorded) if r.loop == loop.number), None)


def _record_result(
    loop: _Loop,
    chosen: _Class,
    verdict: ResultVerdict,
    text: str,
    *,
    plan: str | None = None,
    change_set: str | None = None,
    more: Mapping[str, object] | None = None,
    tokens: int = 0,
) -> ResultRecorded:
    """B159.68: the loop's result, recorded once. B159.108: its seconds are the loop's
    working time by its clock up to here, not a sum of what its moves measured."""
    recorded = _result_of(loop)
    if recorded is not None:
        return recorded
    clock = clock_of(loop.runner.store.read())
    if not loop.lab:
        # Design note 166: in the fixed order a screen is no move, so its tokens are added
        # here; under the lab agent they are its move's.
        tokens += sum(s.tokens for s in _recorded(loop.runner, ScreenRan) if s.change_set)
    result = LoopResult.model_validate(
        {
            "diagnosis": chosen.counted.record, "plan": plan, "change_set": change_set,
            "verdict": verdict, "text": text,
            "seconds": round(clock.work_seconds, 3) if clock is not None else 0.0,
            "tokens": loop.tokens() + tokens, **(more or {}),
        }
    )  # fmt: skip
    event = ResultRecorded(
        record=record_id(result), loop=loop.number, experiment=loop.experiment,
        experiment_run=loop.experiment_run, result=result,
    )  # fmt: skip
    loop.runner.append(event)
    return event


def _try(loop: _Loop, chosen: _Class) -> ResultRecorded:
    """Moves 4 to 7 for the chosen diagnosis: each ends the loop with a result when it does
    not lead on, the moves after it recorded as skipped."""
    planned = _plan(loop, chosen)
    if isinstance(planned, ResultRecorded):
        return planned
    changed = _implement(loop, chosen, planned)
    if isinstance(changed, ResultRecorded):
        return changed
    if screens(loop.spec):
        # Design note 166 (B166.6): in the fixed order a change set is screened before its
        # trial, and one whose screen fixes nothing or breaks a guard point is not tried.
        refused = _screen(loop, chosen, planned, changed)
        if refused is not None:
            return refused
    trial = _trial(loop, chosen, planned, changed)
    if isinstance(trial, ResultRecorded):
        return trial
    return _run_loop(loop, chosen, planned, changed, trial)


def _agent_failed(
    loop: _Loop, chosen: _Class, tool: MoveTool, error: str, plan: str | None = None
) -> ResultRecorded:
    """B159.58, and an agent that returned an error: the loop ends with a result that says
    so, the moves before `track` skipped."""
    refused = not_admitted(error)
    who = "the performance agent"
    _skip(
        loop, tool,
        f"not made: {who} was not admitted" if refused else f"not made: {who} returned no "
        f"{'plan' if tool == 'plan' else 'change set'}",
        but=() if refused else ("track",),
    )  # fmt: skip
    return _record_result(
        loop, chosen, "not_admitted" if refused else "nothing_proposed",
        f"{who} was {error}" if refused else f"{who} returned nothing at {tool}: {error}",
        plan=plan,
    )  # fmt: skip


def play_ahead_for(loop: _Loop, chosen: _Class) -> None:
    """Design note 165 (B165.1, B165.4): under `harness.ahead`, the replays of the loop's
    start configuration that the chosen diagnosis's trial and gate will read, started once:
    the trial's tasks at the spec's size, the class's held-out tasks, and the agent's pinned
    set when the run holds one. Nothing without `ahead` (B165.6)."""
    harness = loop.spec.harness
    if harness is None or not harness.ahead:
        return
    runner, current = loop.runner, loop.start.config
    failed = [v.task for v in chosen.visits(chosen.found.learning) if v.outcome != "pass"]
    tasks = trial_draw(failed, harness.trial.tasks, loop.spec.seeds[0], loop.number)
    sets = (
        ("trial", chosen.visits(tasks), harness.trial.plays),
        ("held-out", chosen.visits(chosen.found.held_out), chosen.found.replays),
        ("pinned", chosen.visits(_pinned_of(runner, chosen.agent)), harness.pinned.replays),
    )
    of = chosen.counted.record.removeprefix("sha256:")[:12]
    started = [
        f"{len(visits)} {name} tasks {replays} times"
        for name, visits, replays in sets
        if play_ahead(
            runner.ahead, _scenarios(runner), current, class_targets(visits), replays,
            f"ahead-{name}-{loop.number}-{of}",
        )
    ]  # fmt: skip
    if started:
        runner.progress(
            f"learning loop {loop.number}: the arm without the change, played ahead: "
            + ", ".join(started)
        )


def _plan(loop: _Loop, chosen: _Class) -> PlanRecorded | ResultRecorded:
    """B159.64, B159.53: the performance agent's plan, recorded; "not supported" ends the
    loop with that verdict, and no change set is asked for."""
    recorded, move = planned_for(loop, chosen)
    if recorded is None:
        return _agent_failed(loop, chosen, "plan", move.error or "no plan")
    if not recorded.plan.supported:
        _skip(loop, "plan", "not made: the plan answers that the diagnosis is not supported",
              but=("track",))  # fmt: skip
        return _record_result(
            loop, chosen, "not_supported",
            f"not supported by the data: {recorded.plan.evidence}", plan=recorded.record,
        )  # fmt: skip
    return recorded


def planned_for(loop: _Loop, chosen: _Class) -> tuple[PlanRecorded | None, Move]:
    """B159.64: the performance agent's plan for the class's diagnosis, asked for unless the
    loop recorded one, and the move; no plan when the agent returned none (the move holds
    its error)."""
    runner, number = loop.runner, loop.number
    play_ahead_for(loop, chosen)
    recorded = next(
        (
            p for p in _recorded(runner, PlanRecorded)
            if p.loop == number and p.answers == (chosen.counted.record,)
        ),
        None,
    )  # fmt: skip
    move = loop.made().get("plan")
    if move is None:
        began = runner.clock()
        tokens = 0
        uses: tuple[AgentUse, ...] = ()
        error: str | None = None
        if recorded is None:
            answer = _agents(runner).plan_change(_class_ask(loop, chosen))
            tokens, uses = tokens_of(answer), (answer,)
            harness = loop.spec.harness
            refused = (
                plan_problem(answer.plan)
                if answer.plan is not None and harness is not None
                and (harness.evidence or 1) >= 2
                else None
            )  # fmt: skip
            if answer.plan is None:
                error = answer.error or "the performance agent returned no plan"
            elif refused is not None:
                # Design note 171 (B171.3): a plan that hides a tool without the work that
                # requires it and a test that it is preserved is not recorded.
                error = f"the plan is refused: {refused}"
            else:
                recorded = PlanRecorded(
                    record=record_id(answer.plan), loop=number, experiment=loop.experiment,
                    experiment_run=loop.experiment_run, plan=answer.plan,
                    answers=(chosen.counted.record,),
                )  # fmt: skip
                runner.append(recorded)
        said = ""
        if recorded is not None:
            found = recorded.plan
            said = (
                "; ".join(f"{LEVER_WORDS[c.lever]}: {c.change}" for c in found.changes)
                if found.supported
                else f"not supported: {found.evidence}"
            )
        move = _made(
            loop, "plan", began, record=recorded.record if recorded else None, tokens=tokens,
            error=error, text=said, uses=uses,
        )  # fmt: skip
    return recorded, move


def _step_of(loop: _Loop, chosen: _Class) -> int:
    """The step a loop's change set is registered and measured under: the one its proposals
    recorded, else the next."""
    runner = loop.runner
    mine = [p for p in _recorded(runner, AttemptProposed) if p.layer == chosen.layer]
    return mine[-1].step if mine else len(runner.state().steps)


def _implement(
    loop: _Loop, chosen: _Class, planned: PlanRecorded
) -> ChangeSetRecorded | ResultRecorded:
    """B159.65, B159.54: the performance agent's change set, checked by control, its
    candidate registered and recorded (`ChangeSetRecorded`, and `AttemptProposed` with the
    candidate). A change set refused at its checks is asked for once more with the reason; a
    second refusal ends the loop."""
    recorded, move = changed_for(loop, chosen, planned)
    if recorded is not None:
        return recorded
    if move.error:
        return _agent_failed(loop, chosen, "implement", move.error, planned.record)
    return _refused_at_checks(loop, chosen, planned, move.text)


def changed_for(
    loop: _Loop,
    chosen: _Class,
    planned: PlanRecorded | None,
    like: tuple[str, ...] = (),
) -> tuple[ChangeSetRecorded | None, Move]:
    """B159.65, B159.54: the change set this `implement` returns, and the move. No change
    set when the agent returned none (the move holds its error) or when control refused two
    in a row at its checks (the move's text says why). From a diagnosis directly (B159.93,
    no plan) the performance agent starts from the lines `like`.

    What the move recorded before the run stopped is read first: the change set it recorded,
    and the refusals of its asks."""
    runner, number = loop.runner, loop.number
    agent, layer = chosen.agent, chosen.layer
    answers = (planned.record if planned is not None else chosen.counted.record,)
    # Design note 165: a change set asked for with no plan before it starts the arms too.
    play_ahead_for(loop, chosen)
    move = loop.made().get("implement")
    if move is not None:
        found = next(
            (c for c in _recorded(runner, ChangeSetRecorded) if c.record == move.record), None
        )
        return found, move
    harness = loop.spec.harness
    if planned is not None and harness is not None and (harness.evidence or 1) >= 2:
        # Design note 171 (B171.2, B171.4): a recommendation or a capability request
        # changes nothing the lab can play: no change set is asked for.
        unplayed = unplayable(planned.plan, _agents(runner).agent_tools(agent, chosen.store))
        if unplayed:
            return None, _made(loop, "implement", runner.clock(), error=unplayed, text=unplayed)
    # What this move recorded so far: everything after the loop's last `implement`.
    since = loop.after("implement")
    recorded = next(
        (
            c for c in since
            if isinstance(c, ChangeSetRecorded) and c.loop == number and c.answers == answers
        ),
        None,
    )  # fmt: skip
    began = runner.clock()
    index = _step_of(loop, chosen)
    tokens = 0
    uses: list[AgentUse] = []
    why = ""
    if recorded is None:
        refusals = [
            p for p in since
            if isinstance(p, AttemptProposed)
            and p.step == index and p.layer == layer and p.candidate is None
        ]  # fmt: skip
        why = refusals[-1].refused if refusals else ""
        if not refusals:
            runner.append(
                LabStepStarted(
                    step=index, layer=layer, items=0, attempt=1, of=CHANGE_SET_ASKS, agent=agent,
                    label="the performance agent writes a change set",
                )
            )  # fmt: skip
        learning = chosen.visits(chosen.found.learning)
        texts, allowed = _scenarios(runner).leak_texts(learning)
        leaks = specifics(texts, allowed)
        parent = loop.start.config.of_agent(agent)
        for attempt in range(len(refusals) + 1, CHANGE_SET_ASKS + 1):
            done = _agents(runner).implement_change(
                ChangeAsk(
                    of=_class_ask(loop, chosen),
                    plan=planned.plan if planned is not None else None,
                    plan_record=planned.record if planned is not None else None,
                    step=index, attempt=attempt, refused=why, like=like,
                )
            )  # fmt: skip
            tokens += tokens_of(done.use)
            uses.append(done.use)
            if done.use.error and not done.changes:
                return None, _made(
                    loop, "implement", began, tokens=tokens, error=done.use.error, uses=uses
                )
            problems = change_set_problems(
                agent=agent, changed_agent=done.agent, changes=done.changes,
                surfaces=_surfaces(loop.spec), leaks=leaks, refused=done.refused,
            )  # fmt: skip
            if not problems and done.candidate is None:
                problems = ("its candidate was not registered",)
            surface: ChangeSurface = done.changes[0].surface if done.changes else "playbook"
            lines = change_lines(done.changes)
            if problems:
                why = "; ".join(problems)
                runner.append(
                    AttemptProposed(
                        step=index, layer=layer, attempt=attempt, surface=surface, analysis=None,
                        parent=parent, candidate=None, refused=why, lines=lines,
                        tokens=tokens_of(done.use),
                    )
                )  # fmt: skip
                runner.progress(f"learning loop {number}: the change set is refused: {why}")
                continue
            assert done.candidate is not None
            change_set = ChangeSetRecord(
                agent=agent, plan=planned.record if planned is not None else None,
                changes=done.changes, summary=done.summary,
            )  # fmt: skip
            recorded = ChangeSetRecorded(
                record=record_id(change_set), loop=number, experiment=loop.experiment,
                experiment_run=loop.experiment_run, change_set=change_set, candidate=done.candidate,
                answers=answers,
            )  # fmt: skip
            runner.append(recorded)
            runner.append(
                AttemptProposed(
                    step=index, layer=layer, attempt=attempt, surface=surface, analysis=None,
                    parent=parent, candidate=done.candidate, lines=lines,
                    tokens=tokens_of(done.use), spend=SpendTotal(), episodes=0,
                )
            )  # fmt: skip
            break
    if recorded is None:
        said = f"refused at its checks: {why}"
        return None, _made(loop, "implement", began, tokens=tokens, text=said, uses=uses)
    surfaces = ", ".join(c.surface for c in recorded.change_set.changes)
    return recorded, _made(
        loop, "implement", began, record=recorded.record, tokens=tokens,
        text=f"a change set on {surfaces}: {_clipped(recorded.change_set.summary)}", uses=uses,
    )  # fmt: skip


def _refused_at_checks(
    loop: _Loop, chosen: _Class, planned: PlanRecorded, said: str
) -> ResultRecorded:
    """B159.54: a second refusal ends the loop: nothing is played."""
    _skip(loop, "implement", "not made: the change set was refused at its checks", but=("track",))
    return _record_result(loop, chosen, "refused_at_checks", said, plan=planned.record)


def _candidate(loop: _Loop, chosen: _Class, changed: ChangeSetRecorded) -> LabConfig:
    """The loop's configuration with the change set: the agent's candidate pieces in place of
    its own, as a step's measurement builds it."""
    current = loop.start.config
    pieces = current.pieces(chosen.agent)
    found = changed.candidate
    return current.with_pieces(
        chosen.agent,
        AgentPieces(
            context=found.context, harness=found.harness, option=pieces.option,
            curriculum=found.curriculum or pieces.curriculum,
        ),
    )  # fmt: skip


def screened_for(
    loop: _Loop, chosen: _Class, changed: ChangeSetRecorded, asks: int, guard: int
) -> ScreenRan:
    """Design note 166 (B166.1): the change set's screen at recorded decisions, made unless
    the loop recorded it: `asks` asks a point of the changed agent, at most `guard` guard
    points. Under the lab agent it is the move `screen`, recorded with the reading; in the
    fixed order it is no move, and the clock reads its stage from its record (B166.13)."""
    runner, harness = loop.runner, loop.spec.harness
    assert harness is not None
    assert harness.screen is not None
    began = runner.clock()
    recorded = screen_of(runner, changed.record)
    if recorded is None:
        recorded = change_screen(
            runner,
            ScreenOf(
                loop=loop.number, step=_step_of(loop, chosen), agent=chosen.agent,
                store=chosen.store, current=loop.start.config,
                candidate=_candidate(loop, chosen, changed), changed=changed,
                learning=chosen.visits(chosen.found.learning),
                held_out=chosen.found.held_out, survey=chosen.survey.visits,
                start=loop.start, asks=asks, guard=guard, margin=harness.screen.margin,
                again=(harness.evidence or 1) >= 2,
            ),
        )  # fmt: skip
        runner.append(recorded)
    assert recorded.reading is not None
    said = recorded.reading.text
    if recorded.itself is not None:
        # Design note 169 (B169.26): the start against itself, beside the change's reading;
        # note 174 (B174.4): and what a screen that fixes nothing did not ask at.
        said += "; " + itself_words(
            recorded.itself, recorded.ambiguous, fixes=recorded.reading.fixes
        )
    runner.progress(f"learning loop {loop.number}: the screen: {said}")
    if loop.lab and "screen" not in loop.made():
        _made(
            loop, "screen", began, tokens=recorded.tokens, text=said, record=changed.record
        )  # fmt: skip
    return recorded


def _screen(
    loop: _Loop, chosen: _Class, planned: PlanRecorded, changed: ChangeSetRecorded
) -> ResultRecorded | None:
    """B166.4, B166.5: the fixed order's screen of a change set, with the spec's sizes. One
    that fixes no failure point or breaks a guard point ends the loop as a refused trial
    does: no episode is played for the change set. None when the trial follows."""
    harness = loop.spec.harness
    assert harness is not None
    assert harness.screen is not None
    seen = screened_for(loop, chosen, changed, harness.screen.asks, harness.screen.guard)
    assert seen.reading is not None
    why = screen_refusal(seen.reading)
    if why is None:
        return None
    _skip(loop, "implement", f"not made: {why}", but=("track",))
    return _record_result(
        loop, chosen, "refused_at_screen", seen.reading.text, plan=planned.record,
        change_set=changed.record,
    )  # fmt: skip


def screen_lines(screens: Sequence[ScreenRan]) -> tuple[str, ...]:
    """B166.1: what the screens of change sets read, in words, for the performance agent's
    next ask: each reading, then its points that broke, ask again or were not fixed."""
    found: list[str] = []
    for seen in screens:
        if seen.reading is None or seen.change_set is None:
            continue
        found.append(
            f"learning loop {seen.loop}: the change set {short(seen.change_set)}, "
            f"{seen.reading.text}"
        )
        found.extend(
            f"  {line}"
            for point, line in zip(seen.reading.points, reading_lines(seen.reading), strict=True)
            if point.state in ("break", "asks_again", "not_fixed")
        )
    return tuple(found)


def _trial(
    loop: _Loop, chosen: _Class, planned: PlanRecorded, changed: ChangeSetRecorded
) -> VisitsReplayed | ResultRecorded:
    """B159.67, B159.55: at most `trial.tasks` failed learning tasks of the class, each
    played `trial.plays` times with the change set and without, all at once, paired by seed.
    A change set that passed no more plays than the arm without it ends the loop: its
    held-out tasks are not played."""
    harness = loop.spec.harness
    assert harness is not None
    recorded, favoured, said = tried_for(
        loop, chosen, changed, within(planned.plan.trial_tasks, harness.trial.tasks),
        within(planned.plan.trial_plays, harness.trial.plays),
    )  # fmt: skip
    if favoured:
        return recorded
    _skip(loop, "trial", "not made: the trial did not favour the change set", but=("track",))
    return _record_result(
        loop, chosen, "refused_at_trial", said, plan=planned.record, change_set=changed.record,
        more=_arms("trial", recorded),
    )  # fmt: skip


def tried_for(
    loop: _Loop, chosen: _Class, changed: ChangeSetRecorded, most: int, plays: int
) -> tuple[VisitsReplayed, bool, str]:
    """B159.67: the change set's trial, played unless the loop recorded it, and its move: at
    most `most` failed learning tasks of the class, each `plays` times a side. With whether
    it favoured the change set, and its verdict's words."""
    runner = loop.runner
    index = _step_of(loop, chosen)
    current = loop.start.config
    candidate = _candidate(loop, chosen, changed)
    recorded = next(
        (
            r for r in _recorded(runner, VisitsReplayed)
            if r.purpose == "trial" and r.step == index and r.candidate == candidate
        ),
        None,
    )  # fmt: skip
    began = runner.clock()
    if recorded is None:
        failed = [
            v.task for v in chosen.visits(chosen.found.learning) if v.outcome != "pass"
        ]  # fmt: skip
        tasks = trial_draw(failed, most, loop.spec.seeds[0], loop.number)
        targets = class_targets(chosen.visits(tasks))
        runner.progress(
            f"learning loop {loop.number}: the trial, {len(targets)} failed learning tasks "
            f"{plays} times a side, at once"
        )
        # Design note 165 (B165.2): the arm without the change is read when it was played
        # ahead for these tasks and plays; else both arms are played here.
        # Design note 166, part 2 (B166.10): under `harness.screen` it is read from the
        # record when the record holds it.
        with_change, without, read_from = replay_arms(
            runner, candidate, current, targets, plays,
            f"trial-{index}-{candidate_digest(candidate)}",
        )  # fmt: skip
        _, said = trial_verdict(_flat(with_change), _flat(without))
        # A trial gates the held-out replays and never an adoption: its record says so.
        verdict = replay_verdict(
            _flat(with_change), _flat(without), "quality",
            margin=loop.spec.policy.efficiency.min_saving,
        ).model_copy(update={"adopted": False, "text": said})  # fmt: skip
        recorded = VisitsReplayed(
            step=index, layer=chosen.layer, agent=chosen.agent, candidate=candidate,
            targets=targets, changed=with_change, unchanged=without, verdict=verdict,
            purpose="trial", unchanged_from=read_from,
        )  # fmt: skip
        runner.append(recorded)
    with_change, without = _flat(recorded.changed), _flat(recorded.unchanged)
    favoured, said = trial_verdict(with_change, without)
    if "trial" not in loop.made():
        _made(
            loop, "trial", began, episodes=len(with_change) + len(without),
            tokens=_visit_tokens([*with_change, *without]), text=said,
            record=changed.record if loop.lab else None,
        )  # fmt: skip
    return recorded, favoured, said


def audited_for(loop: _Loop, chosen: _Class, changed: ChangeSetRecorded) -> VisitsReplayed:
    """Design note 169, part 7 (B169.27): the audit of a change set refused after a bad
    screen: its trial's draw of the class's failed learning tasks played with and without it,
    recorded as a replay of the purpose `audit`, unless the loop recorded it. It is no move,
    and it decides nothing."""
    runner, harness = loop.runner, loop.spec.harness
    assert harness is not None
    index = _step_of(loop, chosen)
    candidate = _candidate(loop, chosen, changed)
    recorded = next(
        (
            r for r in _recorded(runner, VisitsReplayed)
            if r.purpose == "audit" and r.step == index and r.candidate == candidate
        ),
        None,
    )  # fmt: skip
    if recorded is not None:
        return recorded
    failed = [v.task for v in chosen.visits(chosen.found.learning) if v.outcome != "pass"]
    tasks = trial_draw(failed, harness.trial.tasks, loop.spec.seeds[0], loop.number)
    targets = class_targets(chosen.visits(tasks))
    runner.progress(
        f"learning loop {loop.number}: the audit of the refused change set "
        f"{short(changed.record)}, {len(targets)} failed learning tasks {harness.trial.plays} "
        "times a side; it decides nothing"
    )
    with_change, without = _scenarios(runner).replay_visits(
        [candidate, loop.start.config], targets, harness.trial.plays,
        f"audit-{index}-{candidate_digest(candidate)}",
    )  # fmt: skip
    _, said = trial_verdict(_flat(with_change), _flat(without))
    recorded = VisitsReplayed(
        step=index, layer=chosen.layer, agent=chosen.agent, candidate=candidate,
        targets=targets, changed=with_change, unchanged=without,
        verdict=replay_verdict(
            _flat(with_change), _flat(without), "quality",
            margin=loop.spec.policy.efficiency.min_saving,
        ).model_copy(update={"adopted": False, "text": said}),
        purpose="audit",
    )  # fmt: skip
    runner.append(recorded)
    return recorded


def _arms(name: str, record: VisitsReplayed | None) -> dict[str, object]:
    """Both arms' plays passed of plays played, as a result keeps them."""
    if record is None:
        return {}
    with_change, without = _flat(record.changed), _flat(record.unchanged)
    return {
        f"{name}_with": ArmCount(passed=passes(with_change), played=len(with_change)),
        f"{name}_without": ArmCount(passed=passes(without), played=len(without)),
    }


def _adoption_plays(loop: _Loop, config: LabConfig) -> list[ProcessesPlayed]:
    """B159.69: when a loop adopts, the reference's missing plays (the record holding none)
    are played at once with the run after the adoption. The run after's plays, in the order
    of its works; none when the run after is recorded."""
    runner, number, start = loop.runner, loop.number, loop.start
    wants = bool(runner.spec.reference_plays)
    if any(r.purpose == "after" for r in _recorded(runner, ScenariosRan)):
        if wants:
            _reference(runner, number, start)
        return []
    reference = reference_works(runner, start) if wants else None
    after = _after_works(runner, "after", number)
    jobs = [
        *((start.config, work) for work in reference or ()),
        *((config, work) for work in after),
    ]
    if reference:
        runner.progress(
            f"learning loop {number}: its first adoption: the reference, {len(reference)} more "
            "plays of its start, at once with the run after the adoption"
        )
    executor = _scenarios(runner)

    def play(job: tuple[LabConfig, str]) -> ProcessesPlayed:
        return executor.processes(job[0], SCENARIOS, job[1])

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        played = list(pool.map(play, jobs))
    if reference is not None:
        record_reference(runner, start, played[: len(reference)])
    return played[len(reference or ()) :]


def _run_loop(
    loop: _Loop,
    chosen: _Class,
    planned: PlanRecorded | None,
    changed: ChangeSetRecorded,
    trial: VisitsReplayed | None,
) -> ResultRecorded:
    """B159.68, B159.69: the agent's pinned set read or played; the held-out tasks and the
    pinned tasks replayed and judged by the gate on the quality route (a change set has no
    screen, as a copied change has none); on an adoption the reference, the run after it and
    its check; the result recorded."""
    runner, number, start = loop.runner, loop.number, loop.start
    harness = loop.spec.harness
    assert harness is not None
    agent, store, layer = chosen.agent, chosen.store, chosen.layer
    began = runner.clock()
    index = _step_of(loop, chosen)
    current = start.config
    candidate = _candidate(loop, chosen, changed)
    done = _done(runner, agent, layer)
    if not done:
        _pinned(runner, loop.plan, number, start, agents=(agent,))
        held = HeldOut(
            targets=class_targets(chosen.visits(chosen.found.held_out)),
            replays=chosen.found.replays, canaries=(), canary_replays=0,
            pinned=class_targets(chosen.visits(_pinned_of(runner, agent))),
            pinned_replays=harness.pinned.replays, margin=harness.pinned.margin,
        )  # fmt: skip
        proposed = next(
            p for p in reversed(_recorded(runner, AttemptProposed))
            if p.step == index and p.candidate == changed.candidate
        )  # fmt: skip
        _measure(
            runner, index, layer, agent, current, (), held, began,
            f"learning loop {number}",
            Proposal(
                attempt=proposed.attempt,
                label=f"the change set {short(changed.record)}: "
                f"{_clipped(changed.change_set.summary) or 'no summary'}",
                round=None, spend=SpendTotal(), episodes=0, number=1, written=1,
                candidate=changed.candidate, verdict=None, positive=True,
            ),
        )  # fmt: skip
        done = _done(runner, agent, layer)
    step = done[-1]
    winner = next((s for s in done if s.outcome in PROMOTED and s.candidate is not None), None)
    withdrawn: tuple[int, ...] = ()
    checked: LoopChecked | None = None
    if winner is not None and winner.candidate is not None and harness.check is None:
        adopted = [winner]
        scoped = _scenarios(runner).for_agent(agent, store)
        given = _adoption_plays(loop, winner.candidate)
        _, withdrawn = _after(
            runner, loop.plan, scoped, agent, start, winner.candidate, adopted, number, given
        )
        ended = [r for r in _recorded(runner, ScenariosRan) if r.purpose in ("after", "repeat")]
        if ended:
            _plays(runner, number, ended[-1].purpose, ended[-1].config,
                   f"processes-{ended[-1].purpose}-{number}")  # fmt: skip
        checked = _check(runner, number, start, adopted)
    replays = {
        r.purpose: r for r in _recorded(runner, VisitsReplayed)
        if r.step == index and r.candidate == candidate
    }  # fmt: skip
    held_out, pinned = replays.get("held_out"), replays.get("pinned")
    # The gate's words: the step's second reason, after the change's label.
    said = next(iter(step.reasons[1:2] or step.reasons[:1]), step.label or "")
    verdict: ResultVerdict = "refused"
    gain = 0.0
    # Design note 162 (B162.5, B162.10, B162.11): under `harness.check` no run of the
    # processes follows an adoption; the early signals are read from the gate's replays, and
    # one that fired calls for the check at once.
    early: dict[str, object] = {}
    played: CheckPlayed | None = None
    if harness.check is not None and held_out is not None:
        from habitat_control.shell.lab_checks import early_check, stacked

        seen: dict[str, object] = {
            **_arms("pinned", pinned), "lost": held_out.verdict.losses,
            "handed_with": held_out.verdict.to_person_with or 0,
            "handed_without": held_out.verdict.to_person_without or 0,
        }  # fmt: skip
        signals = early_signals(
            LoopResult.model_validate({"diagnosis": "", "verdict": "adopted", "text": "", **seen}),
            harness.check.early, stacked=stacked(loop, agent),
        )  # fmt: skip
        early = {
            "handed_with": seen["handed_with"], "handed_without": seen["handed_without"],
            "signals": signals,
        }  # fmt: skip
        if winner is not None and winner.candidate is not None:
            if fired(signals):
                played = early_check(loop, winner.candidate, signals)
                if played.broken and not _recorded(runner, LoopChecked):
                    # B157.15: the loop is reverted, as a run after it would have reverted it.
                    runner.append(
                        LoopChecked(
                            loop=number,
                            verdicts=played.verdicts,
                            broken=played.broken,
                            reverted=(winner.step,),
                        )
                    )
            # B162.22: an early check that could read no visit leaves the gain provisional.
            early["provisional"] = played is None or (
                not played.broken and number not in played.checked
            )
    if winner is not None and played is not None:
        if played.broken:
            verdict = "reverted"
            said += f"; reverted by an early check, against the reference: {played.text}"
        else:
            said += f"; an early check of the processes: {played.text}"
    if winner is not None and not (played is not None and played.broken):
        broke = checked is not None and bool(checked.reverted)
        if broke or winner.step in withdrawn:
            verdict = "reverted"
            said += (
                f"; reverted, against the start: {_broken_words(checked.broken)}"
                if broke and checked is not None
                else "; withdrawn after a settled break"
            )
        else:
            verdict = "adopted"
            arms = _arms("held", held_out)
            if arms:
                with_change, without = arms["held_with"], arms["held_without"]
                assert isinstance(with_change, ArmCount)
                assert isinstance(without, ArmCount)
                gain = gain_points(
                    (with_change.passed, with_change.played), (without.passed, without.played)
                )
    more: dict[str, object] = {
        **_arms("trial", trial), **_arms("held", held_out), **_arms("pinned", pinned),
        "gain_points": gain, **early,
    }  # fmt: skip
    if held_out is not None:
        more |= {
            "won": held_out.verdict.wins, "lost": held_out.verdict.losses,
            "p": held_out.verdict.p,
            # Design note 166, part 3 (B166.12): the tasks, where the replays were read by task.
            "tasks_won": held_out.verdict.tasks_won, "tasks_lost": held_out.verdict.tasks_lost,
            "tasks_tied": held_out.verdict.tasks_tied,
        }  # fmt: skip
    if screens(loop.spec):
        # Design note 166, part 4 (B166.27): in the fixed order control's rule decides, and
        # the result names it and holds its line.
        gate = step.reasons[1] if len(step.reasons) > 1 else said
        why = gate.rpartition(": ")[0] if winner is None else ""
        more |= {
            "decided_by": "rule", "rule_adopts": winner is not None,
            "rule": rule_line(winner is not None, why),
        }  # fmt: skip
    measured = [
        *(v for r in (held_out, pinned) if r is not None for v in _flat(r.changed)),
        *(v for r in (held_out, pinned) if r is not None for v in _flat(r.unchanged)),
    ]
    after = [
        v for r in _recorded(runner, ScenariosRan) if r.purpose in ("after", "repeat")
        for j in r.journeys for v in j.visits
    ]  # fmt: skip
    if played is not None:
        after.extend(v for play in played.plays for j in play for v in j.visits)
    tokens = _visit_tokens([*measured, *after])
    result = _record_result(
        loop, chosen, verdict, said, plan=planned.record if planned is not None else None,
        change_set=changed.record, more=more, tokens=tokens,
    )  # fmt: skip
    if "run_loop" not in loop.made():
        _made(
            loop, "run_loop", began, record=result.record, episodes=len(measured) + len(after),
            tokens=tokens, text=f"{verdict.replace('_', ' ')}: {said}",
        )  # fmt: skip
    return result


# --- Move 8: track, and the loop's end -----------------------------------------------------------


def clock_of(log: Log) -> LoopClock | None:
    """Design note 159, "The clock of a loop": a loop's clock, read from its run's log up to
    its last event; none for a run that recorded nothing."""
    return loop_clock(ticks(log))


def clocked(
    log: Log, ledger: CheckLedger | None = None
) -> tuple[LoopClock | None, list[Move], LoopResult | None]:
    """What a rate reads of one loop's run (B159.107): its clock, its moves and its result.
    Design note 162 §6: with a `ledger`, the result as the experiment's checks leave it:
    reverted and without gain when one withdrew it, checked when one covered it."""
    found = next((e.payload for e in log if isinstance(e.payload, ResultRecorded)), None)
    result = found.result if found is not None else None
    if ledger is not None and found is not None:
        result = ledger.settled(found.loop, result)
    return (
        clock_of(log),
        [e.payload.move for e in log if isinstance(e.payload, MoveMade)],
        result,
    )


def experiment_ledger(logs: Sequence[Log]) -> CheckLedger:
    """Design note 162 §6: what the checks recorded in `logs` cover and reverted."""
    return check_ledger(e.payload for log in logs for e in log)


def rate_of(logs: Sequence[Log], *, reasons: bool = False) -> Rate:
    """The rate of verified learning over the loops of `logs` (B159.107, B162.17). Design
    note 166 (B166.26): with `reasons` (a spec that sets `harness.screen`) its words give why
    each provisional gain is provisional."""
    ledger = experiment_ledger(logs)
    why: tuple[str, ...] = ()
    if reasons:
        results = [
            (e.payload.loop, e.payload.result)
            for log in logs for e in log if isinstance(e.payload, ResultRecorded)
        ]  # fmt: skip
        why = provisional_reasons(results, ledger)
    return learning_rate([clocked(log, ledger) for log in logs], why)


def experiment_rate(loop: _Loop) -> str:
    """B159.72, B159.109: the experiment's rate so far, in words: this loop's clock, moves
    and result with the chain's earlier loops', each clock read up to its run's last event."""
    runner = loop.runner
    logs = [*(log for _, log in reversed(_scenarios(runner).chain_logs())), runner.store.read()]
    return rate_of(logs, reasons=screens(loop.spec)).text


def continued(runner: "LabRunner", left: float | None) -> None:
    """B159.104: an attempt that starts on a loop's run that an earlier attempt planned and
    did not finish records, before the loop goes on, the seconds since the run's last event
    (`left`, the runner's clock then): the loop's clock shows them as stopped."""
    if left is None or runner.spec.harness is None or runner.state().finished is not None:
        return
    stopped = round(max(0.0, runner.clock() - left), 3)
    number = loop_number(runner)
    runner.append(LoopContinued(loop=number, stopped_seconds=stopped))
    runner.progress(
        f"learning loop {number}: taken up again, {stopped / 60:.1f} minutes after its run's "
        "last event; they are stopped time, in no stage and in no rate"
    )


def _track(loop: _Loop, chosen: _Class, result: ResultRecorded) -> Move:
    """B159.70, B159.57: the tracker agent asked once with what the loop showed and the
    figures control computed; each entry it wrote recorded (`MemoryWritten`). A tracker that
    fails does not fail the loop: the move records the error and that nothing was remembered."""
    runner, number = loop.runner, loop.number
    made = loop.made()
    if "track" in made:
        return made["track"]
    began = runner.clock()
    # What control itself writes to the lab agent's bank (B159.97) is no entry of this move.
    written = [
        m for m in loop.after("track")
        if isinstance(m, MemoryWritten) and m.loop == number and m.entry.bank != "lab_agent"
        and m.entry.about.get("by") != "control"
    ]  # fmt: skip
    if written:
        return _made(
            loop, "track", began, record=result.record,
            text=f"{len(written)} entries written before the run stopped",
        )  # fmt: skip
    planned = next((p for p in _recorded(runner, PlanRecorded) if p.loop == number), None)
    changed = next((c for c in _recorded(runner, ChangeSetRecorded) if c.loop == number), None)
    clock = clock_of(runner.store.read())
    assert clock is not None
    figures: dict[str, JsonValue] = {
        "loop": number,
        "verdict": result.result.verdict,
        "gain_points": result.result.gain_points,
        # B159.108: the clock's stages, and the stopped minutes beside them.
        "minutes_by_stage": dict(stage_minutes(clock)),
        "stopped_minutes": round(clock.stopped_seconds / 60, 2),
        "class_counts": chosen.counted.counts.model_dump(mode="json"),
        "rate": experiment_rate(loop),
    }
    if screens(loop.spec):
        # Design note 166, part 5 (B166.34): each adoption's state in control's words, so
        # that an adoption no check covered is not written as a precedent to follow.
        from habitat_control.shell.lab_checks import history
        from habitat_control.shell.lab_decisions import adoption_lines

        states = adoption_lines(history(loop))
        figures["adoptions"] = [
            f"learning loop {n} ({who.title()}): {state}" for n, who, state in states
        ]
        mine = next((state for n, _, state in states if n == number), None)
        if mine is not None:
            figures["state"] = mine
    answer = _agents(runner).track_loop(
        TrackQuery(
            loop=number, experiment=loop.experiment, agent=chosen.agent, store=chosen.store,
            record=chosen.counted.record, diagnosis=chosen.counted.diagnosis,
            result=result.result, plan=planned.plan if planned else None,
            change_lines=change_lines(changed.change_set.changes) if changed else (),
            figures=figures, experiment_run=loop.experiment_run, move=loop.move,
            strategy=loop.part("tracker"),
        )
    )  # fmt: skip
    for entry in answer.entries:
        runner.append(MemoryWritten(loop=number, entry=entry))
    wrote = (
        f"{len(answer.entries)} entries written: "
        + ", ".join(f"{e.bank}/{e.entry} v{e.version}" for e in answer.entries)
        if answer.entries
        else "nothing remembered"
    )
    return _made(
        loop, "track", began, "what the loop showed, for the memory banks",
        record=result.record, tokens=tokens_of(answer), error=answer.error, text=wrote,
        uses=(answer,),
    )  # fmt: skip


def _finish(
    loop: _Loop,
    previous: MemoryUpdated | None,
    chosen: _Class | None,
    result: ResultRecorded | None,
    said: str,
) -> None:
    """B159.72: the loop's end (`AgentLoopFinished`, its finding holding the result, the
    moves' minutes by stage and the rate) and the experiment memory as the loop leaves it. A
    loop that chose no diagnosis names no agent."""
    runner, number, start = loop.runner, loop.number, loop.start
    if _recorded(runner, AgentLoopFinished):
        return
    moves = [m.move for m in _since(runner, MoveMade)]
    agent = chosen.agent if chosen is not None else ""
    store = chosen.store if chosen is not None else ""
    steps: list[LabStepped] = _done(runner, agent, chosen.layer) if chosen is not None else []
    # Design note 162 (B162.15): an end check recorded in this run may have withdrawn the
    # loop's adoption after its result was recorded.
    checks = [c for c in _recorded(runner, CheckPlayed) if c.kind in ("end", "repeat")]
    undone = any(number in c.reverted for c in checks)
    seen_verdict = (
        "reverted" if undone and result is not None and result.result.verdict == "adopted"
        else result.result.verdict if result is not None else None
    )  # fmt: skip
    kept = [s for s in steps if seen_verdict == "adopted" and s.outcome in PROMOTED]
    withdrawn = tuple(s.step for s in steps if s.outcome in PROMOTED and seen_verdict == "reverted")
    head = f"Learning loop {number}"
    if chosen is not None and result is not None:
        found = chosen.found
        verdict, text = result.result.verdict.replace("_", " "), result.result.text
        # A result's words that open with its verdict are not said twice.
        outcome = text if text.startswith(verdict.split()[0]) else f"{verdict}: {text}"
        head += (
            f': {agent.title()}, the {store_word(store)}, the class "{found.statement}" '
            f"(diagnosis {short(chosen.counted.record)}; {len(found.learning)} learning tasks, "
            f"{len(found.held_out)} held out). {outcome[:1].upper()}{outcome[1:]}."
        )
    else:
        head += f". {said}"
    final: Sequence[JourneyRecord] = _latest_journeys(runner, start) if kept else start.journeys
    ran_after = any(r.purpose in ("after", "repeat") for r in _recorded(runner, ScenariosRan))
    if kept and ran_after:
        head += f" In the run of the processes after it: {journeys_line(final)}."
    if kept and result is not None and result.result.provisional:
        from habitat_control.shell.lab_checks import ledger as check_ledger_of

        if result.result.decided_by is not None:
            # Design note 166 (B166.25): the gain's state, with the condition it lacks.
            state = gain_state(number, result.result, check_ledger_of(loop))
            if state is not None:
                head += f" Its gain is {state.text}."
        elif number in check_ledger_of(loop).open:
            head += (
                " Its gain is provisional: no check of the processes has covered the adoption yet."
            )
    if checks:
        from habitat_control.shell.lab_checks import reverted_words

        said_reverted = reverted_words(checks)
        head += f" The end check of the processes: {checks[0].text}."
        if said_reverted:
            head += (
                f" {said_reverted[:1].upper()}{said_reverted[1:]}. Without them: {checks[-1].text}."
            )
    # B159.108, B159.109: the clock up to the loop's last event before its end is recorded.
    clock = clock_of(runner.store.read())
    assert clock is not None
    rate = experiment_rate(loop)
    finding = f"{head} {stage_words(clock)}. So far: {rate}."
    runner.append(
        AgentLoopFinished(
            loop=number, agent=agent, store=store, steps=tuple(s.step for s in steps),
            adopted=tuple(s.step for s in kept), withdrawn=withdrawn, finding=finding,
            # Design note 162 §6: a check's time is the experiment run's, in no loop's.
            minutes=round(clock.loop_seconds / 60, 2),
            episodes=sum(m.episodes for m in moves), asks=0,
            failures=failure_keys(start.journeys, agent) if agent else (),
            nothing_adopted=not kept,
            # Design note 166 (B166.19, B166.27): the lab agent where it decided, else the rule.
            adopted_by=(
                Adopter(by="agent", name="lab")
                if result is not None and result.result.decided_by == "lab_agent"
                else Adopter(by="rule", name=SCREEN_RULE)
            ) if kept else None,
            rate=rate,
        )
    )  # fmt: skip
    runner.progress(finding)
    _record_verification(runner)
    seen = None
    if chosen is not None and result is not None:
        winner = kept[0] if kept else None
        label = (
            (steps[-1].label or "a change set") if steps
            else result.result.verdict.replace("_", " ")
        )  # fmt: skip
        taken: list[tuple[LabLayer, str, ScreenVerdict | None, LabStepped | None]] = [
            (chosen.layer, f"{label}, {result.result.verdict.replace('_', ' ')}", None, winner)
        ]
        seen = _seen(runner, loop.plan, number, agent, store, start, final, taken, withdrawn, None)
    _remember(runner, loop.plan, number, final, previous, seen)
