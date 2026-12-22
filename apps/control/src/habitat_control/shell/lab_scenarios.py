"""A learning loop per agent over the environment's processes (design notes 143 and 144).

A loop starts from the latest run of the processes (the baseline condition's, or the run the
loop before it ended on) and the experiment memory the loop before it left (note 144 §1). It
ranks the open agents by their located failures, then by their seconds a visit, and takes the
top one. It changes that agent at its steps in order (note 144 §9, B144.30): models (in the
agent's first loop only, the planner's shortlist of the catalogue screened, and whatever it
finds settles the model; later loops record the model as settled), then context, harness and
environment, each intervention written for the agent's failures and measured by its screen:
the changed agent and the agent as the loop has left it, each asked ten times at the agent's
failure decisions and canaries. A positive intervention is adopted before the next step. When
anything was adopted every scenario runs again; a journey that passed and now fails at the
agent is settled by asks, and an intervention that loses there is withdrawn and the run
repeated without it. The loop ends by appending the memory as it leaves it.

The chain stops for the agents only when no agent is open, or when the deadline leaves no
room for a loop as long as the guard and the final checkpoint (note 144 §6; loops that
adopted nothing never stop it, B144.17 as amended on 27 Oct). Then the configuration in effect
plays the evaluation layout once, which no decision reads (`checkpoint: final`; `checkpoint:
true` keeps note 143's checkpoint every fourth loop). A lab runner that cannot answer ends its
step after one retry, never the night (B144.23).
"""

import dataclasses
from collections.abc import Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Protocol, runtime_checkable

from habitat_core.arm_record import recorded_arm
from habitat_core.classes import (
    LEAST_HELD_OUT,
    NO_PARTITIONS,
    agent_turn,
    canary_verdict,
    candidate_classes,
    candidate_digest,
    checked_class,
    class_canaries,
    class_journeys,
    class_layer,
    class_split,
    class_targets,
    failed_tasks,
    fixed_class,
    held_out_replays,
    leak_words,
    leaked,
    partition_tasks,
    partitioned,
    passed_tasks,
    pinned_tasks,
    pinned_verdict,
    specifics,
    survey_draw,
)
from habitat_core.events import (
    Adopter,
    AgentLoopFinished,
    AgentsRanked,
    AttemptProposed,
    BaselineKept,
    ChainResumed,
    ChainStopped,
    CheckPlayed,
    CheckStarted,
    ClassNamed,
    LabStepped,
    LabStepStarted,
    LabStopped,
    Log,
    LoopChecked,
    LoopPlanned,
    MemoryUpdated,
    ModelsShortlisted,
    ModelTried,
    MoveMade,
    PinnedSetRecorded,
    PlaysRecorded,
    ReferenceRecorded,
    ResultRecorded,
    ScenariosRan,
    ScreenRan,
    SurveyRecorded,
    Variant,
    VisitsReplayed,
)
from habitat_core.experiment_memory import (
    NOTHING_MEASURABLE,
    LoopSeen,
    after_resume,
    candidate_key,
    checked_shortlist,
    deadline_of,
    deadline_text,
    failure_measures,
    final_checkpoint_minutes,
    fixed_shortlist,
    fold_memory,
    guard_minutes,
    lab_runner_unanswered,
    loop_fits,
    memory_lines,
    minutes_left,
    model_size,
    net_wins,
    option_card,
    option_screens,
    rank_open,
    refused_lines,
    refused_match,
    resumed,
    standing_stop,
)
from habitat_core.harness_loop import check_ledger, gain_state
from habitat_core.lab import PROMOTED, LabSpec, PinnedSpec, add_spend
from habitat_core.lab_types import (
    AgentMemory,
    AgentPieces,
    AgentRank,
    BreakCheck,
    FailureClass,
    JourneyRecord,
    LabConfig,
    LabLayer,
    LayerTried,
    OptionScreen,
    PointAnswers,
    PredictionCheck,
    RefusedCandidate,
    ReplayVerdict,
    ScenariosPurpose,
    ScreenPoint,
    ScreenRoute,
    ScreenVerdict,
    SettledHow,
    ShortlistedOption,
    SpendTotal,
    StepOutcome,
    VisitRecord,
    VisitTarget,
    VisitVerdict,
)
from habitat_core.learning import ModelCard, PlanResult
from habitat_core.plays import broken_visits, verdict_words, visit_verdicts
from habitat_core.scenarios import (
    ALPHA,
    ASKS,
    SCENARIO_WORDS,
    STEP_WORDS,
    canary_points,
    failure_keys,
    failure_patterns,
    failure_points,
    failures_of,
    journeys_line,
    loop_finding,
    loop_name,
    measured_at,
    paired_counts,
    pattern_words,
    point_key,
    prediction_checks,
    replay_target,
    replay_verdict,
    reproducible_points,
    screen_step,
    screen_verdict,
    seconds_a_visit,
    start_answers,
    step_name,
    store_word,
    suspected_breaks,
    top_up_points,
    withdrawn_steps,
)
from habitat_core.sequential_screen import ROUND as SEQUENTIAL_ROUND
from habitat_core.sequential_screen import needs_more
from pydantic import JsonValue

from habitat_control.shell.lab import (
    AttemptAsk,
    Attempted,
    Diagnosed,
    LoopAsk,
    Plan,
    ScreenAsk,
    Screened,
    StepFailedError,
)
from habitat_control.shell.lab_ahead import replay_pair
from habitat_control.shell.verification import VerificationError

if TYPE_CHECKING:
    from habitat_control.shell.lab import LabRunner

# Decision 26: the evaluation layout's checkpoint every fourth loop (B143.18), for a spec with
# `checkpoint: true`; note 144's `checkpoint: final` plays it once, after the chain stops.
CHECKPOINT_EVERY = 4
ADOPTED_OPTION = "adopted: the positive option with the most net wins"
# Decision 40: a screen's asks at once; each workstation server takes 32 sequences.
SCREEN_IN_FLIGHT = 24
SCENARIOS = "scenarios"
EVALUATION = "evaluation"
# Design note 144 §9 (B144.30): a learning loop's steps, the environment step its last.
LOOP_STEPS: Final[tuple[LabLayer, ...]] = ("model", "prompt", "harness", "environment")
# The hypothesis each writing step reads from its plan.
HYPOTHESIS: Final[Mapping[LabLayer, int]] = {"prompt": 0, "harness": 1, "environment": 2}
# Design note 156, D7: the writing steps the planner is asked one hypothesis each for, in the
# order HYPOTHESIS reads them.
PLANNED_STEPS: Final[tuple[str, ...]] = ("context", "harness", "environment")
# B144.33: the fixed plan's hypotheses for an agent without a located failure, one per
# writing step (context, harness, environment).
KEEP_AND_HURRY: Final[tuple[str, ...]] = (
    "say what the agent already does right so it keeps doing it, and let it reach those "
    "decisions in fewer turns",
    "keep the decisions that went right with fewer steps and less thinking a decision",
    "train on variants of its tasks that keep these decisions right in fewer turns",
)
# B144.23: a lab runner that cannot answer is asked again once, this many seconds later.
RETRY_SECONDS: Final = 180.0
# How a writing step whose learners proposed no usable change says so.
REFUSED_BEFORE: Final = "refused before its screen"
# B144.31: a writing step asks its learners for a change at most this many times in all.
CHANGE_ASKS: Final = 3


@dataclass(frozen=True, slots=True)
class ProcessesPlayed:
    """A run of the processes as an executor played it: each journey's record, the wall
    seconds, the episodes it played and what it spent."""

    journeys: tuple[JourneyRecord, ...]
    seconds: float = 0.0
    episodes: int = 0
    spend: SpendTotal = field(default_factory=SpendTotal)


@dataclass(frozen=True, slots=True)
class StartRecord:
    """A loop's start: the run of the processes it builds on, the configuration that played
    it, and the run it was recorded in."""

    journeys: tuple[JourneyRecord, ...]
    config: LabConfig
    source: str
    # Design note 154 §2: the source's plays after the first, copied with the start.
    plays: tuple[tuple[JourneyRecord, ...], ...] = ()
    # Design note 157 §3 (B157.11): the source's reference plays, copied with the start.
    reference: tuple[tuple[JourneyRecord, ...], ...] = ()


@dataclass(frozen=True, slots=True)
class RecordedMeasurements:
    """Design note 159, the open items (B159.48): what a run of the environment's record
    measured of its start: the configuration its start was played with, the run its start was
    copied from (the baseline condition's run, which names its version), and the reference,
    the surveys and the pinned sets it recorded."""

    run: str
    config: LabConfig
    baseline: str
    reference: tuple[tuple[JourneyRecord, ...], ...] = ()
    surveys: tuple[SurveyRecorded, ...] = ()
    pinned: tuple[PinnedSetRecorded, ...] = ()
    # B162.25: the run that holds the reference, when it is not `run`.
    reference_run: str = ""
    # Design note 166, part 2 (B166.10): the replays a run of the harness recorded, oldest
    # first: their arm without the change played the run's start configuration.
    replays: tuple[VisitsReplayed, ...] = ()
    # Design note 166, part 1 (B166.7): the screens of change sets it recorded, whose start's
    # answers a later screen of the same start reads.
    screens: tuple[ScreenRan, ...] = ()
    # Design note 166, part 5 (B166.31): the experiment the run is of (empty where the record
    # names none), and its results as precedents, each with its state as its checks left it.
    experiment: str = ""
    precedents: tuple["Precedent", ...] = ()


@dataclass(frozen=True, slots=True)
class Precedent:
    """Design note 166, part 5 (B166.31): one result of an experiment as a later ask reads
    it: the agent, the loop, the class in the organisation's words, the state in control's
    words (verified, provisional and why, reverted and what broke; the verdict for a result
    that adopted nothing) and the result's own words. No held-out task is in it."""

    agent: str
    loop: int
    statement: str
    state: str
    text: str


def precedents_of(payloads: Sequence[object]) -> tuple[Precedent, ...]:
    """B166.31: the results an experiment recorded (`payloads`, its runs' in any order), the
    newest loop first, each with the state its checks left it in."""
    ledger = check_ledger(payloads)
    named = {p.loop: p.failure_class for p in payloads if isinstance(p, ClassNamed)}
    found: list[Precedent] = []
    for payload in payloads:
        if not isinstance(payload, ResultRecorded) or payload.loop not in named:
            continue
        about = named[payload.loop]
        state = gain_state(payload.loop, payload.result, ledger)
        found.append(
            Precedent(
                agent=about.agent, loop=payload.loop, statement=about.statement,
                state=state.text if state is not None
                else payload.result.verdict.replace("_", " "),
                text=payload.result.text,
            )
        )  # fmt: skip
    return tuple(sorted(found, key=lambda p: -p.loop))


def with_check_reference(
    found: RecordedMeasurements, later: Sequence[tuple[str, Log]]
) -> RecordedMeasurements:
    """Design note 162 (B162.25, B162.26): an experiment's measurements with the longest
    reference among its first loop's and those of its later loops (`later`, each with its
    run) that began a check of the processes: such a loop's reference is of the experiment's
    start. A later loop that began no check is not read."""
    best = found
    for run, log in later:
        if not any(isinstance(e.payload, CheckStarted) for e in log):
            continue
        reference = reference_of(log)
        if len(reference) > len(best.reference):
            best = dataclasses.replace(found, reference=reference, reference_run=run)
    return best


def measurements_of(run: str, log: Log) -> RecordedMeasurements | None:
    """B159.48: a run's recorded measurements of its start; none for a run that recorded no
    start, or no reference, survey or pinned set."""
    start = next(
        (e.payload for e in log
         if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "start"),
        None,
    )  # fmt: skip
    if start is None:
        return None
    # Design note 166, part 2: only a loop of the harness measures every replay against its
    # start; a step of another loop may measure against what the loop adopted before it.
    harness = any(isinstance(e.payload, MoveMade) for e in log)
    found = RecordedMeasurements(
        run=run, config=start.config, baseline=start.source or "", reference=reference_of(log),
        surveys=tuple(e.payload for e in log if isinstance(e.payload, SurveyRecorded)),
        pinned=tuple(e.payload for e in log if isinstance(e.payload, PinnedSetRecorded)),
        replays=tuple(e.payload for e in log if isinstance(e.payload, VisitsReplayed))
        if harness else (),
        screens=tuple(
            e.payload for e in log
            if isinstance(e.payload, ScreenRan) and e.payload.change_set is not None
        ),
    )  # fmt: skip
    if not (found.reference or found.surveys or found.pinned):
        return None
    return dataclasses.replace(found, precedents=precedents_of([e.payload for e in log]))


def measured_like(
    record: Sequence[RecordedMeasurements], start: "StartRecord"
) -> tuple[RecordedMeasurements, ...]:
    """B159.48: of the record's measurements (newest first), those of the experiment's start
    configuration and baseline condition version: a run whose start another configuration
    played, or that was copied from another run than this start's, is never read."""
    if not start.source:
        return ()
    return tuple(m for m in record if m.config == start.config and m.baseline == start.source)


def end_config(log: Log) -> LabConfig | None:
    """Design note 162 (B162.5, B162.11, B162.15): the configuration a run ended on where it
    adopted without a run of the processes after it, or played a check: what its last check
    left in effect, else the change set it adopted provisionally. None for any other run."""
    # Design note 166, part 4: read in the log's order, so that an adoption made after a
    # check the lab agent asked for stands (a check that only reads, B166.22, records what
    # was in effect then). An early or an end check follows its adoption, as before.
    ended: LabConfig | None = None
    promoted: LabConfig | None = None
    for event in log:
        payload = event.payload
        if isinstance(payload, CheckPlayed):
            ended = payload.in_effect
        elif (
            isinstance(payload, LabStepped) and payload.outcome in PROMOTED
            and payload.candidate is not None
        ):  # fmt: skip
            promoted = payload.candidate
        elif (
            isinstance(payload, ResultRecorded) and payload.result.verdict == "adopted"
            and payload.result.provisional and promoted is not None
            and (ended is None or payload.result.decided_by is not None)
        ):  # fmt: skip
            ended = promoted
    return ended


def source_record(log: Log) -> ScenariosRan | None:
    """The run of the processes a run ended on, which the next loop starts from: its last run
    after an adoption (or its repeat), else its start; its start when its loop was reverted
    (design note 157 §3, B157.17). Design note 162 §1: a run that adopted without a run after,
    or played a check, hands on its start's plays with the configuration it ended on; the
    plays are the experiment's start's, and the reference beside them says so."""
    played = [e.payload for e in log if isinstance(e.payload, ScenariosRan)]
    start = next((r for r in played if r.purpose == "start"), None)
    ended = end_config(log)
    if ended is not None and start is not None:
        return start.model_copy(update={"config": ended})
    if reverted(log):
        return start
    return next((r for r in reversed(played) if r.purpose in ("repeat", "after")), None) or start


def reverted(log: Log) -> bool:
    """Design note 157 §3 (B157.15): whether the run's loop was reverted by its check."""
    return any(isinstance(e.payload, LoopChecked) and e.payload.reverted for e in log)


def reference_of(log: Log) -> tuple[tuple[JourneyRecord, ...], ...]:
    """Design note 157 §3 (B157.11): the reference plays a run recorded; none without."""
    found = [e.payload for e in log if isinstance(e.payload, ReferenceRecorded)]
    return found[-1].plays if found else ()


def plays_of(log: Log, purpose: str) -> tuple[tuple[JourneyRecord, ...], ...]:
    """Design note 154 §2: the plays after the first a run recorded for a purpose."""
    found = [
        e.payload
        for e in log
        if isinstance(e.payload, PlaysRecorded) and e.payload.purpose == purpose
    ]
    return found[-1].plays if found else ()


class AgentExecutor(Protocol):
    """What a loop asks of an executor for its agent (the stack's or the synthetic world's)."""

    def canaries(self, journeys: Sequence[JourneyRecord]) -> tuple[ScreenPoint, ...]: ...

    def diagnosed_from(
        self,
        journeys: Sequence[JourneyRecord],
        config: LabConfig,
        points: Sequence[ScreenPoint],
    ) -> Diagnosed: ...

    def plan_loop(self, ask: LoopAsk) -> PlanResult: ...

    def visit_turns(self, visit: VisitRecord) -> tuple[str, ...]: ...

    def attempt(self, ask: AttemptAsk) -> Attempted: ...

    def screen(self, ask: ScreenAsk) -> Screened: ...


# Design note 150 §9: the name of the rule that adopts a loop's change when no person answers.
SCREEN_RULE = "screen"


@runtime_checkable
class RecordsVerification(Protocol):
    """Design note 150 §9 (B150.42): an executor that stores its run's verification map when
    a learning loop ends, where the workspace has a policy. The synthetic world's executor
    plays no episode and stores none."""

    def record_verification(self, log: Log) -> None: ...


@runtime_checkable
class KeepsBaseline(Protocol):
    """Design note 154 §7 (B154.13): an executor that can say the version of the baseline
    condition its experiment keeps when the workspace changed under it. The synthetic world
    has no workspace to change."""

    def baseline_kept(self) -> BaselineKept | None: ...


class ScenariosExecutor(Protocol):
    """Design notes 143 and 144: what a loop over the environment's processes asks of its
    executor: the start, the chain's earlier loops, the experiment memory and any stop the
    chain recorded, an agent's scope, and a run of the processes."""

    def start_record(self, plan: Plan) -> StartRecord: ...

    def loop_history(self) -> tuple[AgentLoopFinished, ...]: ...

    def memory(self) -> MemoryUpdated | None: ...

    def chain_stopped(self) -> ChainStopped | None: ...

    def for_agent(self, agent: str, store: str) -> AgentExecutor: ...

    def processes(
        self, config: LabConfig, layout: str, work: str, only: Sequence[str] | None = None
    ) -> ProcessesPlayed:
        """Every scenario of `layout` played once; with `only` (design note 162, B162.12),
        the named scenarios' journeys and no other."""
        ...

    def log_of(self, run: str) -> Log:
        """Another run's log (design note 157 §3, B157.12: a named starting checkpoint's);
        none for a name that is no run."""
        ...

    def replay_visits(
        self,
        configs: Sequence[LabConfig],
        targets: Sequence[VisitTarget],
        replays: int,
        work: str,
        first: int = 1,
    ) -> tuple[tuple[tuple[VisitRecord, ...], ...], ...]:
        """Design note 156 §3: each target visit played alone `replays` times with each of
        `configs`, the customer's notes from the visits before it as its play recorded them
        and its seed the replay's number (1 to `replays`); by config, then target, then
        replay. Design note 169, part 3 (B169.7): from the replicate `first`, so that a look
        that grows a measurement plays the next replicates' seeds and never the first again."""
        ...

    def identity_parts(self) -> Mapping[str, str]:
        """Design note 169, part 3 (B169.8, B169.21): the parts of a play's identity the
        environment's services report (environment, snapshot, dependencies, decoding, tools,
        policy, customer, initial state, prefix, simulation, grader), by name. A part not
        reported is unknown, and an unknown part never matches a recorded play."""
        ...

    def chain_logs(self) -> tuple[tuple[str, Log], ...]:
        """Design note 144 §1: the chain's earlier runs' logs, newest first."""
        ...

    def survey_tasks(self, agent: str, store: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Design note 158 §2 (B158.7): the agent's train tasks at its store, and the tasks the
        evaluation layout plays there (which the survey leaves out)."""
        ...

    def survey_visits(
        self, config: LabConfig, agent: str, store: str, tasks: Sequence[str], work: str
    ) -> tuple[VisitRecord, ...]:
        """Design note 158 §2 (B158.7, B158.8): each task played alone once with `config`, seed
        0, no hand-over notes, every visit in flight at once; a resumed survey plays only the
        tasks its run has no graded visit of under `work`."""
        ...

    def leak_texts(self, visits: Sequence[VisitRecord]) -> tuple[tuple[str, ...], str]:
        """Design note 158 §3 (B158.6): the visits' records' texts (messages, tool calls and
        their results) and the department's allowed text (its policy and tool schemas)."""
        ...

    def assign_partitions(self, stores: Sequence[str], seed: int) -> None:
        """Design note 159 (B159.46, B159.30): each of `stores`' train tasks that has no
        partition is drawn into learning or held out by `seed`; nothing where the record has
        no partitions (a files store, the synthetic world)."""
        ...

    def partitions(self, agent: str, store: str) -> Mapping[str, str]:
        """B159.46: the partition (`learning` or `held_out`) of each task of the agent's
        department that has one, by task; empty where the record has no partitions."""
        ...

    def recorded_measurements(self) -> tuple[RecordedMeasurements, ...]:
        """B159.48: what the runs of experiments in the environment's record measured of
        their starts, the newest run first, this run left out."""
        ...


def latest_memory(logs: Sequence[tuple[str, Log]]) -> MemoryUpdated | None:
    """Design note 144 §1: the latest `MemoryUpdated` of the chain's earlier runs (`logs`,
    newest first), as `loop_history` reads their ends."""
    for _, log in logs:
        found = [e.payload for e in log if isinstance(e.payload, MemoryUpdated)]
        if found:
            return found[-1]
    return None


def earlier_stop(logs: Sequence[tuple[str, Log]]) -> ChainStopped | None:
    """Design note 144 §6: the stop an earlier run of the chain recorded (`logs`, newest
    first), if any. Design note 159 (B159.47): a stop its run was resumed after is none."""
    for _, log in logs:
        found = standing_stop(log)
        if found is not None:
            return found
    return None


def _scenarios(runner: "LabRunner") -> ScenariosExecutor:
    return runner.executor  # type: ignore[return-value]


def _recorded[T](runner: "LabRunner", kind: type[T]) -> list[T]:
    return [e.payload for e in runner.store.read() if isinstance(e.payload, kind)]


def _since[T](runner: "LabRunner", kind: type[T]) -> list[T]:
    """Design note 159 (B159.47): what the run recorded of `kind` after its last
    `ChainResumed` (in all, for a run never resumed): what is recorded once after the chain's
    stop is counted here, so a resumed run records its own."""
    return [e.payload for e in after_resume(runner.store.read()) if isinstance(e.payload, kind)]


def loop_number(runner: "LabRunner") -> int:
    seeds = runner.spec.seeds
    return seeds.index(runner.seed) + 1 if runner.seed in seeds else 1


def _last_seed(runner: "LabRunner") -> bool:
    return runner.seed == runner.spec.seeds[-1]


def _until(runner: "LabRunner") -> str | None:
    """The deadline in force: the one the run's last resume recorded (B159.47), else its
    plan's, else the submission's."""
    again = resumed(runner.store.read())
    if again is not None:
        return again.until
    planned = runner.state().planned
    return planned.until if planned is not None and planned.until else runner.until


def _models_on(spec: LabSpec) -> bool:
    return spec.layers.model is not None


def _writing(spec: LabSpec) -> tuple[LabLayer, ...]:
    chosen = spec.layers.chosen()
    return tuple(layer for layer in LOOP_STEPS if layer != "model" and layer in chosen)


def run_agent_loop(runner: "LabRunner", plan: Plan) -> None:
    """B143.11 to B143.18 as note 144 amends them: one learning loop for the top open agent
    of the latest run of the processes, unless the chain stops before it; after the stop, or
    after the last seed's loop, the final checkpoint. A loop run again resumes after what it
    recorded."""
    if runner.state().finished is not None:
        return
    number = loop_number(runner)
    if runner.spec.checkpoint_only:
        # Design note 156, amendment of 7 Dec 2026 (B156.23): the checkpoint, and nothing else.
        _checkpoint_only(runner, _start(runner, plan))
        return
    if runner.spec.mechanism is not None:
        # Design note 173, experiment C: the five arms of one change, and nothing else.
        from habitat_control.shell.lab_mechanism import run_mechanism

        run_mechanism(runner, plan, _start(runner, plan))
        return
    executor = _scenarios(runner)
    before = executor.chain_stopped()
    if before is not None:
        # B144.17: the seed jobs after the stop end at once, saying so.
        why = before.text.removeprefix("the chain stops: ").removeprefix("the chain stops ")
        text = f"{STOPPED_BEFORE} {before.loop}: {why}"
        runner.progress(f"learning loop {number}: {text}")
        _ended(runner, text)
        return
    start = _start(runner, plan)
    _keep_baseline(runner)
    if runner.spec.harness is not None:
        # Design note 159, step 3: the harness's loop, with its own measurements before it.
        from habitat_control.shell.lab_harness import run_harness_loop

        run_harness_loop(runner, plan, number, start)
        return
    classes = runner.spec.classes
    if classes is not None:
        # B158.1: the agents are checked before anything is played.
        _class_agents(runner, plan)
        if classes.change_from:
            # B159.2: so is the run whose change is measured again.
            _change_source(runner, classes.agents[0])
    if runner.seed == runner.spec.seeds[0]:
        _starting_checkpoint(runner, number, start)
        if runner.spec.reference_plays:
            _reference(runner, number, start)
        else:
            _plays(runner, number, "start", start.config, "processes-baseline")
    if classes is not None:
        # Design note 158 §2 (B158.7 to B158.11): the survey before the first ranking.
        _survey(runner, plan, number, start)
        if classes.survey_only:
            # B158.10: the survey, and nothing else.
            _ended(runner, "the survey only: each agent's train tasks played alone, recorded")
            return
        if classes.pinned is not None:
            # Design note 159 §6 (B159.12): each agent's pinned set, before the first ranking.
            _pinned(runner, plan, number, start)
    previous = executor.memory()
    stopped = _stop(runner, plan, number, start, previous)
    if stopped is None and not _recorded(runner, AgentLoopFinished):
        _loop(runner, plan, number, start, previous)
    if stopped is None and not _last_seed(runner):
        return
    _after_chain(runner, plan, number, start)
    if stopped is not None:
        _ended(runner, stopped.text)


# B144.17: how a seed job's end begins when the chain stopped before it.
STOPPED_BEFORE: Final = "the chain stopped before learning loop"


def _ended_for_the_stop(log: Log) -> bool:
    """Whether a run ended at once because its chain had stopped (B144.17): since its last
    resume it recorded that end and nothing it played."""
    since = after_resume(log)
    ended = next(
        (e.payload for e in reversed(since)
         if isinstance(e.payload, LabStopped) and e.payload.layer is None),
        None,
    )  # fmt: skip
    return (
        ended is not None
        and ended.text.startswith(STOPPED_BEFORE)
        and not any(
            isinstance(e.payload, (ChainStopped, AgentsRanked, AgentLoopFinished)) for e in since
        )
    )


def resume_chain(runner: "LabRunner") -> ChainResumed | None:
    """Design note 159, the open items (B159.47): a finished run started again under a
    deadline. When it recorded the chain's stop for its deadline, or ended at once because an
    earlier run's stop (since resumed) stood, and its loop now fits under the submission's
    deadline (B144.18's rule), it records `ChainResumed` with that deadline and is no longer
    finished. A stop for another reason, a deadline under which the loop still does not fit,
    or no deadline, records nothing: the stop is replayed as before."""
    until = runner.until
    if runner.state().finished is None or until is None or runner.spec.checkpoint_only:
        return None
    log = runner.store.read()
    executor = _scenarios(runner)
    mine = standing_stop(log)
    if mine is not None:
        if mine.reason != "deadline":
            return None
    elif not _ended_for_the_stop(log) or executor.chain_stopped() is not None:
        return None
    now = runner.clock()
    guard = guard_minutes(executor.loop_history())
    if not loop_fits(now, deadline_of(until), guard, final=_final_minutes(runner)):
        return None
    number = loop_number(runner)
    left = minutes_left(now, deadline_of(until))
    found = ChainResumed(
        loop=number, until=until,
        text=f"the chain goes on: learning loop {number} fits under the deadline {until} "
        f"({left:g} minutes are left)",
    )  # fmt: skip
    runner.append(found)
    runner.progress(f"learning loop {number}: {found.text}")
    return found


def _checkpoint_only(runner: "LabRunner", start: StartRecord) -> None:
    """B156.23, B156.24: the start's configuration plays the evaluation layout `plays` times,
    every play in flight at once; the first is recorded as the starting checkpoint, the
    others beside it, and the run ends. A run resumed keeps what it recorded, and each play
    keeps the journeys it completed (B154.12)."""
    plays = runner.spec.plays
    if not any(r.purpose == "starting_checkpoint" for r in _recorded(runner, ScenariosRan)):
        index = len(runner.state().steps)
        runner.append(
            LabStepStarted(
                step=index, layer="baseline", items=_visits(start.journeys),
                label=f"the checkpoint only: the evaluation layout, {plays} times at once",
            )
        )  # fmt: skip
        runner.progress(f"the checkpoint only: {plays} plays of the evaluation layout at once")
        works = ["processes-starting-checkpoint"] + [
            f"processes-starting-checkpoint-play{n}" for n in range(2, plays + 1)
        ]
        executor = _scenarios(runner)

        def play(work: str) -> ProcessesPlayed:
            return executor.processes(start.config, EVALUATION, work)

        with ThreadPoolExecutor(max_workers=plays) as pool:
            played = list(pool.map(play, works))
        runner.append(
            ScenariosRan(
                purpose="starting_checkpoint", layout=EVALUATION, config=start.config,
                journeys=played[0].journeys, seconds=played[0].seconds, step=index,
            )
        )  # fmt: skip
        if plays > 1:
            runner.append(
                PlaysRecorded(
                    purpose="starting_checkpoint", layout=EVALUATION,
                    plays=tuple(p.journeys for p in played[1:]),
                )
            )  # fmt: skip
        for number, record in enumerate(played, start=1):
            runner.progress(f"play {number} of {plays}: {journeys_line(record.journeys)}")
    _ended(
        runner,
        f"the checkpoint only: the evaluation layout played {plays} times with the start's "
        "configuration",
    )


def _keep_baseline(runner: "LabRunner") -> None:
    """B154.13: a loop that finds the workspace changed since its experiment's baseline
    records the version it keeps, once."""
    executor = runner.executor
    if _recorded(runner, BaselineKept) or not isinstance(executor, KeepsBaseline):
        return
    kept = executor.baseline_kept()
    if kept is not None:
        runner.append(kept)
        changed = ", ".join(kept.changed[:4]) or "its content"
        runner.progress(
            f"the workspace changed since v{kept.version} of {kept.baseline} ({changed}); "
            f"this experiment keeps v{kept.version}"
        )


def _ended(runner: "LabRunner", text: str) -> None:
    runner.append(
        LabStopped(
            layer=None, reason="done", step=len(runner.state().steps), text=text,
            spend=runner.spent(runner.state()),
        )
    )  # fmt: skip


def _refreshed(
    runner: "LabRunner", plan: Plan, number: int, journeys: Sequence[JourneyRecord],
    previous: MemoryUpdated | None,
) -> MemoryUpdated:  # fmt: skip
    """The memory the loop before left, its statuses read on this loop's start."""
    spec = runner.spec
    return fold_memory(
        previous, number, plan.stores, journeys, models=_models_on(spec), writing=_writing(spec),
        unguarded=_unguarded(runner, plan, journeys),
    )  # fmt: skip


def _unguarded(runner: "LabRunner", plan: Plan, journeys: Sequence[JourneyRecord]) -> set[str]:
    """B144.12, B144.16: the agents whose screen would ask no canary on `journeys` (their
    right decisions there and in the experiment's earlier runs), which could adopt nothing."""
    executor = _scenarios(runner)
    return {
        agent
        for agent, store in plan.stores.items()
        if not canary_points(executor.for_agent(agent, store).canaries(journeys))
    }


def _stop(
    runner: "LabRunner",
    plan: Plan,
    number: int,
    start: StartRecord,
    previous: MemoryUpdated | None,
) -> ChainStopped | None:
    """B144.17 (amended 27 Oct), B144.18: the chain's stop before this loop, recorded once:
    the deadline, or no open agent (its ranking recorded). Loops that adopted nothing never
    stop it."""
    # Design note 159 (B159.47): a stop, or a ranking, from before the run's last resume is a
    # record and decides nothing.
    recorded = _since(runner, ChainStopped)
    if recorded:
        return recorded[-1]
    ranked = _since(runner, AgentsRanked)
    if ranked and ranked[-1].chosen is not None:
        return None
    history = _scenarios(runner).loop_history()
    until = _until(runner)
    left = minutes_left(runner.clock(), deadline_of(until)) if until else None
    found = deadline_stop(runner, number)
    if found is None:
        memory = _refreshed(runner, plan, number, start.journeys, previous)
        # Design note 156 §1 (B156.1, B156.4): every play of the start, visits out of reach
        # left out; §4 (D2, B156.17): the loop's minutes count from here.
        ranks, chosen, reason = (
            _class_turn(runner, plan, number)
            if runner.spec.classes is not None
            else rank_open(
                start.journeys, memory.agents, _start_plays(runner, start),
                runner.spec.out_of_reach,
            )
        )  # fmt: skip
        runner.append(
            AgentsRanked(
                loop=number, ranks=ranks, chosen=chosen, reason=reason, began=runner.clock()
            )
        )
        if chosen is None:
            found = ChainStopped(
                loop=number,
                reason="nothing_measurable" if reason == NOTHING_MEASURABLE else "no_open_agent",
                text=f"the chain stops: {reason}", loops=len(history), minutes_left=left,
            )  # fmt: skip
    if found is not None:
        runner.append(found)
        runner.progress(f"learning loop {number}: {found.text}")
    return found


def deadline_stop(runner: "LabRunner", number: int) -> ChainStopped | None:
    """B144.18: the chain's stop for its deadline before loop `number`, not yet recorded: a
    loop as long as the guard and the final checkpoint no longer fits; none when it does, or
    without a deadline."""
    history = _scenarios(runner).loop_history()
    until = _until(runner)
    now = runner.clock()
    # Design note 155 §4: the final checkpoint is played `plays` times; note 156 §4 (D4,
    # B156.18): as long as the longest run of the processes recorded; note 157 (B157.18): its
    # plays are in flight at once, so that length once.
    final = _final_minutes(runner)
    guard = guard_minutes(history)
    if until is None or loop_fits(now, deadline_of(until), guard, final=final):
        return None
    return ChainStopped(
        loop=number, reason="deadline", text=deadline_text(now, until, guard, final=final),
        loops=len(history), minutes_left=minutes_left(now, deadline_of(until)),
    )  # fmt: skip


def _loop(
    runner: "LabRunner",
    plan: Plan,
    number: int,
    start: StartRecord,
    previous: MemoryUpdated | None,
) -> None:
    """One learning loop for the ranking's chosen agent: its steps, the run of the processes
    after an adoption, the loop's end and the memory as it leaves it."""
    if runner.spec.classes is not None:
        _class_loop(runner, plan, number, start, previous)
        return
    executor = _scenarios(runner)
    ranked = _recorded(runner, AgentsRanked)[-1]
    # Design note 156 §4 (D2, B156.17): from the ranking, so a resumed loop counts it whole.
    began = ranked.began if ranked.began is not None else runner.clock()
    agent = ranked.chosen
    assert agent is not None
    memory = _refreshed(runner, plan, number, start.journeys, previous)
    mine = _agent_memory(memory, agent, plan.stores[agent])
    store = plan.stores[agent]
    name = loop_name(number, agent, store)
    scoped = executor.for_agent(agent, store)
    # Design note 156 §1 (B156.6): the reproducible patterns' failures over the start's plays.
    plays = _start_plays(runner, start)
    failures = reproducible_points(plays, agent, runner.spec.out_of_reach)
    # §2 (B156.7): the learners read the agent's visits failed over the plays, endings named.
    reproducible = (
        tuple(
            f"at the start, {pattern_words(p)}"
            for p in failure_patterns(plays, agent, runner.spec.out_of_reach)
        )
        if len(plays) > 1
        else ()
    )
    points = (*failures, *canary_points(scoped.canaries(start.journeys)))
    diagnosed = scoped.diagnosed_from(
        _diagnosis_journeys(plays, failures), start.config.of_agent(agent), points
    )
    planned, shortlisted = _plan(
        runner, plan, number, agent, store, start, failures, scoped, memory,
        [p for p in points if not p.failure],
    )  # fmt: skip
    runner.progress(f"{name}. {planned.summary}")
    current = start.config
    taken: list[tuple[LabLayer, str, ScreenVerdict | None, LabStepped | None]] = []
    steps: list[int] = []
    adopted: list[LabStepped] = []
    chosen_layers = runner.spec.layers.chosen()
    for layer in LOOP_STEPS:
        if layer not in chosen_layers:
            continue
        done = _done(runner, agent, layer)
        if not done:
            # B144.11: no step asks at a failure point the experiment found no arm right at.
            asked = _measurable(runner, agent, mine, points)
            if layer == "model":
                _models_step(runner, plan, scoped, agent, store, current, asked, number, mine,
                             shortlisted)  # fmt: skip
            elif failures and not any(p.failure for p in asked):
                _not_measurable(runner, layer, agent, current, len(failures))
            else:
                # B144.33: an agent without a located failure gets changes written for its
                # decisions that went right and its time, screened at its canaries.
                _attempt_step(runner, scoped, layer, agent, store, current, asked, diagnosed,
                              planned, number, memory, reproducible)  # fmt: skip
            done = _done(runner, agent, layer)
        steps.extend(s.step for s in done)
        winner = next((s for s in done if s.outcome in PROMOTED), None)
        shown = winner or _best_shown(done)
        taken.append((layer, _finding_label(shown, layer), shown.screen if shown else None, winner))
        if winner is not None and winner.candidate is not None:
            current = winner.candidate
            adopted.append(winner)
    final = start.journeys
    withdrawn: tuple[int, ...] = ()
    checked: LoopChecked | None = None
    if adopted:
        final, withdrawn = _after(runner, plan, scoped, agent, start, current, adopted, number)
        ended = [r for r in _recorded(runner, ScenariosRan) if r.purpose in ("after", "repeat")]
        # Design note 156 §3 (B156.13): with visit replays, the run after is played once;
        # note 157 §3 (B157.13): with reference plays, `plays` times at once (by `_after`).
        if ended and (not runner.spec.visit_replays or runner.spec.reference_plays):
            _plays(runner, number, ended[-1].purpose, ended[-1].config,
                   f"processes-{ended[-1].purpose}-{number}")  # fmt: skip
        checked = _check(runner, number, start, adopted)
    settled = withdrawn
    if checked is not None and checked.reverted:
        # Design note 157 §3 (B157.15): every adoption of the loop is reverted, and the loop
        # leaves its start in effect.
        final = start.journeys
        withdrawn = tuple(sorted({*withdrawn, *checked.reverted}))
    if runner.spec.checkpoint_on and number % CHECKPOINT_EVERY == 0:
        _checkpoint(runner, plan, number)
    finding = loop_finding(
        number, agent, store, len(failures),
        [(layer, label, verdict, winner is not None and winner.step not in withdrawn)
         for layer, label, verdict, winner in taken],
        start.journeys,
        final if adopted and not (checked is not None and checked.reverted) else None,
    )  # fmt: skip
    if settled:
        numbers = ", ".join(str(step + 1) for step in settled)
        word = "intervention" if len(settled) == 1 else "interventions"
        finding += f" Withdrawn after a settled break: {word} {numbers}."
    if checked is not None and checked.reverted:
        finding += f" Reverted, against the start: {_broken_words(checked.broken)}."
    episodes = sum(s.episodes for s in runner.state().steps if s.agent == agent)
    # B159.47: a final checkpoint from before the run's last resume is not this loop's.
    played = [
        r for r in _since(runner, ScenariosRan) if r.purpose in ("after", "repeat", "checkpoint")
    ]
    episodes += sum(len(v.visits) for r in played for v in r.journeys)
    # Design note 156 §3: the visit replays are episodes too.
    episodes += sum(
        len(target)
        for r in _recorded(runner, VisitsReplayed)
        for arm in (r.changed, r.unchanged)
        for target in arm
    )
    asks = sum(
        sum(a.asks for a in s.screen.answers) * 2
        for s in runner.state().steps
        if s.agent == agent and s.screen is not None
    )
    kept = [s for s in adopted if s.step not in withdrawn]
    runner.append(
        AgentLoopFinished(
            loop=number, agent=agent, store=store, steps=tuple(steps),
            adopted=tuple(s.step for s in kept), withdrawn=withdrawn, finding=finding,
            minutes=round((runner.clock() - began) / 60, 2), episodes=episodes, asks=asks,
            failures=failure_keys(start.journeys, agent), nothing_adopted=not kept,
            # Design note 150 §9: the loop's own rule adopts here; no person is asked.
            adopted_by=Adopter(by="rule", name=SCREEN_RULE) if kept else None,
        )
    )  # fmt: skip
    runner.progress(finding)
    _record_verification(runner)
    seen = _seen(runner, plan, number, agent, store, start, final, taken, withdrawn, shortlisted)
    _remember(runner, plan, number, final, previous, seen)


def _record_verification(runner: "LabRunner") -> None:
    """Design note 150 §9 (B150.42): the run's verification map is stored when the loop ends,
    where the workspace has a policy. The map decides nothing in a loop, so a map that
    cannot be made is said and the loop's end stands."""
    executor = runner.executor
    if not isinstance(executor, RecordsVerification):
        return
    try:
        executor.record_verification(runner.store.read())
    except VerificationError as error:
        runner.progress(f"no verification map for this loop: {error}")


def _measurable(
    runner: "LabRunner", agent: str, mine: AgentMemory, points: Sequence[ScreenPoint]
) -> tuple[ScreenPoint, ...]:
    """B144.11: the points a step asks at: its canaries, and its failure points but those
    the memory or this loop's earlier screens marked not measurable at one decision."""
    marked = set(mine.unmeasurable) | {
        k
        for s in runner.state().steps
        if s.agent == agent and s.screen is not None
        for k in s.screen.unmeasurable
    }
    return tuple(p for p in points if not (p.failure and point_key(p) in marked))


def _not_measurable(
    runner: "LabRunner", layer: LabLayer, agent: str, current: LabConfig, failures: int
) -> None:
    """B144.11: a step whose every failure point is not measurable at one decision writes
    nothing and says so, never "no gain"."""
    index = len(runner.state().steps)
    said = (
        "not measurable at its decisions: no answer at its "
        f"{_counted(failures, 'failure point')} was right"
    )
    runner.append(
        LabStepped(
            step=index, layer=layer, phase="planned", incumbent=current, candidate=None,
            paired=None, outcome="nothing_proposed", reasons=(said,), spend=SpendTotal(),
            seconds=0.0, attempt=1, label="not measurable at its decisions", agent=agent,
        )
    )  # fmt: skip
    runner.progress(f"{step_name(layer)}: {said}")


def _done(runner: "LabRunner", agent: str, layer: LabLayer) -> list[LabStepped]:
    return [
        s for s in runner.state().steps
        if s.agent == agent and s.layer == layer and s.phase == "planned"
    ]  # fmt: skip


def _agent_memory(memory: MemoryUpdated, agent: str, store: str) -> AgentMemory:
    return next(
        (m for m in memory.agents if m.agent == agent), AgentMemory(agent=agent, store=store)
    )


def _best_shown(done: Sequence[LabStepped]) -> LabStepped | None:
    """The step a layer's line shows when nothing was adopted: its best screened one."""
    screened = [s for s in done if s.screen is not None]
    if not screened:
        return done[0] if done else None
    return max(screened, key=lambda s: s.screen.wins - s.screen.losses if s.screen else 0)


# --- The memory a loop leaves (note 144 §1) -------------------------------------------------------


def _seen(
    runner: "LabRunner",
    plan: Plan,
    number: int,
    agent: str,
    store: str,
    start: StartRecord,
    final: Sequence[JourneyRecord],
    taken: Sequence[tuple[LabLayer, str, ScreenVerdict | None, LabStepped | None]],
    withdrawn: Sequence[int],
    shortlisted: ModelsShortlisted | None,
) -> LoopSeen:
    """What this loop adds to its agent's memory, read from its own records."""
    del final
    steps = [s for s in runner.state().steps if s.agent == agent and s.phase == "planned"]
    keys = failure_keys(start.journeys, agent)
    screened: list[OptionScreen] = []
    for s in steps:
        if s.layer != "model" or s.screen is None or s.candidate is None:
            continue
        option = s.candidate.pieces(agent).option
        screened.append(
            OptionScreen(
                option=option or "", label=s.label or _option_word(plan, option), loop=number,
                positive=s.screen.positive,
                adopted=s.outcome in PROMOTED and s.step not in withdrawn,
                wins=s.screen.wins, losses=s.screen.losses,
                canaries=sum(1 for p in s.screen.points if not p.failure),
                seconds=s.screen.candidate_seconds,
            )
        )  # fmt: skip
    # B144.4: the loop that shortlisted the agent's models settles its model, whatever its
    # models step found; a later loop's settled step settles nothing new.
    settled: SettledHow | None = None
    if shortlisted is not None:
        if any(o.adopted for o in screened):
            settled = "adopted"
        elif not shortlisted.chosen:
            settled = "none_shortlisted"
        else:
            settled = "kept"
    in_effect = _in_effect(runner, start)
    option = in_effect.pieces(agent).option

    def kept(winner: LabStepped | None) -> bool:
        return winner is not None and winner.step not in withdrawn

    # Design note 156, D8: a layer whose every step this loop was recorded as failed (a
    # learner's defect, a refused request) was not tried: the agent stays open for it.
    failed = {
        layer for layer in {s.layer for s in steps}
        if all(s.outcome == "failed" for s in steps if s.layer == layer)
    }  # fmt: skip
    tried = tuple(
        LayerTried(
            layer=layer, loop=number, failures=keys,
            outcome=f"{label}, {'adopted' if kept(winner) else 'not adopted'}"
            if verdict is not None else label,
        )
        for layer, label, verdict, winner in taken
        if layer not in failed
    )  # fmt: skip
    unmeasurable = tuple(
        dict.fromkeys(k for s in steps if s.screen is not None for k in s.screen.unmeasurable)
    )
    # Design note 154 §3 (B154.5): the same by failure key, so a new episode of a failure no
    # arm answered right at is not measured again.
    refused_here = tuple(
        RefusedCandidate(
            layer=s.layer, loop=number, label=s.label or step_name(s.layer),
            key=candidate_key(s.layer, s.candidate.pieces(agent)), wins=s.screen.wins,
            losses=s.screen.losses,
        )
        for s in steps
        if s.layer in ("prompt", "harness", "environment") and s.screen is not None
        and s.candidate is not None and not (s.outcome in PROMOTED and s.step not in withdrawn)
    )  # fmt: skip
    unmeasured_keys, measured_keys = failure_measures(
        start.journeys, agent, [s.screen for s in steps if s.screen is not None]
    )
    context = next(
        (f"{label}, adopted in learning loop {number}" for layer, label, _, winner in taken
         if layer == "prompt" and winner is not None and winner.step not in withdrawn), "",
    )  # fmt: skip
    harness = next(
        (f"{label}, adopted in learning loop {number}" for layer, label, _, winner in taken
         if layer == "harness" and winner is not None and winner.step not in withdrawn), "",
    )  # fmt: skip
    refused = sum(
        1
        for p in _recorded(runner, AttemptProposed)
        if p.layer == "harness" and p.surface == "code" and p.candidate is None
    )
    # Decision 51: a store is searched in every loop, and still remembered barren when its
    # search was refused before its screen (a lab runner that could not answer says nothing
    # of the store, decision 34).
    barren = tuple(
        store
        for s in steps
        if s.layer == "environment" and s.outcome == "nothing_proposed" and s.reasons
        and s.reasons[0].startswith(REFUSED_BEFORE)
    )[:1]  # fmt: skip
    return LoopSeen(
        loop=number, agent=agent, store=store, failures=keys, screened=tuple(screened),
        settled=settled, option=option, option_label=_option_word(plan, option), tried=tried,
        unmeasurable=unmeasurable, context=context, harness=harness, refused_plugins=refused,
        barren_stores=barren, unmeasurable_failures=unmeasured_keys,
        measured_failures=measured_keys,
        refused=tuple(r for r in refused_here if r.key),
    )  # fmt: skip


def _remember(
    runner: "LabRunner",
    plan: Plan,
    number: int,
    journeys: Sequence[JourneyRecord],
    previous: MemoryUpdated | None,
    seen: LoopSeen | None,
) -> MemoryUpdated:
    """The memory as this run leaves it, appended once (its last record wins on resume)."""
    spec = runner.spec
    memory = fold_memory(
        previous, number, plan.stores, journeys, seen, models=_models_on(spec),
        writing=_writing(spec), unguarded=_unguarded(runner, plan, journeys),
    )  # fmt: skip
    runner.append(memory)
    who = f"; next: {memory.next.title()}" if memory.next else "; no agent is open"
    runner.progress(f"the experiment memory after learning loop {number}{who}")
    return memory


def _in_effect(runner: "LabRunner", start: StartRecord) -> LabConfig:
    """The configuration in effect: the one this run's last run of the processes played,
    else the start's."""
    # Design note 162: what a check left in effect, or a provisional adoption.
    ended = end_config(runner.store.read())
    if ended is not None:
        return ended
    played = [r for r in _recorded(runner, ScenariosRan) if r.purpose in ("after", "repeat")]
    # Design note 157 §3 (B157.15): a reverted loop leaves its start in effect.
    if not played or reverted(runner.store.read()):
        return start.config
    return played[-1].config


def _latest_journeys(runner: "LabRunner", start: StartRecord) -> tuple[JourneyRecord, ...]:
    played = [r for r in _recorded(runner, ScenariosRan) if r.purpose in ("after", "repeat")]
    if not played or reverted(runner.store.read()):
        return start.journeys
    return played[-1].journeys


# --- The start -----------------------------------------------------------------------------------


def _start(runner: "LabRunner", plan: Plan) -> StartRecord:
    """The loop's start, copied into its run once (so its log stands alone)."""
    recorded = next((r for r in _recorded(runner, ScenariosRan) if r.purpose == "start"), None)
    if recorded is not None:
        return StartRecord(
            journeys=recorded.journeys, config=recorded.config, source=recorded.source or ""
        )
    found = _scenarios(runner).start_record(plan)
    runner.append(
        ScenariosRan(
            purpose="start", layout=SCENARIOS, config=found.config, journeys=found.journeys,
            source=found.source,
        )
    )  # fmt: skip
    if found.plays:
        # B154.3: the source's other plays come with the start, so the run stands alone.
        runner.append(
            PlaysRecorded(purpose="start", layout=SCENARIOS, plays=found.plays, source=found.source)
        )
    if found.reference:
        # Design note 157 §3 (B157.11): and the reference the loops are checked against.
        runner.append(
            ReferenceRecorded(layout=SCENARIOS, plays=found.reference, source=found.source)
        )
    runner.progress(f"the start, from {found.source}: {journeys_line(found.journeys)}")
    return found


# --- The plan and the shortlist -------------------------------------------------------------------


def dossier(
    agent: str,
    store: str,
    start: StartRecord,
    history: Sequence[AgentLoopFinished],
    options: Sequence[str],
    memory: AgentMemory | None = None,
    writing: Sequence[LabLayer] = LOOP_STEPS[1:],
    *,
    located: bool = True,
    turns: Mapping[str, Sequence[str]] | None = None,
) -> tuple[str, ...]:
    """The planner's dossier (note 143 §4, note 144 §1): the processes and where they failed,
    by agent; each failed visit of the agent's, the turns before its located decision
    (`turns`, by episode, B144.37); the agent's memory in words (B144.20) and its earlier
    loops' findings; and what the loop's steps do (`writing`: its steps after the models step,
    B144.30; `located`: the agent has a located failure, else its changes keep what went
    right, B144.33)."""
    settled = memory is not None and memory.settled_loop is not None
    first: tuple[LabLayer, ...] = () if settled else ("model",)
    steps = _and_words([STEP_WORDS[layer] for layer in (*first, *writing)])
    lines = [
        f"This learning loop changes one agent: {agent.title()} at the {store_word(store)}, at "
        f"its steps in order: {steps}.",
        f"The start, one run of every scenario: {journeys_line(start.journeys)}.",
    ]
    for journey in start.journeys:
        said: list[str] = []
        for visit in journey.visits:
            who = ", ".join(a.title() for a in visit.agents)
            where = f"{store_word(visit.store)} ({who}): {visit.outcome}"
            if visit.failure is not None:
                where += f" at {visit.failure.agent.title()}, {visit.failure.turn.text}"
            said.append(where)
        lines.append(
            f"{SCENARIO_WORDS.get(journey.scenario, journey.scenario)}: {journey.outcome}; "
            + "; ".join(said)
        )
    for journey, _, visit in failures_of(start.journeys, agent):
        before = (turns or {}).get(visit.episode, ())
        if not before or visit.failure is None:
            continue
        where = SCENARIO_WORDS.get(journey.scenario, journey.scenario)
        lines.append(
            f"{agent.title()}'s failed visit in {where}, at the {store_word(visit.store)}: the "
            f"{_counted(len(before), 'turn')} before its located decision (action "
            f"{visit.failure.turn.action}):"
        )
        lines.extend(f"- {turn}" for turn in before)
    if memory is not None:
        lines.extend(memory_lines(memory))
    mine = [r for r in history if r.agent == agent]
    for record in mine:
        lines.append(f"{agent.title()}'s learning loop {record.loop}: {record.finding}")
    if options:
        lines.append(
            "The models step screens the options you shortlist from the catalogue: "
            + "; ".join(options)
            + "."
        )
    named = _and_words([STEP_WORDS[layer] for layer in writing])
    lines.append(
        f"The {named} steps each write one change for this agent's failures; each is measured "
        "at the agent's failure decisions and canaries."
        if located
        else f"The {named} steps each write one change that keeps this agent's decisions that "
        "went right and makes it faster; each is measured at its canaries."
    )
    return tuple(lines)


def _and_words(words: Sequence[str]) -> str:
    """Words joined as a list in prose: "a", "a and b", "a, b and c"."""
    if len(words) <= 1:
        return "".join(words)
    return f"{', '.join(words[:-1])} and {words[-1]}"


def _needs_shortlist(runner: "LabRunner", memory: AgentMemory) -> bool:
    return _models_on(runner.spec) and memory.settled_loop is None


def _plan(
    runner: "LabRunner",
    plan: Plan,
    number: int,
    agent: str,
    store: str,
    start: StartRecord,
    failures: Sequence[ScreenPoint],
    scoped: AgentExecutor,
    memory: MemoryUpdated,
    canaries: Sequence[ScreenPoint] = (),
) -> tuple[LoopPlanned, ModelsShortlisted | None]:
    """B138.2 as notes 143 and 144 have it: the loop's plan, the planner's or the fixed one;
    in the agent's first loop, also its model shortlist (B144.1), recorded once. An agent
    without a located failure gets the fixed plan, written for its `canaries` and its time
    (B144.33)."""
    recorded = _recorded(runner, LoopPlanned)
    listed = _recorded(runner, ModelsShortlisted)
    if recorded:
        return recorded[-1], listed[-1] if listed else None
    mine = _agent_memory(memory, agent, store)
    asks_models = _needs_shortlist(runner, mine)
    current = start.config.pieces(agent).option
    catalogue = _catalogue(runner, current) if asks_models else ()
    labels = tuple(_option_word(plan, o) for o in catalogue)
    history = _scenarios(runner).loop_history()
    # B144.37: the planner reads each failed visit's turns before its located decision.
    turns = {v.episode: scoped.visit_turns(v) for _, _, v in failures_of(start.journeys, agent)}
    lines = dossier(
        agent, store, start, history, labels, mine, _writing(runner.spec),
        located=bool(failures), turns=turns,
    )  # fmt: skip
    index = len(runner.state().steps)
    runner.append(
        LabStepStarted(
            step=index, layer="baseline", items=0, label="the planner writes the plan",
            agent=agent,
        )
    )  # fmt: skip
    size = _shortlist_size(runner) if asks_models else 0
    answer: PlanResult
    ran = bool(failures)
    if failures:
        ask = LoopAsk(
            loop=number, phase="prompt", attempts=len(LOOP_STEPS), dossier=lines, step=index,
            shortlist=size if catalogue else 0, steps=PLANNED_STEPS,
            agent_card=_agent_card(plan, agent, store, start, failures) if catalogue else (),
            models=tuple(
                ModelCard(
                    option=o,
                    card=option_card(o, _option_word(plan, o), plan.option_settings.get(o)),
                    screens=option_screens(memory.agents, o, agent),
                )
                for o in catalogue
            ),
        )  # fmt: skip
        answer = _planned(runner, scoped, ask)
    else:
        answer = PlanResult(discarded="no located failure to plan for")
    fixed = _fixed(agent, store, failures, canaries, seconds_a_visit(start.journeys, agent))
    use_fixed = bool(answer.discarded) or not answer.summary
    planned = LoopPlanned(
        loop=number, phase=None, attempts=len(LOOP_STEPS),
        options=tuple(catalogue),
        summary=fixed[0] if use_fixed else answer.summary,
        focus=fixed[1] if use_fixed else answer.focus,
        hypotheses=fixed[2] if use_fixed else answer.hypotheses[:3],
        avoid=() if use_fixed else answer.avoid,
        source="fixed" if use_fixed else "planner",
        discarded=answer.discarded or ("" if answer.summary else "the planner gave no summary"),
        dossier=lines, tokens=sum(u.input_tokens + u.output_tokens for u in answer.usage),
        agent=agent, store=store,
    )  # fmt: skip
    runner.append(planned)
    shortlisted: ModelsShortlisted | None = None
    if asks_models:
        shortlisted = _shortlist(
            plan, number, agent, store, current, catalogue, memory, answer, ran, size,
            runner.spec.layers.model.leave_out if runner.spec.layers.model else (),
        )  # fmt: skip
        runner.append(shortlisted)
        chosen = ", ".join(c.label for c in shortlisted.chosen) or "none"
        runner.progress(
            f"{loop_name(number, agent, store)} · the models step's shortlist "
            f"({shortlisted.source}): {chosen}"
        )
    return planned, shortlisted


def _planned(runner: "LabRunner", scoped: AgentExecutor, ask: LoopAsk) -> PlanResult:
    """The planner's answer; B144.23: a lab runner that cannot answer is asked again once."""
    try:
        return scoped.plan_loop(ask)
    except StepFailedError as failed:
        if not lab_runner_unanswered(failed.text):
            return PlanResult(discarded=f"the planner failed: {failed.text}")
        runner.progress(_waiting("the planner", failed.text))
        runner.sleep(RETRY_SECONDS)
        try:
            return scoped.plan_loop(ask)
        except StepFailedError as again:
            why = (
                f"the lab runner could not answer ({again.text})"
                if lab_runner_unanswered(again.text)
                else again.text
            )
            return PlanResult(discarded=f"the planner failed: {why}")


def _waiting(who: str, text: str) -> str:
    return (
        f"{who}: the lab runner could not answer ({text}); asking again in "
        f"{RETRY_SECONDS / 60:g} minutes"
    )


def _shortlist_size(runner: "LabRunner") -> int:
    model = runner.spec.layers.model
    return model.shortlist_size if model is not None else 0


def _agent_card(
    plan: Plan, agent: str, store: str, start: StartRecord, failures: Sequence[ScreenPoint]
) -> tuple[str, ...]:
    """§3: the agent's card: its store, its failures in words with their kinds, its model in
    effect and its seconds a visit."""
    option = start.config.pieces(agent).option
    seconds = seconds_a_visit(start.journeys, agent)
    lines = [
        f"{agent.title()} at the {store_word(store)}, on {_option_word(plan, option)}"
        + (f", {seconds:.0f} s a visit" if seconds is not None else ""),
    ]
    lines.extend(
        f"a {p.turn.kind.replace('_', ' ')}: {p.turn.text}" if p.turn.text else
        f"a {p.turn.kind.replace('_', ' ')}"
        for p in failures
    )  # fmt: skip
    return tuple(lines)


def _shortlist(
    plan: Plan,
    number: int,
    agent: str,
    store: str,
    current: str | None,
    catalogue: Sequence[str],
    memory: MemoryUpdated,
    answer: PlanResult,
    ran: bool,
    size: int,
    leave_out: Sequence[str],
) -> ModelsShortlisted:
    """B144.1, B144.5: the planner's shortlist checked, or the fixed one when the planner
    failed, named no valid option, or did not run; an empty shortlist only when the planner
    named none with a reason."""
    declared = set(plan.option_settings) | set(plan.options)
    own = {current} if current is not None else {
        o for o in declared if o not in catalogue and o not in leave_out
    }  # fmt: skip
    labels = {o: _option_word(plan, o) for o in (*declared, *catalogue)}
    chosen: tuple[ShortlistedOption, ...] = ()
    discarded: tuple[ShortlistedOption, ...] = ()
    source = "planner"
    reason = ""
    if answer.models:
        chosen, discarded = checked_shortlist(
            [(m.option, m.reason) for m in answer.models], catalogue=catalogue,
            declared=declared, own=own, labels=labels, size=size,
        )  # fmt: skip
        if not chosen:
            source, reason = "fixed", "the planner named no valid option"
    elif answer.models_reason and not answer.discarded:
        reason = answer.models_reason
    else:
        source = "fixed"
        reason = (
            "no located failure: the planner does not run"
            if not ran
            else answer.discarded or "the planner named no option"
        )
    if source == "fixed":
        sizes = {o: model_size(s.model) for o, s in plan.option_settings.items()}
        fixed = fixed_shortlist(
            [o for o in catalogue if o not in own], sizes, memory.agents, agent, size
        )
        chosen = tuple(
            ShortlistedOption(
                option=o, label=labels.get(o, o),
                reason=f"fixed: {net_wins(memory.agents, o, agent)} net wins for other agents"
                + (f", {sizes[o]:g}B" if sizes.get(o) is not None else ""),
            )
            for o in fixed
        )  # fmt: skip
    named = {c.option for c in chosen} | {d.option for d in discarded}
    left_out = (
        *discarded,
        *(
            ShortlistedOption(option=o, label=labels.get(o, o), reason="not shortlisted")
            for o in catalogue
            if o not in named and o not in own
        ),
    )
    return ModelsShortlisted(
        loop=number, agent=agent, store=store, catalogue=tuple(catalogue), chosen=chosen,
        left_out=tuple(left_out), source=source, reason=reason,  # type: ignore[arg-type]
    )  # fmt: skip


def _fixed(
    agent: str,
    store: str,
    failures: Sequence[ScreenPoint],
    canaries: Sequence[ScreenPoint] = (),
    seconds: float | None = None,
) -> tuple[str, str, tuple[str, ...]]:
    """The fixed plan: the agent's failures in words, one hypothesis per writing step; for an
    agent without a located failure (B144.33), its decisions that went right to keep and its
    seconds a visit to cut."""
    if not failures:
        timed = f" ({seconds:.0f} s a visit)" if seconds is not None else ""
        said = (
            f"{agent.title()} at the {store_word(store)} has no located failure; each step "
            f"writes one change that keeps its decisions that went right and makes it "
            f"faster{timed}, measured at its {_counted(len(canaries), 'canary', 'canaries')}"
        )
        focus = f"keep {agent.title()}'s decisions that went right and make it faster{timed}"
        return said, focus, KEEP_AND_HURRY
    texts = [p.turn.text for p in failures if p.turn.text]
    focus = texts[0] if texts else ""
    said = (
        f"{agent.title()} at the {store_word(store)}: {len(failures)} located "
        f"failure{'s' if len(failures) != 1 else ''}; each step writes one change for them"
    )
    hypotheses = tuple(
        f"fix the decision that {t.removeprefix('went wrong at ')}" for t in texts[:3]
    ) or (focus,)
    return said, focus, hypotheses


def _catalogue(runner: "LabRunner", current: str | None) -> tuple[str, ...]:
    """B144.4: the model options the shortlist chooses from: the spec's (the profile's whole
    catalogue under `catalogue: profile`, as its loader resolved it), the agent's own left
    out."""
    spec = runner.spec.layers.model
    if spec is None:
        return ()
    return tuple(o for o in spec.options if o != current)


def _option_word(plan: Plan, option: str | None) -> str:
    if option is None:
        return plan.start_label or "the profile's route"
    from habitat_core.phases import option_label

    settings = plan.option_settings.get(option)
    return option_label(settings) if settings is not None else option


# --- The steps -------------------------------------------------------------------------------


def screen_asks(spec: LabSpec) -> int:
    """The screen's asks per arm: the spec's when it names them, else note 143's ten."""
    screen = spec.screen
    named = screen is not None and screen is not False and "asks" in screen.model_fields_set
    return screen.asks if named and screen is not None and screen is not False else ASKS


def plan_policy(spec: LabSpec) -> dict[str, JsonValue]:
    """B143.29: what a loop's plan adds to its policy, so Results can say the plan: the chain's
    length, the screen's asks per arm and the checkpoint's period (none when it is off or
    final); note 144: whether the checkpoint plays once at the end, and the shortlist's
    size."""
    model = spec.layers.model
    return {
        "loops": len(spec.seeds),
        "asks": screen_asks(spec),
        "checkpoint_every": CHECKPOINT_EVERY if spec.checkpoint_on else None,
        "checkpoint_final": spec.checkpoint_final,
        "shortlist": model.shortlist_size if model is not None else None,
        # Design note 156: the visits held out of reach (their reasons) and the visit replays;
        # each only when set, so earlier plans read the same.
        **({"out_of_reach": dict(spec.out_of_reach)} if spec.out_of_reach else {}),
        **({"visit_replays": spec.visit_replays} if spec.visit_replays else {}),
    }


def _screen_ask(
    runner: "LabRunner",
    index: int,
    start: LabConfig,
    variants: Sequence[LabConfig],
    points: Sequence[ScreenPoint],
    *,
    timed: bool,
) -> ScreenAsk:
    asks = screen_asks(runner.spec)
    return ScreenAsk(
        step=index, start=start, variants=tuple(variants), points=tuple(points), asks=asks,
        timed=timed, work=f"screen-{index}", in_flight=SCREEN_IN_FLIGHT,
    )  # fmt: skip


def _merged(
    before: Sequence[PointAnswers], more: Sequence[PointAnswers]
) -> tuple[PointAnswers, ...]:
    """A candidate's answers over two rounds of a sequential screen, point by point, each
    round's start answers paired with that round's candidate answers."""
    if not before:
        return tuple(more)
    found: list[PointAnswers] = []
    for old, new in zip(before, more, strict=True):
        found.append(
            old.model_copy(
                update={
                    "asks": old.asks + new.asks,
                    "start_right": old.start_right + new.start_right,
                    "candidate_right": old.candidate_right + new.candidate_right,
                    "start_classes": (*old.start_classes, *new.start_classes),
                    "candidate_classes": (*old.candidate_classes, *new.candidate_classes),
                    "start_tokens": old.start_tokens + new.start_tokens,
                    "candidate_tokens": old.candidate_tokens + new.candidate_tokens,
                    "start_seconds": (*old.start_seconds, *new.start_seconds),
                    "candidate_seconds": (*old.candidate_seconds, *new.candidate_seconds),
                    "start_answers": (*old.start_answers, *new.start_answers),
                    "candidate_answers": (*old.candidate_answers, *new.candidate_answers),
                }
            )
        )
    return tuple(found)


def _screened(
    runner: "LabRunner",
    scoped: AgentExecutor,
    index: int,
    start: LabConfig,
    candidates: Sequence[LabConfig],
    points: Sequence[ScreenPoint],
    layer: LabLayer,
    *,
    timed: bool,
) -> tuple[Screened, list[ScreenVerdict]]:
    """A step's screen and its verdicts. Design note 154 §4 (B154.7, B154.8): with sequential
    screens it asks in rounds of five; after each round a candidate whose wins and losses
    crossed a bound stops, one still between them goes on while it needs more (below ten
    asks, or promising, up to twenty), and the verdicts read the test. The start is asked in
    every round, beside the candidates still going."""
    spec = runner.spec.screen
    # Design note 155 §2 (B155.2): a point is judged not measurable only where the start was
    # asked at least the screen's asks.
    least = screen_asks(runner.spec)
    if not (spec and spec.sequential):
        screened = scoped.screen(_screen_ask(runner, index, start, candidates, points, timed=timed))
        return screened, list(screen_step(points, screened.answers, layer, least=least))
    merged: list[tuple[PointAnswers, ...]] = [() for _ in candidates]
    going = list(range(len(candidates)))
    asked = tokens = 0
    seconds = 0.0
    while going:
        round_ask = _screen_ask(
            runner, index, start, [candidates[i] for i in going], points, timed=timed
        )
        screened = scoped.screen(
            dataclasses.replace(
                round_ask, asks=SEQUENTIAL_ROUND, first=asked,
                work=f"screen-{index}-a{asked}",
            )
        )  # fmt: skip
        for position, answers in zip(going, screened.answers, strict=True):
            merged[position] = _merged(merged[position], answers)
        asked += SEQUENTIAL_ROUND
        tokens += screened.tokens
        seconds += screened.seconds
        going = [i for i in going if needs_more(*paired_counts(points, merged[i]), asked)]
        runner.progress(
            f"the screen asked {asked} times a point; {len(going)} of {len(candidates)} "
            "candidates go on"
        )
    topped: tuple[PointAnswers, ...] = ()
    if layer != "model":
        topped, more_tokens, more_seconds = _top_up(
            runner, scoped, index, start, points, merged, asked, least, timed=timed
        )  # fmt: skip
        tokens += more_tokens
        seconds += more_seconds
    found = Screened(answers=tuple(merged), tokens=tokens, seconds=round(seconds, 3))
    return found, list(
        screen_step(points, found.answers, layer, sequential=True, topped_up=topped, least=least)
    )


def _top_up(
    runner: "LabRunner",
    scoped: AgentExecutor,
    index: int,
    start: LabConfig,
    points: Sequence[ScreenPoint],
    merged: Sequence[Sequence[PointAnswers]],
    asked: int,
    least: int,
    *,
    timed: bool,
) -> tuple[tuple[PointAnswers, ...], int, float]:
    """Design note 155 §2 (B155.3): after a writing step's sequential screen, the start asked
    again at its failure points no arm has answered right, until it has been asked `least`
    times there; the start is asked beside itself (its own only variant), so both arms'
    answers are the start's. The answers by the step's point numbers, the tokens and seconds."""
    blind = top_up_points(points, merged, asked, least)
    if not blind:
        return (), 0, 0.0
    missing = least - asked
    each = -(-missing // 2)
    chosen = [points[i] for i in blind]
    where = _counted(len(blind), "failure point")
    runner.progress(
        f"the screen asks the start {2 * each} more times at {where} no arm answered right, "
        "before judging them"
    )
    screened = scoped.screen(
        dataclasses.replace(
            _screen_ask(runner, index, start, [start], chosen, timed=timed),
            asks=each, first=asked, work=f"screen-{index}-start",
        )
    )  # fmt: skip
    (answers,) = screened.answers
    return start_answers(blind, answers), screened.tokens, screened.seconds


def _outcome(verdict: ScreenVerdict, adopted: bool) -> StepOutcome:
    if adopted:
        return "promoted_efficiency" if verdict.route == "efficiency" else "promoted"
    if verdict.positive:
        return "positive"
    return "regressed" if verdict.p_worse < ALPHA else "no_gain"


def _rank_key(verdict: ScreenVerdict) -> tuple[int, float]:
    """The best positive candidate: most net wins, ties to the faster a decision."""
    return (verdict.wins - verdict.losses, -(verdict.candidate_seconds or 0.0))


def settled_label(memory: AgentMemory) -> str:
    """B144.3: a settled model's step in words."""
    return f"settled in learning loop {memory.settled_loop}: {memory.option_label}"


def _models_step(
    runner: "LabRunner",
    plan: Plan,
    scoped: AgentExecutor,
    agent: str,
    store: str,
    current: LabConfig,
    points: Sequence[ScreenPoint],
    number: int,
    memory: AgentMemory,
    shortlisted: ModelsShortlisted | None,
) -> None:
    """B144.3, B144.4: in the agent's first loop, the shortlist screened, the start asked
    once, the positive option with the most net wins adopted (ties to the faster a decision),
    and the model settled whatever it finds; in a later loop, the model recorded as settled,
    nothing asked."""
    index = len(runner.state().steps)
    name = loop_name(number, agent, store)
    if memory.settled_loop is not None:
        label = settled_label(memory)
        runner.append(
            LabStepped(
                step=index, layer="model", phase="planned", incumbent=current, candidate=None,
                paired=None, outcome="settled", reasons=(label,), spend=SpendTotal(),
                seconds=0.0, attempt=1, label=label, agent=agent,
            )
        )  # fmt: skip
        runner.progress(f"{name} · {step_name('model')}: {label}")
        return
    options = tuple(c.option for c in shortlisted.chosen) if shortlisted is not None else ()
    if not options:
        why = (shortlisted.reason if shortlisted is not None else "") or "no option to screen"
        kept = _option_word(plan, current.pieces(agent).option)
        label = f"settled: {kept} kept, the shortlist named no option"
        runner.append(
            LabStepped(
                step=index, layer="model", phase="planned", incumbent=current, candidate=None,
                paired=None, outcome="settled", reasons=(f"the shortlist named no option: {why}",),
                spend=SpendTotal(), seconds=0.0, attempt=1, label=label, agent=agent,
            )
        )  # fmt: skip
        runner.progress(f"{name} · {step_name('model')}: {label} ({why})")
        return
    labels = [_option_word(plan, o) for o in options]
    failures = sum(1 for p in points if p.failure)
    runner.append(
        LabStepStarted(
            step=index, layer="model", items=0, attempt=1, of=len(options), agent=agent,
            label=f"screening {_counted(len(options), 'shortlisted model option')} at "
            f"{_counted(failures, 'failure point')} and "
            f"{_counted(len(points) - failures, 'canary', 'canaries')}",
        )
    )  # fmt: skip
    runner.progress(f"{name} · {step_name('model')}: screening {', '.join(labels)}")
    began = runner.clock()
    start = current.of_agent(agent)
    candidates = [start.model_copy(update={"option": option}) for option in options]
    if points:
        _, verdicts = _screened(
            runner, scoped, index, start, candidates, points, "model", timed=True
        )
    else:
        verdicts = [
            ScreenVerdict(reason="not positive: no decision of this agent to ask at")
            for _ in candidates
        ]
    seconds = round(runner.clock() - began, 3)
    positive = [i for i, v in enumerate(verdicts) if v.positive]
    best = max(positive, key=lambda i: _rank_key(verdicts[i])) if positive else None
    # Design note 156 §3: the best positive option is adopted when its visits carry it.
    carried: ReplayVerdict | None = None
    refused: int | None = None
    if best is not None and verdicts[best].route is not None:
        chosen = current.with_pieces(
            agent, current.pieces(agent).model_copy(update={"option": options[best]})
        )
        route = verdicts[best].route
        assert route is not None
        carried = _carried(runner, index + best, "model", agent, current, chosen, points, route)
        if carried is not None and not carried.adopted:
            refused, best = best, None
    # Design note 157 §4 (B157.22): and when it breaks no visit on the evaluation layout.
    tried: str | None = None
    if best is not None and runner.spec.starting_checkpoint is not None:
        chosen = current.with_pieces(
            agent, current.pieces(agent).model_copy(update={"option": options[best]})
        )
        trial = _model_trial(runner, index + best, agent, chosen, runner.spec.starting_checkpoint)
        tried = _trial_words(trial)
        if trial.broken:
            refused, best = best, None
    for position, (option, label, verdict) in enumerate(
        zip(options, labels, verdicts, strict=True)
    ):
        adopted = position == best
        candidate = current.with_pieces(
            agent, current.pieces(agent).model_copy(update={"option": option})
        )
        replayed = (carried.text,) if carried is not None and position in (best, refused) else ()
        if tried is not None and position in (best, refused):
            replayed = (*replayed, tried)
        runner.append(
            LabStepped(
                step=index + position, layer="model", phase="planned", incumbent=current,
                candidate=candidate, paired=None,
                outcome="not_confirmed" if position == refused else _outcome(verdict, adopted),
                reasons=(verdict.reason, *replayed, *((ADOPTED_OPTION,) if adopted else ())),
                spend=SpendTotal(), seconds=seconds if position == 0 else 0.0,
                attempt=position + 1, label=label, agent=agent, screen=verdict,
            )
        )  # fmt: skip
        runner.progress(f"{step_name('model')}, option {position + 1}: {label}: {verdict.reason}")


def _attempted(runner: "LabRunner", scoped: AgentExecutor, ask: AttemptAsk) -> Attempted | str:
    """The learners' attempt; B144.23: when the lab runner cannot answer, asked again once a
    few minutes later, and then why it could not, in words. Any other failure is raised."""
    try:
        return scoped.attempt(ask)
    except StepFailedError as failed:
        if not lab_runner_unanswered(failed.text):
            raise
        runner.progress(_waiting(step_name(ask.layer), failed.text))
        runner.sleep(RETRY_SECONDS)
    try:
        return scoped.attempt(ask)
    except StepFailedError as again:
        if not lab_runner_unanswered(again.text):
            raise
        return f"nothing proposed: the lab runner could not answer ({again.text})"


def _attempt_step(
    runner: "LabRunner",
    scoped: AgentExecutor,
    layer: LabLayer,
    agent: str,
    store: str,
    current: LabConfig,
    points: Sequence[ScreenPoint],
    diagnosed: Diagnosed,
    planned: LoopPlanned,
    number: int,
    memory: MemoryUpdated | None = None,
    reproducible: Sequence[str] = (),
    *,
    leaks: Collection[str] = frozenset(),
    held: "HeldOut | None" = None,
) -> None:
    """B143.12: one change for the agent's failures by its learners, its variants screened
    against the agent as the loop has left it; the positive variant with the most net wins is
    adopted. B144.15: with the plugin route closed, a harness step writes settings only.
    B144.31: learners that propose no usable change are asked again, at most three times in
    all (after a refused plugin, settings only), each ask recorded; only then does the step
    record "nothing proposed" with every refusal. A lab runner that cannot answer ends the
    step at once (B144.23)."""
    index = len(runner.state().steps)
    name = loop_name(number, agent, store)
    closed = layer == "harness" and memory is not None and memory.plugin_route_closed
    route = (
        f" (the plugin route closed after {memory.refused_plugins} refusals)"
        if closed and memory
        else ""
    )
    began = runner.clock()
    start = current.of_agent(agent)
    mine = (
        _agent_memory(memory, agent, store)
        if memory is not None
        else AgentMemory(agent=agent, store=store)
    )
    screening = runner.spec.screening()
    position = HYPOTHESIS.get(layer, 0)
    hypothesis = planned.hypotheses[position] if position < len(planned.hypotheses) else ""
    # A step run again resumes after the asks it recorded as proposing nothing.
    refused = [
        p for p in _recorded(runner, AttemptProposed)
        if p.step == index and p.layer == layer and p.candidate is None
    ]  # fmt: skip
    whys = [p.refused or "no change" for p in refused]
    settings_only = closed or any(p.surface == "code" for p in refused)
    # Design note 159 §8 (B159.9): a step run again after its change was proposed and screened
    # reads both back, and asks no learner and no screen.
    read = _proposal_read(runner, index, layer, route, whys)
    if read is not None:
        runner.progress(
            f"{name} · {step_name(layer)}: {read.label}, proposed and screened before; read back"
        )
        _measure(runner, index, layer, agent, current, points, held, began, name, read)
        return
    spend = SpendTotal()
    episodes = 0
    attempt = len(refused) + 1
    leaked_before = sum(1 for w in whys if w.startswith(LEAKED))
    if refused and (attempt > CHANGE_ASKS or leaked_before >= LEAK_ASKS):
        # Run again after its last ask was recorded: the step proposed nothing.
        from habitat_control.shell.lab_phases import attempt_label

        last = Attempted(surface=refused[-1].surface, analysis=None, candidate=None)
        runner.append(
            LabStepped(
                step=index, layer=layer, phase="planned", incumbent=current, candidate=None,
                paired=None, outcome="nothing_proposed", reasons=_refusals(whys), spend=spend,
                seconds=0.0, attempt=len(refused), label=attempt_label(last) + route,
                agent=agent,
            )
        )  # fmt: skip
        return
    while True:
        again = f" (ask {attempt} of {CHANGE_ASKS})" if attempt > 1 else ""
        runner.append(
            LabStepStarted(
                step=index, layer=layer, items=0, attempt=attempt, of=CHANGE_ASKS, agent=agent,
                label=f"{step_name(layer)}: the learners write one change{route}{again}",
            )
        )  # fmt: skip
        runner.progress(f"{name} · {step_name(layer)}: writing one change{route}{again}")
        ask = AttemptAsk(
            layer=layer, step=index, attempt=attempt, of=CHANGE_ASKS, incumbent=start,
            diagnosed=diagnosed, loop=number, focus=planned.focus, hypothesis=hypothesis,
            avoid=(*planned.avoid, *refused_lines(mine, layer)),
            earlier=(
                *reproducible,
                *_earlier(runner, agent),
                *(f"this step's ask {n} proposed nothing: {why}"
                  for n, why in enumerate(whys, start=1)),
            ),
            variants=screening.variants if screening else 1, settings_only=settings_only,
            nearest_outside_band=layer == "environment",
            # B158.19: a class loop's learners are not told the held-out tasks' decisions.
            screened_at=measured_at(points) if held is None else (HELD_OUT_WORDS,),
        )  # fmt: skip
        try:
            found = _attempted(runner, scoped, ask)
        except StepFailedError as failed:
            runner.append(
                LabStepped(
                    step=index, layer=layer, phase="planned", incumbent=current, candidate=None,
                    paired=None, outcome="failed", reasons=(failed.text,),
                    spend=add_spend(spend, failed.spend),
                    seconds=round(runner.clock() - began, 3), attempt=attempt,
                    round=failed.round_id, agent=agent,
                )
            )  # fmt: skip
            # Design note 156 §4 (D1, B156.15): recorded as failed; the loop goes on to its
            # next step and nothing waits for a person.
            runner.progress(f"{name} · {step_name(layer)}: failed ({failed.text}); going on")
            return
        if isinstance(found, str):
            runner.append(
                LabStepped(
                    step=index, layer=layer, phase="planned", incumbent=current, candidate=None,
                    paired=None, outcome="nothing_proposed",
                    reasons=(found, *_refusals(whys)), spend=spend,
                    seconds=round(runner.clock() - began, 3), attempt=attempt,
                    label="the lab runner could not answer", agent=agent,
                )
            )  # fmt: skip
            runner.progress(f"{name} · {step_name(layer)}: {found}")
            return
        spend = add_spend(spend, found.spend)
        episodes += found.episodes
        variants = [(1, found.candidate, found.lines)] + [
            (n, v.candidate, v.lines) for n, v in enumerate(found.variants, start=2)
        ]
        usable = [(n, c, lines) for n, c, lines in variants if c is not None]
        # B154.10: a change that writes the piece a refused one wrote is not screened again.
        twins = [
            hit for _, c, _ in usable
            if (hit := refused_match(mine, layer, candidate_key(layer, c)))
        ]  # fmt: skip
        usable = [
            (n, c, lines) for n, c, lines in usable
            if refused_match(mine, layer, candidate_key(layer, c)) is None
        ]  # fmt: skip
        # Design note 158 §3 (B158.5): a variant whose added lines carry a specific of its
        # learning tasks is refused before its screen.
        carried = [leaked(lines, leaks) for _, _, lines in usable] if leaks else []
        if leaks and usable:
            usable = [u for u, found_ in zip(usable, carried, strict=True) if not found_]
        if usable:
            break
        leaky = next((f for f in carried if f), ())
        why = (
            leak_words(leaky)
            if leaky
            else f"identical to the candidate refused in learning loop {twins[0].loop}; not "
            "screened again"
            if twins
            else found.refused or "no change"
        )
        whys.append(why)
        runner.append(
            AttemptProposed(
                step=index, layer=layer, attempt=attempt, surface=found.surface,
                analysis=found.analysis, parent=start, candidate=None, refused=why,
                lines=found.lines, truncated=found.truncated, tokens=found.tokens,
            )
        )  # fmt: skip
        # B144.31: after a refused plugin, the next ask is for settings only.
        settings_only = settings_only or found.surface == "code"
        # B158.5: a second change refused for its specifics ends the step.
        if attempt >= CHANGE_ASKS or sum(1 for w in whys if w.startswith(LEAKED)) >= LEAK_ASKS:
            from habitat_control.shell.lab_phases import attempt_label

            runner.append(
                LabStepped(
                    step=index, layer=layer, phase="planned", incumbent=current, candidate=None,
                    paired=None, outcome="nothing_proposed", reasons=_refusals(whys),
                    spend=spend, seconds=round(runner.clock() - began, 3), round=found.round,
                    episodes=episodes, attempt=attempt, label=attempt_label(found) + route,
                    agent=agent,
                )
            )  # fmt: skip
            runner.progress(
                f"{name} · {step_name(layer)}: nothing proposed in {attempt} asks ({why})"
            )
            return
        runner.progress(f"{name} · {step_name(layer)}: nothing proposed ({why}); asking again")
        attempt += 1
    from habitat_control.shell.lab_phases import attempt_label

    label = attempt_label(found) + route
    runner.append(
        LabStepStarted(
            step=index, layer=layer, items=0, attempt=attempt, of=CHANGE_ASKS, agent=agent,
            label=f"{step_name(layer)}: screening {len(usable)} variant"
            f"{'s' if len(usable) != 1 else ''} of {label}",
        )
    )  # fmt: skip
    screened, verdicts = _screened(
        runner, scoped, index, start, [c for _, c, _ in usable], points, layer,
        timed=layer == "harness",
    )  # fmt: skip
    positive = [i for i, v in enumerate(verdicts) if v.positive]
    best = max(positive, key=lambda i: _rank_key(verdicts[i])) if positive else None
    shown = (
        best
        if best is not None
        else max(range(len(verdicts)), key=lambda i: _rank_key(verdicts[i]))
    )
    for position_, ((number_, candidate, _), verdict, answers) in enumerate(
        zip(usable, verdicts, screened.answers, strict=True)
    ):
        assert candidate is not None
        runner.append(
            ScreenRan(
                step=index, attempt=attempt, variant=number_, candidate=candidate, start=start,
                points=tuple(points), answers=answers, fixes=verdict.fixed,
                breaks=verdict.broken, screened_out=not verdict.positive,
                chosen=position_ == best, seconds=screened.seconds if position_ == 0 else 0.0,
                reason=verdict.reason,
                verdict=verdict.model_copy(update={"points": (), "answers": ()}),
            )
        )  # fmt: skip
    chosen_number, chosen_candidate, chosen_lines = usable[shown]
    assert chosen_candidate is not None
    runner.append(
        AttemptProposed(
            step=index, layer=layer, attempt=attempt, surface=found.surface,
            analysis=found.analysis, parent=start, candidate=chosen_candidate,
            refused=found.refused, lines=chosen_lines, truncated=found.truncated,
            tokens=found.tokens,
            variants=tuple(
                Variant(variant=n, candidate=c, lines=lines) for n, c, lines in variants
            ) if len(variants) > 1 else (),
            round=found.round, spend=spend, episodes=episodes, chosen=chosen_number,
        )
    )  # fmt: skip
    _measure(
        runner, index, layer, agent, current, points, held, began, name,
        Proposal(
            attempt=attempt, label=label, round=found.round, spend=spend, episodes=episodes,
            number=chosen_number, written=len(variants), candidate=chosen_candidate,
            verdict=verdicts[shown], positive=best is not None, whys=tuple(whys),
        ),
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class Proposal:
    """A step's proposed change as its measurement reads it: the ask that wrote it, its label,
    the learner's round, what it spent and played, the chosen variant among those written, the
    agent's candidate, the screen's verdict (none for a change copied from another run, which
    is not screened) and whether it was positive there, and the asks that proposed nothing."""

    attempt: int
    label: str
    round: str | None
    spend: SpendTotal
    episodes: int
    number: int
    written: int
    candidate: LabConfig
    verdict: ScreenVerdict | None
    positive: bool
    whys: tuple[str, ...] = ()


def _proposal_read(
    runner: "LabRunner", index: int, layer: LabLayer, route: str, whys: Sequence[str]
) -> Proposal | None:
    """Design note 159 §8 (B159.9): the change this step proposed and screened before the run
    stopped, from its `AttemptProposed` and the `ScreenRan` of its ask; none when the step has
    proposed no change yet. The verdict is the recorded one; a screen recorded without it is
    judged again from its recorded answers by the same rule."""
    from habitat_control.shell.lab_phases import attempt_label

    proposed = next(
        (
            p for p in reversed(_recorded(runner, AttemptProposed))
            if p.step == index and p.layer == layer and p.candidate is not None
            and p.source is None
        ),
        None,
    )  # fmt: skip
    if proposed is None or proposed.candidate is None:
        return None
    screens = [
        s for s in _recorded(runner, ScreenRan)
        if s.step == index and s.attempt == proposed.attempt
    ]  # fmt: skip
    shown = next(
        (
            s for s in screens
            if s.candidate == proposed.candidate
            and (proposed.chosen is None or s.variant == proposed.chosen)
        ),
        None,
    )  # fmt: skip
    if shown is None:
        return None
    verdict = (
        shown.verdict.model_copy(update={"points": shown.points, "answers": shown.answers})
        if shown.verdict is not None
        else screen_step(shown.points, (shown.answers,), layer, least=screen_asks(runner.spec))[0]
    )
    said = Attempted(surface=proposed.surface, analysis=proposed.analysis, candidate=None)
    return Proposal(
        attempt=proposed.attempt, label=attempt_label(said) + route, round=proposed.round,
        spend=proposed.spend or SpendTotal(), episodes=proposed.episodes or 0,
        number=shown.variant, written=len(proposed.variants) or 1, candidate=proposed.candidate,
        verdict=verdict, positive=any(s.chosen for s in screens), whys=tuple(whys),
    )  # fmt: skip


def _measure(
    runner: "LabRunner",
    index: int,
    layer: LabLayer,
    agent: str,
    current: LabConfig,
    points: Sequence[ScreenPoint],
    held: "HeldOut | None",
    began: float,
    name: str,
    proposal: Proposal,
) -> None:
    """A proposed change measured and its step recorded. Design note 156 §3: a change positive
    at its screen is adopted when its visits carry it (a class loop's held-out tasks, with its
    canaries or its pinned set, design notes 158 and 159). A change copied from another run
    has no screen and goes to its visits on the quality route (B159.16)."""
    verdict = proposal.verdict
    chosen = proposal.candidate
    pieces = current.pieces(agent)
    changed = AgentPieces(
        context=chosen.context, harness=chosen.harness,
        option=pieces.option, curriculum=chosen.curriculum or pieces.curriculum,
    )  # fmt: skip
    candidate_config = current.with_pieces(agent, changed)
    note = variant_note(proposal.number, proposal.written)
    route: ScreenRoute | None = "quality" if verdict is None else verdict.route
    carried = (
        (
            _held_out(runner, index, layer, agent, current, candidate_config, held, route)
            if held is not None
            else _carried(runner, index, layer, agent, current, candidate_config, points, route)
        )
        if proposal.positive and route is not None
        else None
    )
    refused = carried is not None and not carried.adopted
    if verdict is None:
        outcome: StepOutcome = "not_confirmed" if refused or carried is None else "promoted"
        said = proposal.label
    else:
        outcome = "not_confirmed" if refused else _outcome(verdict, proposal.positive)
        said = f"{proposal.label}{note}: {verdict.reason}"
    runner.append(
        LabStepped(
            step=index, layer=layer, phase="planned", incumbent=current,
            candidate=candidate_config, paired=None, outcome=outcome,
            reasons=(
                said, *((carried.text,) if carried is not None else ()),
                *_refusals(proposal.whys),
            ),
            spend=proposal.spend, seconds=round(runner.clock() - began, 3),
            round=proposal.round, episodes=proposal.episodes, attempt=proposal.attempt,
            label=proposal.label, agent=agent, screen=verdict,
        )
    )  # fmt: skip
    runner.progress(f"{name} · {step_name(layer)}: {said}")


def _refusals(whys: Sequence[str]) -> tuple[str, ...]:
    """B144.31: each ask that proposed nothing, in words, in order."""
    return tuple(
        f"{REFUSED_BEFORE}, ask {n} of {CHANGE_ASKS}: {why}" for n, why in enumerate(whys, start=1)
    )


def _earlier(runner: "LabRunner", agent: str) -> tuple[str, ...]:
    """The agent's earlier loops' findings, which its learners read (findings carry over)."""
    return tuple(
        f"learning loop {r.loop}: {r.finding}"
        for r in _scenarios(runner).loop_history()
        if r.agent == agent
    )


# --- The run of the processes after an adoption (B143.14, B143.15) ----------------------------


def _after(
    runner: "LabRunner",
    plan: Plan,
    scoped: AgentExecutor,
    agent: str,
    start: StartRecord,
    config: LabConfig,
    adopted: Sequence[LabStepped],
    number: int,
    given: Sequence[ProcessesPlayed] = (),
) -> tuple[tuple[JourneyRecord, ...], tuple[int, ...]]:
    """Every scenario played once with the loop's configuration; suspected breaks settled by
    asks; a withdrawn intervention's run repeated without it, once. The final journeys and the
    steps withdrawn. Design note 159, step 3 (B159.69): `given` are the run's plays when its
    caller played them already (at once with the reference), in the order of `_after_works`."""
    recorded = {r.purpose: r for r in _recorded(runner, ScenariosRan)}
    after = recorded.get("after")
    if after is None:
        index = len(runner.state().steps)
        runner.append(
            LabStepStarted(
                step=index, layer="baseline", items=_visits(start.journeys), agent=agent,
                label="playing every scenario once with the loop's changes",
            )
        )  # fmt: skip
        runner.progress(f"{loop_name(number, agent, plan.stores[agent])}: playing every scenario")
        # Design note 157 §3 (B157.13): with reference plays, every play at once.
        played, *others = given or _at_once(
            runner, config, SCENARIOS, _after_works(runner, "after", number)
        )
        breaks = _settle(runner, scoped, agent, start, played.journeys, adopted, index)
        withdrawn = withdrawn_steps(breaks)
        checks = _checks(adopted, played.journeys, withdrawn)
        after = ScenariosRan(
            purpose="after", layout=SCENARIOS, config=config, journeys=played.journeys,
            seconds=played.seconds, step=index, breaks=breaks, checks=checks,
        )  # fmt: skip
        runner.append(after)
        if others:
            runner.append(
                PlaysRecorded(
                    purpose="after", layout=SCENARIOS, plays=tuple(p.journeys for p in others)
                )
            )
        runner.progress(f"the run after it: {journeys_line(played.journeys)}")
    withdrawn = withdrawn_steps(after.breaks)
    if not withdrawn:
        return after.journeys, ()
    repeat = recorded.get("repeat")
    if repeat is None:
        kept = [s for s in adopted if s.step not in withdrawn]
        without = _rebuilt(start.config, agent, kept)
        index = len(runner.state().steps)
        runner.append(
            LabStepStarted(
                step=index, layer="baseline", items=_visits(start.journeys), agent=agent,
                label="playing every scenario again without the withdrawn change",
            )
        )  # fmt: skip
        played, *others = _at_once(
            runner, without, SCENARIOS, _after_works(runner, "repeat", number)
        )
        repeat = ScenariosRan(
            purpose="repeat", layout=SCENARIOS, config=without, journeys=played.journeys,
            seconds=played.seconds, step=index, withdrawn=withdrawn,
            checks=_checks(kept, played.journeys, ()),
        )  # fmt: skip
        runner.append(repeat)
        if others:
            runner.append(
                PlaysRecorded(
                    purpose="repeat", layout=SCENARIOS, plays=tuple(p.journeys for p in others)
                )
            )
        runner.progress(
            f"the run repeated without steps {withdrawn}: {journeys_line(played.journeys)}"
        )
    return repeat.journeys, withdrawn


def _finding_label(shown: LabStepped | None, layer: LabLayer) -> str:
    """A step as the finding names it: its change, or, for a step that proposed nothing or
    failed, that outcome and its reason, never the change it was to make (the finding carries
    over to later loops' learners)."""
    if shown is None:
        return "nothing tried"
    asks = [r for r in shown.reasons if r.startswith(f"{REFUSED_BEFORE}, ask ")]
    if shown.screen is None and shown.outcome == "nothing_proposed" and len(asks) > 1:
        # B144.31: "nothing proposed in 3 asks (no operation; no change; ...)".
        whys = "; ".join(_clipped(r.split(": ", 1)[-1]) for r in asks)
        return f"nothing proposed in {len(asks)} asks ({whys})"
    if shown.screen is None and shown.outcome in ("nothing_proposed", "failed"):
        why = shown.reasons[0] if shown.reasons else (shown.label or "")
        word = "nothing proposed" if shown.outcome == "nothing_proposed" else "failed"
        if why.startswith((word, "not measurable")):
            # B144.23, B144.11: "nothing proposed: the lab runner could not answer (...)" and
            # "not measurable at its decisions: ..." say it all.
            return why
        return f"{word} ({why})" if why else word
    return shown.label or step_name(layer)


def _clipped(text: str, limit: int = 160) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _counted(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _visits(journeys: Sequence[JourneyRecord]) -> int:
    return sum(len(j.visits) for j in journeys)


def _checks(
    adopted: Sequence[LabStepped], journeys: Sequence[JourneyRecord], withdrawn: Sequence[int]
) -> tuple[PredictionCheck, ...]:
    return tuple(
        check
        for step in adopted
        if step.screen is not None and step.step not in withdrawn
        for check in prediction_checks(step.step, step.screen, journeys)
    )


def _rebuilt(start: LabConfig, agent: str, kept: Sequence[LabStepped]) -> LabConfig:
    """The loop's configuration with only the `kept` steps' changes, each applied in order by
    the pieces its layer changes."""
    pieces = start.pieces(agent)
    for step in kept:
        if step.candidate is None:
            continue
        theirs = step.candidate.pieces(agent)
        if step.layer == "model":
            pieces = pieces.model_copy(update={"option": theirs.option})
        elif step.layer == "harness":
            pieces = pieces.model_copy(update={"harness": theirs.harness})
        else:
            pieces = pieces.model_copy(
                update={"context": theirs.context, "curriculum": theirs.curriculum}
            )
    return start.with_pieces(agent, pieces)


def _settle(
    runner: "LabRunner",
    scoped: AgentExecutor,
    agent: str,
    start: StartRecord,
    after: Sequence[JourneyRecord],
    adopted: Sequence[LabStepped],
    index: int,
) -> tuple[BreakCheck, ...]:
    """B143.14: each suspected break's new failure decision asked of each adopted step's
    intervention against its own start; one that loses significantly is withdrawn."""
    found: list[BreakCheck] = []
    for journey, number, visit in suspected_breaks(start.journeys, after, agent):
        assert visit.failure is not None
        point = ScreenPoint(
            episode=visit.episode, department=visit.store, task_id=visit.task, seed=0,
            turn=visit.failure.turn, failure=True, run=visit.run, journey=journey.journey,
            visit=number, agent=agent,
        )  # fmt: skip
        verdicts: dict[int, ScreenVerdict] = {}
        withdrawn: list[int] = []
        for step in adopted:
            if step.candidate is None:
                continue
            screened = scoped.screen(
                _screen_ask(runner, index, step.incumbent.of_agent(agent),
                            [step.candidate.of_agent(agent)], [point], timed=False)
            )  # fmt: skip
            verdict = screen_verdict([point], screened.answers[0], step.layer)  # type: ignore[arg-type]
            verdicts[step.step] = verdict
            if verdict.p_worse < ALPHA:
                withdrawn.append(step.step)
        found.append(
            BreakCheck(
                journey=journey.journey, store=visit.store, point=point, verdicts=verdicts,
                withdrawn=tuple(withdrawn),
            )
        )  # fmt: skip
    return tuple(found)


def _checkpoint(runner: "LabRunner", plan: Plan, number: int) -> None:
    """B143.18: the configuration in effect plays the evaluation layout once; no decision
    reads it."""
    del plan
    if any(r.purpose == "checkpoint" for r in _since(runner, ScenariosRan)):
        return
    config = runner.state().incumbent
    assert config is not None
    index = len(runner.state().steps)
    start = next((r for r in _recorded(runner, ScenariosRan) if r.purpose == "start"), None)
    runner.append(
        LabStepStarted(
            step=index, layer="baseline", items=_visits(start.journeys) if start else 0,
            label="the checkpoint: the evaluation layout, once",
        )
    )  # fmt: skip
    runner.progress(f"learning loop {number}: the checkpoint on the evaluation layout")
    played = _scenarios(runner).processes(config, EVALUATION, f"processes-checkpoint-{number}")
    runner.append(
        ScenariosRan(
            purpose="checkpoint", layout=EVALUATION, config=config, journeys=played.journeys,
            seconds=played.seconds, step=index,
        )
    )  # fmt: skip
    runner.progress(f"the checkpoint: {journeys_line(played.journeys)}")


def stores_of(
    environment_agents: Mapping[str, str], teams: Mapping[str, Sequence[str]]
) -> dict[str, str]:
    """Each agent of the environment and the store it serves: a store's agent, or each seat
    of its team (front desk first)."""
    found: dict[str, str] = {}
    for store, agent in environment_agents.items():
        seats = teams.get(store)
        if seats:
            for seat in seats:
                found[seat] = store
        else:
            found[agent] = store
    return found


# --- After the chain stops: the final checkpoint (B144.19) ---------------------------------------


def _after_chain(runner: "LabRunner", plan: Plan, number: int, start: StartRecord) -> None:
    """B144.19: after the chain stops for the agents (or after the last seed's loop), the
    final checkpoint; the memory recorded when this run recorded none (the stop's run). No
    environment pass follows the stop: every loop has its environment step (B144.30)."""
    previous = _scenarios(runner).memory()
    mine = _recorded(runner, MemoryUpdated)
    memory = mine[-1] if mine else _refreshed(runner, plan, number, start.journeys, previous)
    if runner.spec.checkpoint_final:
        _final_checkpoint(runner, number, start)
    if not mine:
        _remember(runner, plan, number, _latest_journeys(runner, start), memory, None)


def _plays(
    runner: "LabRunner",
    number: int,
    purpose: ScenariosPurpose,
    config: LabConfig,
    work: str,
    layout: str = SCENARIOS,
) -> None:
    """Design note 154 §2 (B154.3, B154.23): a run of the processes a loop's pages read is
    played `plays` times in all; the plays after the first are recorded beside it, once.
    Design note 155 §4 (B155.7): the checkpoints too, on the evaluation layout."""
    more = runner.spec.plays - 1
    if more < 1:
        return
    # B159.47: the final checkpoint's plays are counted after the run's last resume.
    recorded = _since if purpose == "checkpoint" else _recorded
    if any(p.purpose == purpose for p in recorded(runner, PlaysRecorded)):
        return
    runner.progress(
        f"learning loop {number}: plays 2 to {runner.spec.plays} of the run of the processes "
        f"({purpose}), at once"
    )
    # Design note 157 (B157.18): the plays are in flight at once.
    works = [f"{work}-play{play}" for play in range(2, more + 2)]
    found = [p.journeys for p in _at_once(runner, config, layout, works)]
    runner.append(PlaysRecorded(purpose=purpose, layout=layout, plays=tuple(found)))
    runner.progress(
        f"the {purpose} run's other plays: "
        + "; ".join(journeys_line(journeys) for journeys in found)
    )


def _starting_checkpoint(runner: "LabRunner", number: int, start: StartRecord) -> None:
    """Design note 154 §1 (B154.1, B154.17): before the experiment's first loop ranks its
    agents, the baseline condition's configuration (the loop's start) plays the evaluation
    layout once, the reading the final checkpoint is compared with; only when the spec plays
    a checkpoint, and once."""
    spec = runner.spec
    if not (spec.checkpoint_final or spec.checkpoint_on):
        return
    if any(r.purpose == "starting_checkpoint" for r in _recorded(runner, ScenariosRan)):
        _plays(runner, number, "starting_checkpoint", start.config,
               "processes-starting-checkpoint", EVALUATION)  # fmt: skip
        return
    if spec.starting_checkpoint is not None:
        _named_checkpoint(runner, number, spec.starting_checkpoint, start)
        return
    index = len(runner.state().steps)
    runner.append(
        LabStepStarted(
            step=index, layer="baseline", items=_visits(start.journeys),
            label="the starting checkpoint: the evaluation layout, once, as the baseline condition",
        )
    )  # fmt: skip
    runner.progress(f"learning loop {number}: the starting checkpoint on the evaluation layout")
    _checkpoint_plays(runner, "starting_checkpoint", start.config,
                      "processes-starting-checkpoint", index)  # fmt: skip


def _checkpoint_plays(
    runner: "LabRunner", purpose: ScenariosPurpose, config: LabConfig, work: str, index: int
) -> None:
    """Design note 157 (B157.18): a checkpoint's `plays` on the evaluation layout, every play
    in flight at once: the first recorded as the checkpoint, the others beside it."""
    plays = runner.spec.plays
    works = [work, *(f"{work}-play{n}" for n in range(2, plays + 1))]
    played, *others = _at_once(runner, config, EVALUATION, works)
    runner.append(
        ScenariosRan(
            purpose=purpose, layout=EVALUATION, config=config, journeys=played.journeys,
            seconds=played.seconds, step=index,
        )
    )  # fmt: skip
    if others:
        runner.append(
            PlaysRecorded(
                purpose=purpose, layout=EVALUATION, plays=tuple(p.journeys for p in others)
            )
        )
    words = purpose.replace("_", " ")
    runner.progress(
        f"the {words}: " + "; ".join(journeys_line(p.journeys) for p in (played, *others))
    )


def _named_checkpoint(runner: "LabRunner", number: int, named: str, start: StartRecord) -> None:
    """Design note 157 §3 (B157.12, B157.3): the starting checkpoint and its plays copied from
    the run the spec names, which must have played the start's configuration; nothing is
    played."""
    log = _scenarios(runner).log_of(named)
    found = next(
        (
            e.payload for e in log
            if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "starting_checkpoint"
        ),
        None,
    )  # fmt: skip
    if found is None:
        raise StepFailedError(
            f"the spec's starting checkpoint names {named}, which recorded no starting "
            "checkpoint (design note 157)",
            SpendTotal(),
        )
    if found.config != start.config:
        raise StepFailedError(
            f"the spec's starting checkpoint names {named}, which was played with another "
            "configuration than the start's (design note 157)",
            SpendTotal(),
        )
    runner.append(
        ScenariosRan(
            purpose="starting_checkpoint", layout=found.layout, config=found.config,
            journeys=found.journeys, seconds=found.seconds, source=named,
        )
    )  # fmt: skip
    more = plays_of(log, "starting_checkpoint")
    if more:
        runner.append(
            PlaysRecorded(
                purpose="starting_checkpoint", layout=found.layout, plays=more, source=named
            )
        )
    runner.progress(
        f"learning loop {number}: the starting checkpoint, {1 + len(more)} plays copied from "
        f"{named}: " + "; ".join(journeys_line(p) for p in (found.journeys, *more))
    )


def _reference(runner: "LabRunner", number: int, start: StartRecord) -> None:
    """Design note 157 §3 (B157.10): before the first loop ranks, the start played until it
    has the spec's reference plays, every missing play at once, recorded with the start's
    plays and as the reference; once."""
    works = reference_works(runner, start)
    if works is None:
        return
    if works:
        runner.progress(
            f"learning loop {number}: the reference, {len(works)} more plays of its start at "
            f"once, for {runner.spec.reference_plays or 0} in all"
        )
    record_reference(runner, start, _at_once(runner, start.config, SCENARIOS, works))


def reference_works(runner: "LabRunner", start: StartRecord) -> list[str] | None:
    """The works of the reference's plays still to be played on the start's configuration;
    none when the run holds its reference: recorded before, or copied here from the run the
    spec names or from the record (B158.3, B159.48)."""
    if _recorded(runner, ReferenceRecorded):
        return None
    if runner.spec.reference_from:
        _named_reference(runner, runner.spec.reference_from, start)
        return None
    want = runner.spec.reference_plays or 0
    if _recorded_reference(runner, start, want):
        return None
    have = _start_plays(runner, start)
    harness = runner.spec.harness
    if harness is not None and harness.check is not None:
        # Design note 162 §2: a shorter reference of this start in the record is not played
        # again: its plays are copied as the start's, and only the others are played.
        have = _partial_reference(runner, start, have, want)
    return [f"processes-baseline-play{n}" for n in range(len(have) + 1, want + 1)]


def _partial_reference(
    runner: "LabRunner",
    start: StartRecord,
    have: tuple[tuple[JourneyRecord, ...], ...],
    want: int,
) -> tuple[tuple[JourneyRecord, ...], ...]:
    """The start's plays with the longest reference the record holds for this start's
    configuration and baseline condition, when it is longer than what the run has and shorter
    than the spec asks: copied as the start's plays, once, its source named."""
    found = max(
        measured_like(_scenarios(runner).recorded_measurements(), start),
        key=lambda m: len(m.reference), default=None,
    )  # fmt: skip
    if found is None or not len(have) < len(found.reference) < max(want, 1):
        return have
    held = found.reference_run or found.run
    runner.append(
        PlaysRecorded(purpose="start", layout=SCENARIOS, plays=found.reference[1:], source=held)
    )
    runner.progress(
        f"the reference: {len(found.reference)} plays of this start copied from {held}; "
        f"{want - len(found.reference)} more are played"
    )
    return (start.journeys, *found.reference[1:])


def record_reference(
    runner: "LabRunner", start: StartRecord, played: Sequence[ProcessesPlayed]
) -> None:
    """B157.10: the reference recorded: the start's plays and the plays just played."""
    have = _start_plays(runner, start)
    new = tuple(p.journeys for p in played)
    if new:
        runner.append(PlaysRecorded(purpose="start", layout=SCENARIOS, plays=(*have[1:], *new)))
    plays = (*have, *new)
    runner.append(ReferenceRecorded(layout=SCENARIOS, plays=plays))
    runner.progress(
        f"the reference, {len(plays)} plays of the start: "
        + "; ".join(journeys_line(p) for p in plays)
    )


def _named_reference(runner: "LabRunner", named: str, start: StartRecord) -> None:
    """Design note 158 §8 (B158.3, B158.11): the reference plays of a named run of the same
    start, copied as the start's plays and as the reference, once; none is played. A run that
    recorded no reference, or whose start another configuration played, fails the loop before
    its survey."""
    log = _scenarios(runner).log_of(named)
    found = reference_of(log)
    if not found:
        raise StepFailedError(f'"{named}" recorded no reference (design note 158)', SpendTotal())
    first = next(
        (e.payload for e in log
         if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "start"),
        None,
    )  # fmt: skip
    if first is None or first.config != start.config:
        raise StepFailedError(
            f'"{named}" was played with another configuration than the start\'s (design note 158)',
            SpendTotal(),
        )
    plays = (start.journeys, *found[1:])
    runner.append(PlaysRecorded(purpose="start", layout=SCENARIOS, plays=found[1:], source=named))
    runner.append(ReferenceRecorded(layout=SCENARIOS, plays=plays, source=named))
    runner.progress(f"the reference, {len(plays)} plays of the start, copied from {named}")


def _recorded_reference(runner: "LabRunner", start: StartRecord, want: int) -> bool:
    """Design note 159, the open items (B159.48): the reference of the newest run in the
    record whose start configuration and baseline condition version are the experiment's, of
    at least the spec's plays, copied as the start's plays and as the reference, its source
    named; whether one was found. None is played then."""
    found = next(
        (
            m for m in measured_like(_scenarios(runner).recorded_measurements(), start)
            if len(m.reference) >= max(want, 1)
        ),
        None,
    )  # fmt: skip
    if found is None:
        return False
    plays = (start.journeys, *found.reference[1:])
    held = found.reference_run or found.run
    runner.append(
        PlaysRecorded(purpose="start", layout=SCENARIOS, plays=found.reference[1:], source=held)
    )
    runner.append(ReferenceRecorded(layout=SCENARIOS, plays=plays, source=held))
    runner.progress(
        f"the reference, {len(plays)} plays of the start, copied from {held}, the newest "
        "run in the record of this start's configuration and baseline condition"
    )
    return True


def _at_once(
    runner: "LabRunner", config: LabConfig, layout: str, works: Sequence[str]
) -> list[ProcessesPlayed]:
    """Design note 157 (B157.10, B157.13, B157.18): runs of the processes in flight at once,
    in the order of `works`."""
    executor = _scenarios(runner)
    if not works:
        return []
    if len(works) == 1:
        return [executor.processes(config, layout, works[0])]

    def play(work: str) -> ProcessesPlayed:
        return executor.processes(config, layout, work)

    with ThreadPoolExecutor(max_workers=len(works)) as pool:
        return list(pool.map(play, works))


def _after_works(runner: "LabRunner", purpose: str, number: int) -> list[str]:
    """The run after an adoption's works (or its repeat's): one, or with reference plays every
    play's, named as `_plays` names them."""
    first = f"processes-{purpose}-{number}"
    if not runner.spec.reference_plays:
        return [first]
    return [first, *(f"{first}-play{n}" for n in range(2, runner.spec.plays + 1))]


def _check(
    runner: "LabRunner", number: int, start: StartRecord, adopted: Sequence[LabStepped]
) -> LoopChecked | None:
    """Design note 157 §3 (B157.14 to B157.16): the loop's last run of the processes, every
    play, against the reference, visit by visit; a visit broken that the loop's start did not
    already read broken reverts every step the loop adopted. Once; none without a reference."""
    done = _recorded(runner, LoopChecked)
    if done:
        return done[-1]
    log = runner.store.read()
    reference = reference_of(log)
    ended = [r for r in _recorded(runner, ScenariosRan) if r.purpose in ("after", "repeat")]
    if not reference or not ended:
        return None
    last = ended[-1]
    verdicts = visit_verdicts(reference, (last.journeys, *plays_of(log, last.purpose)))
    already = visit_verdicts(reference, _start_plays(runner, start))
    broken = broken_visits(verdicts, already)
    checked = LoopChecked(
        loop=number, verdicts=verdicts, broken=broken,
        reverted=tuple(s.step for s in adopted) if broken else (),
    )  # fmt: skip
    runner.append(checked)
    if broken:
        runner.progress(
            f"learning loop {number}, against the start: {_broken_words(broken)}: the loop is "
            "reverted"
        )
    else:
        runner.progress(
            f"learning loop {number}, against the start: no visit broken in {len(verdicts)} visits"
        )
    return checked


def _broken_words(broken: Sequence[VisitVerdict]) -> str:
    """The broken visits in words: "the travel abroad's Airline visit, 0 of 3 against 10 of 10
    (broken, p 0.003 lower)"."""
    found: list[str] = []
    for verdict in broken:
        scenario, _, store = verdict.visit.partition("/")
        # B162.29: a process's words may begin with their own article ("the shopping trip").
        process = SCENARIO_WORDS.get(scenario, scenario).removeprefix("the ")
        where = f"the {process}'s {store_word(store)} visit"
        found.append(f"{where}, {verdict_words(verdict)}")
    return "; ".join(found)


def _room(runner: "LabRunner", minutes: float) -> bool:
    """Whether `minutes` of work and the final checkpoint end by the deadline (always without
    one)."""
    until = _until(runner)
    if until is None:
        return True
    # Design note 155 §4: the final checkpoint is played `plays` times; note 156 §4 (D4): as
    # long as the longest run of the processes recorded; note 157 (B157.18): its plays are in
    # flight at once, so that length once.
    final = _final_minutes(runner) if runner.spec.checkpoint_final else 0.0
    return runner.clock() + (minutes + final) * 60 <= deadline_of(until)


def _final_minutes(runner: "LabRunner") -> float:
    """Design note 156 §4 (D4, B156.18): a final checkpoint's minutes a play: the longest run
    of the processes this run's log holds (each first play's seconds, each other play's
    longest journey, the start's copied plays included), at least the 35 assumed."""
    played = [r.seconds / 60 for r in _recorded(runner, ScenariosRan) if r.seconds]
    played += [
        max((j.seconds or 0.0) for j in play) / 60
        for record in _recorded(runner, PlaysRecorded)
        for play in record.plays
        if play
    ]
    return final_checkpoint_minutes(played)


def _diagnosis_journeys(
    plays: Sequence[Sequence[JourneyRecord]], failures: Sequence[ScreenPoint]
) -> tuple[JourneyRecord, ...]:
    """Design note 156 §1: the journeys the learners' diagnosis reads: the start's first play,
    and each later play's journeys that hold one of the loop's failure points."""
    if not plays:
        return ()
    episodes = {p.episode for p in failures}
    later = (
        journey
        for play in plays[1:]
        for journey in play
        if any(v.episode in episodes for v in journey.visits)
    )
    return (*plays[0], *later)


def _start_plays(runner: "LabRunner", start: StartRecord) -> tuple[tuple[JourneyRecord, ...], ...]:
    """Design note 156 §1: every play of the loop's start: its first, then the plays recorded
    beside it (played by the first loop, or copied from the start's source)."""
    found = [p.plays for p in _recorded(runner, PlaysRecorded) if p.purpose == "start"]
    # Design note 157 §3 (B157.10): the last, which holds the reference's top-up.
    return (start.journeys, *(found[-1] if found else ()))


def variant_note(number: int, written: int) -> str:
    """B156.20: the chosen variant's words, numbered among every variant its step wrote (one that
    wrote no change still counts); nothing when the step wrote one."""
    return f" (variant {number} of {written})" if written > 1 else ""


def _carried(
    runner: "LabRunner",
    index: int,
    layer: LabLayer,
    agent: str,
    incumbent: LabConfig,
    candidate: LabConfig,
    points: Sequence[ScreenPoint],
    route: ScreenRoute,
) -> ReplayVerdict | None:
    """Design note 156 §3 (B156.8 to B156.14): a positive step replayed on the visits its
    failure points target, `visit_replays` times with the change and as many without, both
    arms together; none when the spec replays no visit or the step targets no failing visit
    (B156.12). A loop resumed after the replays reads them for the same candidate."""
    replays = runner.spec.visit_replays
    # Design note 157 §1 (B157.8): one target, the most reproducible.
    targets = replay_target(points)
    if not replays or not targets:
        return None
    recorded = next(
        (
            r for r in _recorded(runner, VisitsReplayed)
            if r.step == index and r.layer == layer and r.candidate == candidate
        ),
        None,
    )  # fmt: skip
    if recorded is None:
        where = ", ".join(
            f"{SCENARIO_WORDS.get(t.scenario, t.scenario)}'s {store_word(t.store)} visit"
            for t in targets
        )
        runner.progress(
            f"{step_name(layer)}: replaying {where} {replays} times with the change and "
            f"{replays} times without"
        )
        # Design note 159 §8 (B159.7): the work names the change, so a step run again reads
        # the replays graded under it and plays only the others.
        changed, unchanged = _scenarios(runner).replay_visits(
            [candidate, incumbent],
            targets,
            replays,
            f"replays-{index}-{candidate_digest(candidate)}",
        )
        # Design note 157 §2: the margin is the spec's efficiency saving.
        verdict = replay_verdict(
            [v for target in changed for v in target],
            [v for target in unchanged for v in target],
            route,
            margin=runner.spec.policy.efficiency.min_saving,
        )
        recorded = VisitsReplayed(
            step=index, layer=layer, agent=agent, candidate=candidate, targets=tuple(targets),
            changed=changed, unchanged=unchanged, verdict=verdict,
        )  # fmt: skip
        runner.append(recorded)
    runner.progress(f"{step_name(layer)}: {recorded.verdict.text}")
    return recorded.verdict


# Design note 157 §4: the plays of the evaluation layout a model option is tried in.
MODEL_PLAYS = 5


def _model_trial(
    runner: "LabRunner", index: int, agent: str, candidate: LabConfig, floor: str
) -> ModelTried:
    """Design note 157 §4 (B157.22): a models step's option played `MODEL_PLAYS` times on the
    evaluation layout, every play at once, and read visit by visit against the starting
    checkpoint's plays of the run the spec names (the noise floor), by §5's rule. Recorded
    once; a step resumed after it reads it for the same candidate."""
    recorded = next(
        (
            t for t in _recorded(runner, ModelTried)
            if t.step == index and t.agent == agent and t.candidate == candidate
        ),
        None,
    )  # fmt: skip
    if recorded is not None:
        return recorded
    log = _scenarios(runner).log_of(floor)
    first = next(
        (
            e.payload for e in log
            if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "starting_checkpoint"
        ),
        None,
    )  # fmt: skip
    if first is None:
        raise StepFailedError(
            f"the spec's starting checkpoint names {floor}, which recorded no starting "
            "checkpoint (design note 157)",
            SpendTotal(),
        )
    noise = (first.journeys, *plays_of(log, "starting_checkpoint"))
    runner.progress(
        f"{step_name('model')}: trying the option on the evaluation layout, {MODEL_PLAYS} plays "
        f"at once, against the {len(noise)} of {floor}"
    )
    works = [f"model-trial-{index}-play{n}" for n in range(1, MODEL_PLAYS + 1)]
    plays = tuple(p.journeys for p in _at_once(runner, candidate, EVALUATION, works))
    verdicts = visit_verdicts(noise, plays)
    trial = ModelTried(
        step=index, agent=agent, candidate=candidate, floor=floor, plays=plays,
        verdicts=verdicts, broken=broken_visits(verdicts),
    )  # fmt: skip
    runner.append(trial)
    runner.progress(f"{step_name('model')}: {_trial_words(trial)}")
    return trial


def _trial_words(trial: ModelTried) -> str:
    """B157.22: a model option's trial in words: "on the evaluation layout, 5 plays against the
    10 of <run>: no visit broken" or the broken visits with counts and p, "not adopted"."""
    floor = trial.verdicts[0].before_plays if trial.verdicts else 0
    said = (
        f"on the evaluation layout, {len(trial.plays)} plays against the {floor} of {trial.floor}"
    )
    if not trial.broken:
        return f"{said}: no visit broken"
    return f"{said}: broken at {_broken_words(trial.broken)}: not adopted"


def _final_checkpoint(runner: "LabRunner", number: int, start: StartRecord) -> None:
    """B144.19: the configuration in effect plays the evaluation layout once, which no
    decision reads; skipped, saying so, only when it would end after the deadline."""
    # Design note 159 (B159.47): the final checkpoint a stop played before the run was resumed
    # stays as a record; the chain's end plays its own, under a work of its own so that no
    # journey of the earlier one is kept in its place (B154.12).
    resumes = len(_recorded(runner, ChainResumed))
    work = f"processes-final-{number}" + (f"-resumed{resumes}" if resumes else "")
    done = next((r for r in _since(runner, ScenariosRan) if r.purpose == "checkpoint"), None)
    if done is not None:
        _plays(runner, number, "checkpoint", done.config, work, EVALUATION)
        return
    if not _room(runner, 0.0):
        runner.progress("the final checkpoint is skipped: it would end after the deadline")
        return
    config = _in_effect(runner, start)
    index = len(runner.state().steps)
    runner.append(
        LabStepStarted(
            step=index, layer="baseline", items=_visits(start.journeys),
            label="the final checkpoint: the evaluation layout, once",
        )
    )  # fmt: skip
    runner.progress(f"learning loop {number}: the final checkpoint on the evaluation layout")
    _checkpoint_plays(runner, "checkpoint", config, work, index)


# --- Design note 158: learning a failure class, not a task --------------------------------------

# B158.19: what a class loop's learners are told about where their change is measured.
HELD_OUT_WORDS: Final = (
    "the change is measured on tasks of this class you have not seen (held out), and on tasks "
    "the agent passed (canaries); a change that only fixes the tasks you read scores nothing"
)
LEAK_RULE: Final = (
    "a change that names any of your tasks' identifiers, names, places, dates or amounts is "
    "refused before it is measured"
)
LEAKED: Final = "carries its learning tasks' specifics"
# B158.5: a step stops after this many changes refused for their specifics.
LEAK_ASKS: Final = 2
# The hypotheses of a fixed class, one per writing step (context, harness, environment).
CLASS_HYPOTHESES: Final = (
    "write the procedure that keeps the agent out of this class on any task of its department",
    "add the capability or the guard that keeps the agent out of this class",
    "train on variants of the class's learning tasks that call for the right decision",
)


@dataclass(frozen=True, slots=True)
class HeldOut:
    """B158.20, B158.21: where a class loop's step is measured: its held-out tasks' visits as
    replay targets and their replays a side, its canary tasks' visits and theirs, and what
    the learners are told of it."""

    targets: tuple[VisitTarget, ...]
    replays: int
    canaries: tuple[VisitTarget, ...]
    canary_replays: int
    # Design note 159 §6 (B159.14): the pinned set's visits, their replays a side and the
    # margin; the margin is none for a spec without a pinned set, which replays its canaries.
    pinned: tuple[VisitTarget, ...] = ()
    pinned_replays: int = 0
    margin: float | None = None


@dataclass(frozen=True, slots=True)
class Surveyed:
    """What the survey and the pinned set read of a spec: a class spec's (design note 158) or
    a harness spec's (design note 159, step 3): the agents surveyed, the survey's size an
    agent, the run a survey is copied from, and the pinned set."""

    agents: tuple[str, ...]
    survey: int
    survey_from: str | None
    pinned: PinnedSpec | None
    # Design note 159, step 3: the harness plays an agent's pinned set when a change set of
    # its own has passed its trial, in whichever loop that is.
    lazy: bool = False


def screens(spec: LabSpec) -> bool:
    """Design note 166 (B166.9): whether the spec sets `harness.screen`."""
    return spec.harness is not None and spec.harness.screen is not None


def recorded_replays(runner: "LabRunner", incumbent: LabConfig) -> list[VisitsReplayed]:
    """Design note 166, part 2 (B166.10): the replays whose arm without the change played
    `incumbent`, the most recent first: this run's own, those of its chain's earlier runs
    that started from the same configuration, then those of the record's other runs of the
    same start configuration and baseline condition version (B159.48's rule,
    `measured_like`). None unless `incumbent` is this run's start configuration: only that
    one is known to be what a recorded arm played."""
    own = next((r for r in _recorded(runner, ScenariosRan) if r.purpose == "start"), None)
    if own is None or own.config != incumbent:
        return []
    executor = _scenarios(runner)
    found = list(reversed(_recorded(runner, VisitsReplayed)))
    for _, log in executor.chain_logs():
        theirs = measurements_of("", log)
        if theirs is not None and theirs.config == incumbent:
            found.extend(reversed(theirs.replays))
    if own.source:
        for measured in executor.recorded_measurements():
            if measured.config == incumbent and measured.baseline == own.source:
                found.extend(reversed(measured.replays))
    return found


def replay_arms(
    runner: "LabRunner",
    candidate: LabConfig,
    incumbent: LabConfig,
    targets: Sequence[VisitTarget],
    replays: int,
    work: str,
    held: Sequence[VisitsReplayed] | None = None,
) -> tuple[
    tuple[tuple[VisitRecord, ...], ...], tuple[tuple[VisitRecord, ...], ...], tuple[str, ...]
]:
    """How a measurement replays a pair: the replays of `targets` with the change and
    without it, and the runs the arm without the change was read from (none: it was played).

    Design note 166, part 2 (B166.10, B166.11): under `harness.screen` the arm without the
    change is read from the record (`held`, else `recorded_replays`) when it holds enough
    plays of every target by the same configuration, and the changed arm alone is played;
    otherwise both are played. Without `harness.screen`, design note 165's pair (B165.2):
    the arm played ahead when there is one."""
    executor = _scenarios(runner)
    if not screens(runner.spec):
        changed, unchanged = replay_pair(
            runner.ahead, executor, candidate, incumbent, targets, replays, work
        )
        return changed, unchanged, ()
    records = recorded_replays(runner, incumbent) if held is None else held
    read = recorded_arm(targets, replays, records)
    if read is None:
        changed, unchanged = executor.replay_visits([candidate, incumbent], targets, replays, work)
        return changed, unchanged, ()
    unchanged, runs = read
    runner.progress(
        f"the arm without the change, {len(targets)} tasks {replays} times, is read from the "
        f"record ({', '.join(runs)}) and not played"
    )
    (changed,) = executor.replay_visits([candidate], targets, replays, work)
    return changed, unchanged, runs


def surveyed_spec(spec: LabSpec) -> Surveyed:
    """The spec's survey and pinned set, whichever of `classes` and `harness` names them."""
    if spec.harness is not None:
        found = spec.harness
        return Surveyed(found.agents, found.survey, None, found.pinned, lazy=True)
    classes = spec.classes
    assert classes is not None
    return Surveyed(classes.agents, classes.survey, classes.survey_from, classes.pinned)


def _class_agents(runner: "LabRunner", plan: Plan, note: int = 158) -> None:
    """B158.1, B159.50: every agent a class spec or a harness spec names is seated alone at a
    store of the environment; otherwise the loop fails before anything is played."""
    for agent in surveyed_spec(runner.spec).agents:
        store = plan.stores.get(agent)
        if store is None or sum(1 for s in plan.stores.values() if s == store) > 1:
            raise StepFailedError(
                f'"{agent}" is not an agent seated alone at a store of the environment (design '
                f"note {note})",
                SpendTotal(),
            )


def latest_surveys(
    logs: Sequence[tuple[str, Log]],
) -> tuple[str, tuple[SurveyRecorded, ...]] | None:
    """B158.9: the surveys of the chain's newest run that recorded any (`logs` newest first),
    with its name."""
    for name, log in logs:
        found = tuple(e.payload for e in log if isinstance(e.payload, SurveyRecorded))
        if found:
            return name, found
    return None


def _survey(
    runner: "LabRunner", plan: Plan, number: int, start: StartRecord
) -> dict[str, SurveyRecorded]:
    """Design note 158 §2 (B158.7 to B158.11): each named agent's survey, once: copied from the
    named run or the chain's earlier run, else played, every agent's visits in flight at once
    and each agent's recorded as it ends (so a resumed run plays only the agents it lacks)."""
    classes = surveyed_spec(runner.spec)
    have = {s.agent: s for s in _recorded(runner, SurveyRecorded)}
    missing = [a for a in classes.agents if a not in have]
    if not missing:
        return have
    executor = _scenarios(runner)
    first = runner.seed == runner.spec.seeds[0]
    if first:
        # Design note 159 (B159.46): the partitions of each named agent's department's train
        # tasks that have none, before the first survey.
        executor.assign_partitions(
            tuple(dict.fromkeys(plan.stores[a] for a in classes.agents)), runner.spec.seeds[0]
        )
    copied: tuple[str, tuple[SurveyRecorded, ...]] | None = None
    if classes.survey_from:
        copied = (classes.survey_from, tuple(
            e.payload for e in executor.log_of(classes.survey_from)
            if isinstance(e.payload, SurveyRecorded)
        ))  # fmt: skip
    elif runner.seed != runner.spec.seeds[0]:
        copied = latest_surveys(executor.chain_logs())
    if copied is not None:
        source, surveys = copied
        by_agent = {s.agent: s for s in surveys}
        lacking = [a for a in missing if a not in by_agent]
        if lacking:
            raise StepFailedError(
                f'"{source}" recorded no survey of {", ".join(lacking)} (design note 158)',
                SpendTotal(),
            )
        for agent in missing:
            record = by_agent[agent].model_copy(update={"source": source})
            runner.append(record)
            have[agent] = record
        runner.progress(f"learning loop {number}: the survey, copied from {source}")
        return have
    seed = runner.spec.seeds[0]

    def drawn(agent: str) -> tuple[str, ...]:
        train, left_out = executor.survey_tasks(agent, plan.stores[agent])
        return survey_draw(train, left_out, classes.survey, seed)

    tasks_of = {agent: drawn(agent) for agent in missing}
    # Design note 159, the open items (B159.48): an agent's survey is copied from the newest
    # run in the record that recorded one for this start's configuration and baseline
    # condition version and the same tasks, its source named; an agent with none is played.
    like = measured_like(executor.recorded_measurements(), start) if first else ()
    for agent in tuple(missing):
        found = next(
            (
                (m.run, s) for m in like for s in m.surveys
                if s.agent == agent and s.config == start.config and s.tasks == tasks_of[agent]
            ),
            None,
        )  # fmt: skip
        if found is None:
            continue
        record = found[1].model_copy(update={"source": found[0]})
        runner.append(record)
        have[agent] = record
        missing.remove(agent)
        runner.progress(
            f"learning loop {number}: the survey of {agent.title()}, copied from {found[0]}, "
            "the newest run in the record of this start's configuration and the same tasks"
        )
    if not missing:
        return have

    def one(agent: str) -> SurveyRecorded:
        store = plan.stores[agent]
        tasks = tasks_of[agent]
        began = runner.clock()
        visits = executor.survey_visits(start.config, agent, store, tasks, f"survey-{agent}")
        # B159.48: the configuration it was played on, so that a later experiment can read it.
        return SurveyRecorded(
            agent=agent, store=store, tasks=tasks, visits=visits,
            seconds=round(runner.clock() - began, 3), config=start.config,
        )  # fmt: skip

    runner.progress(
        f"learning loop {number}: the survey, each of {', '.join(missing)}'s train tasks played "
        "alone, all at once"
    )
    with ThreadPoolExecutor(max_workers=len(missing)) as pool:
        futures = [pool.submit(one, agent) for agent in missing]
        for done in as_completed(futures):
            record = done.result()
            runner.append(record)
            have[record.agent] = record
            passed = sum(1 for v in record.visits if v.outcome == "pass")
            runner.progress(
                f"the survey of {record.agent.title()}: passed {passed} of {len(record.visits)} "
                f"tasks; {_class_kinds(record)}"
            )
    return have


def _class_kinds(record: SurveyRecorded) -> str:
    """A survey's failures by kind in words: "failed: 4 wrong write, 3 transfer"."""
    counts: dict[str, int] = {}
    for visit in record.visits:
        found = candidate_classes((visit,), record.agent, (), 1)
        for c in found:
            counts[c.kind] = counts.get(c.kind, 0) + 1
    said = ", ".join(
        f"{n} {k.replace('_', ' ')}" for k, n in sorted(counts.items(), key=lambda kv: -kv[1])
    )
    return f"failed: {said}" if said else "no located failure"


def _used_tasks(runner: "LabRunner", agent: str) -> set[str]:
    """B158.12: the tasks the agent's earlier loops (in the chain, and this run's earlier
    classes) learned from or held out."""
    used: set[str] = set()
    named = [
        e.payload for _, log in _scenarios(runner).chain_logs() for e in log
        if isinstance(e.payload, ClassNamed)
    ]  # fmt: skip
    for record in named:
        found = record.failure_class
        if found.agent == agent:
            used.update(found.learning)
            used.update(found.held_out)
    return used


def _class_turn(
    runner: "LabRunner", plan: Plan, number: int
) -> tuple[tuple[AgentRank, ...], str | None, str]:
    """B158.17: loop `number`'s agent: the spec's agents in turn, one without a candidate class
    skipped; the ranking's words."""
    classes = runner.spec.classes
    assert classes is not None
    surveys = {s.agent: s for s in _recorded(runner, SurveyRecorded)}
    ranks: list[AgentRank] = []
    holding: set[str] = set()
    for agent in classes.agents:
        survey = surveys[agent].visits
        used = _used_tasks(runner, agent)
        # Design note 159 (B159.46): a class needs two tasks in the held-out partition.
        parts = _scenarios(runner).partitions(agent, plan.stores[agent])
        found = candidate_classes(survey, agent, used, classes.least, parts)
        open_ = [t for t in failed_tasks(survey, agent) if t not in used]
        if found:
            holding.add(agent)
        ranks.append(
            AgentRank(
                agent=agent, store=plan.stores[agent], failures=len(open_),
                set_aside=not found,
                why=(
                    f"{len(open_)} failed survey tasks no earlier loop used; candidate classes: "
                    + "; ".join(f"{c.kind.replace('_', ' ')} ({len(c.tasks)})" for c in found)
                    if found
                    else f"no class of {classes.least} or more failed survey tasks left"
                ),
            )
        )  # fmt: skip
    chosen = agent_turn(classes.agents, number, holding)
    if chosen is None:
        return tuple(ranks), None, "no agent has a failure class left"
    return (
        tuple(ranks),
        chosen,
        f"design note 158: the agents take turns; learning loop {number} is {chosen.title()}'s",
    )


def class_dossier(
    agent: str,
    store: str,
    survey: SurveyRecorded,
    used: Collection[str],
    least: int,
    history: Sequence[AgentLoopFinished],
    turns: Mapping[str, Sequence[str]],
    partitions: Mapping[str, str] = NO_PARTITIONS,
) -> tuple[str, ...]:
    """B158.16: what the planner reads in a class loop: the agent's survey, each failed visit
    with its kind, ending and located decision (and the turns before it), the tasks earlier
    loops used, the candidate classes, and the agent's earlier loops' findings. B159.46: with
    partitions, the failed tasks in the held-out partition, of which a class needs two."""
    visits = survey.visits
    failed = [v for v in visits if candidate_classes((v,), agent, (), 1)]
    passed = [v for v in visits if v.outcome == "pass"]
    lines = [
        f"This learning loop learns one failure class of one agent: {agent.title()} at the "
        f"{store_word(store)}, at one step, the layer you name.",
        f"The survey: {agent.title()} played {len(visits)} of its department's train tasks alone, "
        f"once each, without hand-over notes: {len(passed)} passed, {len(failed)} failed with a "
        "located failure.",
        "Each failed task (task id: kind; the located decision):",
    ]
    for visit in failed:
        kind = candidate_classes((visit,), agent, (), 1)[0].kind
        where = visit.failure.turn.text if visit.failure is not None else (
            f"ended by {visit.ending}" if visit.ending else ""
        )  # fmt: skip
        lines.append(f"- task {visit.task}: {kind.replace('_', ' ')}; {where}")
        for turn in turns.get(visit.episode, ())[-6:]:
            lines.append(f"  - {turn}")
    lines.append(f"Tasks passed: {', '.join(v.task for v in passed) or 'none'}.")
    if used:
        lines.append(f"Tasks earlier loops used (name none of them): {', '.join(sorted(used))}.")
    held = partition_tasks([v.task for v in failed], partitions)[1]
    if partitioned([v.task for v in failed], partitions):
        lines.append(
            f"Failed tasks in the held-out partition: {', '.join(held) or 'none'}. A class is "
            f"measured on its tasks among them: it needs at least {LEAST_HELD_OUT} of them, and "
            "one task that is not."
        )
    candidates = candidate_classes(visits, agent, used, least, partitions)
    lines.append(
        f"Candidate classes by located kind (at least {least} tasks): "
        + ("; ".join(f"{c.kind.replace('_', ' ')}: {', '.join(c.tasks)}" for c in candidates)
           or "none")
        + ". You may name one of these, or a class across kinds."
    )  # fmt: skip
    for record in history:
        if record.agent == agent:
            lines.append(f"{agent.title()}'s learning loop {record.loop}: {record.finding}")
    return tuple(lines)


def _class(
    runner: "LabRunner",
    number: int,
    agent: str,
    store: str,
    survey: SurveyRecorded,
    scoped: AgentExecutor,
) -> ClassNamed:
    """B158.13 to B158.16: the loop's failure class, recorded once with its plan: the
    planner's when it passes every check, else the fixed class."""
    recorded = [c for c in _recorded(runner, ClassNamed) if c.loop == number]
    if recorded:
        return recorded[-1]
    classes = runner.spec.classes
    assert classes is not None
    executor = _scenarios(runner)
    if classes.change_from:
        # Design note 159 §6 (B159.16): the named run's class and its plan, copied; no planner.
        theirs, their_plan, _ = _change_source(runner, agent)
        copied = ClassNamed(
            loop=number, failure_class=theirs.failure_class, source=classes.change_from
        )
        runner.append(their_plan.model_copy(update={"loop": number}))
        runner.append(copied)
        runner.progress(
            f"{loop_name(number, agent, store)}: the class of {classes.change_from}, copied: "
            f'"{theirs.failure_class.statement}"'
        )
        return copied
    visits = survey.visits
    used = _used_tasks(runner, agent)
    # Design note 159 (B159.46): the partition of each of the department's tasks that has one.
    parts = executor.partitions(agent, store)
    candidates = candidate_classes(visits, agent, used, classes.least, parts)
    history = executor.loop_history()
    turns = {v.episode: scoped.visit_turns(v) for v in visits if v.failure is not None}
    lines = class_dossier(agent, store, survey, used, classes.least, history, turns, parts)
    index = len(runner.state().steps)
    runner.append(
        LabStepStarted(
            step=index, layer="baseline", items=0, agent=agent,
            label="the planner names the loop's failure class",
        )
    )  # fmt: skip
    ask = LoopAsk(
        loop=number, phase="prompt", attempts=len(PLANNED_STEPS), dossier=lines, step=index,
        steps=PLANNED_STEPS, classes=classes.least,
    )  # fmt: skip
    answer = _planned(runner, scoped, ask)
    writing = _writing(runner.spec)
    choice = answer.failure_class
    discarded = answer.discarded
    statement = kind = reason = ""
    tasks: tuple[str, ...] = ()
    layer: LabLayer | None = None
    source: str = "fixed"
    if choice is not None and not discarded:
        by_task = {v.task: v for v in visits}
        named = [by_task[t] for t in choice.tasks if t in by_task]
        texts, allowed = executor.leak_texts(named) if named else ((), "")
        why = checked_class(
            choice.statement, choice.tasks, choice.layer, visits, agent, used, classes.least,
            writing, specifics(texts, allowed), parts,
        )  # fmt: skip
        if why is None:
            statement, kind, reason, source = choice.statement, "planner", choice.reason, "planner"
            tasks = tuple(dict.fromkeys(t.strip() for t in choice.tasks if t.strip()))
            layer = class_layer(choice.layer)
        else:
            discarded = f"the planner's class was discarded: {why}"
    elif not discarded:
        discarded = "the planner named no class"
    if layer is None:
        fixed = fixed_class(candidates)
        if fixed is None:
            raise StepFailedError(
                f"{agent.title()} has no failure class of {classes.least} or more tasks left "
                "(design note 158)",
                SpendTotal(),
            )
        statement, kind, tasks = fixed.statement, fixed.kind, fixed.tasks
        layer = fixed.layer if fixed.layer in writing else writing[0]
        reason = f"the fixed class's layer for a {fixed.kind.replace('_', ' ')}"
    seed = runner.spec.seeds[0]
    taught, held = class_split(tasks, classes.learning, seed, number, parts)
    found = FailureClass(
        agent=agent, store=store, statement=statement, kind=kind, tasks=tasks, learning=taught,
        held_out=held,
        # Design note 159 §6 (B159.14): under a pinned set, the screen's canary decisions are
        # taken from pinned tasks (B159.13: from the tasks the survey passed when none is
        # pinned).
        canaries=class_canaries(
            (classes.pinned is not None and _pinned_of(runner, agent)) or passed_tasks(visits),
            classes.canaries, seed, number,
        ),
        replays=held_out_replays(len(held), classes.replays, classes.pairs), layer=layer,
        reason=reason, source="planner" if source == "planner" else "fixed",
        discarded=discarded,
    )  # fmt: skip
    hypotheses = (
        answer.hypotheses[:3] if source == "planner" and answer.hypotheses else CLASS_HYPOTHESES
    )
    tokens = sum(u.input_tokens + u.output_tokens for u in answer.usage)
    runner.append(
        LoopPlanned(
            loop=number, phase=None, attempts=1, options=(),
            summary=(answer.summary if source == "planner" and answer.summary else
                     f"Learn {agent.title()}'s failure class: {statement}."),
            focus=statement, hypotheses=hypotheses,
            avoid=answer.avoid if source == "planner" else (),
            source="planner" if source == "planner" else "fixed", discarded=discarded,
            dossier=lines, tokens=tokens, agent=agent, store=store,
        )
    )  # fmt: skip
    named_class = ClassNamed(loop=number, failure_class=found, tokens=tokens)
    runner.append(named_class)
    runner.progress(
        f'{loop_name(number, agent, store)}: the class "{statement}" ({found.source}) at the '
        f"{STEP_WORDS[layer]} step; learning tasks {', '.join(taught)}; held out "
        f"{', '.join(held)} ({found.replays} replays a side); canaries "
        f"{', '.join(found.canaries) or 'none'}" + (f"; {discarded}" if discarded else "")
    )
    return named_class


def _change_source(
    runner: "LabRunner", agent: str
) -> tuple[ClassNamed, LoopPlanned, AttemptProposed]:
    """Design note 159 §6 (B159.2, B159.16): the class the named run recorded for `agent`, its
    plan, and the last change it proposed; the loop fails when it recorded none."""
    classes = runner.spec.classes
    assert classes is not None
    assert classes.change_from
    source = classes.change_from
    log = _scenarios(runner).log_of(source)
    named = [
        e.payload for e in log
        if isinstance(e.payload, ClassNamed) and e.payload.failure_class.agent == agent
    ]  # fmt: skip
    if not named:
        raise StepFailedError(
            f'"{source}" recorded no class for {agent.title()} (design note 159)', SpendTotal()
        )
    plans = [e.payload for e in log if isinstance(e.payload, LoopPlanned)]
    changes = [
        e.payload for e in log
        if isinstance(e.payload, AttemptProposed)
        and e.payload.candidate is not None
        and e.payload.layer == named[-1].failure_class.layer
    ]  # fmt: skip
    if not changes or not plans:
        raise StepFailedError(
            f'"{source}" recorded no proposed change for {agent.title()}\'s class (design note '
            "159)",
            SpendTotal(),
        )
    return named[-1], plans[-1], changes[-1]


def _copied_step(
    runner: "LabRunner",
    layer: LabLayer,
    agent: str,
    store: str,
    current: LabConfig,
    points: Sequence[ScreenPoint],
    held: HeldOut,
    number: int,
) -> None:
    """Design note 159 §6 (B159.16): the named run's proposed change recorded with its source
    and measured as a positive step is: on the class's held-out tasks, with the pinned set. No
    learner and no screen is asked."""
    classes = runner.spec.classes
    assert classes is not None
    assert classes.change_from
    source = classes.change_from
    index = len(runner.state().steps)
    began = runner.clock()
    name = loop_name(number, agent, store)
    recorded = next(
        (
            p for p in _recorded(runner, AttemptProposed)
            if p.step == index and p.layer == layer and p.source == source
        ),
        None,
    )  # fmt: skip
    if recorded is None:
        _, _, theirs = _change_source(runner, agent)
        runner.append(
            LabStepStarted(
                step=index, layer=layer, items=0, attempt=1, of=1, agent=agent,
                label=f"{step_name(layer)}: the change of {source}, measured again",
            )
        )  # fmt: skip
        recorded = AttemptProposed(
            step=index, layer=layer, attempt=1, surface=theirs.surface, analysis=theirs.analysis,
            parent=current.of_agent(agent), candidate=theirs.candidate, lines=theirs.lines,
            source=source,
        )  # fmt: skip
        runner.append(recorded)
    assert recorded.candidate is not None
    _measure(
        runner, index, layer, agent, current, points, held, began, name,
        Proposal(
            attempt=1, label=f"the change of {source}, measured again", round=None,
            spend=SpendTotal(), episodes=0, number=1, written=1, candidate=recorded.candidate,
            verdict=None, positive=True,
        ),
    )  # fmt: skip


def _pinned_of(runner: "LabRunner", agent: str) -> tuple[str, ...]:
    """The agent's pinned tasks as this run recorded them; none without a record."""
    return next(
        (p.pinned for p in reversed(_recorded(runner, PinnedSetRecorded)) if p.agent == agent), ()
    )


def chain_pinned(
    logs: Sequence[tuple[str, Log]],
) -> dict[str, tuple[str, PinnedSetRecorded]]:
    """B159.12: each agent's pinned set as the chain's newest run that recorded one for it
    left it (`logs` newest first), with that run's name."""
    found: dict[str, tuple[str, PinnedSetRecorded]] = {}
    for name, log in logs:
        mine = {e.payload.agent: e.payload for e in log if isinstance(e.payload, PinnedSetRecorded)}
        for agent, record in mine.items():
            found.setdefault(agent, (name, record))
    return found


def _pinned(
    runner: "LabRunner",
    plan: Plan,
    number: int,
    start: StartRecord,
    agents: Sequence[str] | None = None,
) -> None:
    """Design note 159 §6 (B159.12, B159.13): each named agent's pinned set, once: copied from
    the chain's earlier run, or from the run the survey was copied from when it played the
    same configuration; else each task the agent's survey passed is played `plays` times
    alone on the start's configuration, every agent's plays in flight at once, and the tasks
    passed at least `least` times are pinned. The plays are replays under the work
    `pinned-<agent>`, so a run resumed plays only those with no grade (B159.7). Design note
    159, step 3 (B159.68): `agents` narrows it to the agents named, for a harness loop, which
    plays its own agent's pinned set when it needs it and reads the record in any loop."""
    classes = surveyed_spec(runner.spec)
    assert classes.pinned is not None
    spec = classes.pinned
    have = {p.agent for p in _recorded(runner, PinnedSetRecorded)}
    missing = [a for a in (classes.agents if agents is None else agents) if a not in have]
    if not missing:
        return
    executor = _scenarios(runner)
    by_agent: dict[str, tuple[str, PinnedSetRecorded]] = {}
    if runner.seed != runner.spec.seeds[0]:
        by_agent = chain_pinned(executor.chain_logs())
    elif classes.survey_from:
        by_agent = {
            e.payload.agent: (classes.survey_from, e.payload)
            for e in executor.log_of(classes.survey_from)
            if isinstance(e.payload, PinnedSetRecorded) and e.payload.config == start.config
        }
    for agent in [a for a in missing if a in by_agent]:
        source, record = by_agent[agent]
        runner.append(record.model_copy(update={"source": source}))
        runner.progress(f"the pinned set of {agent.title()}, copied from {source}")
    missing = [a for a in missing if a not in by_agent]
    if not missing:
        return
    surveys = {s.agent: s for s in _recorded(runner, SurveyRecorded)}
    if (runner.seed == runner.spec.seeds[0] or classes.lazy) and not classes.survey_from:
        # Design note 159, the open items (B159.48): an agent's pinned set is copied from the
        # newest run in the record that recorded one for this start's configuration and
        # baseline condition version, with the spec's plays and least, of the tasks this
        # run's survey passed; its source named. An agent with none is played.
        like = measured_like(executor.recorded_measurements(), start)
        for agent in tuple(missing):
            passed = passed_tasks(surveys[agent].visits)
            found = next(
                (
                    (m.run, p) for m in like for p in m.pinned
                    if p.agent == agent and p.config == start.config and p.least == spec.least
                    and p.tasks == passed and all(len(row) == spec.plays for row in p.plays)
                ),
                None,
            )  # fmt: skip
            if found is None:
                continue
            runner.append(found[1].model_copy(update={"source": found[0]}))
            missing.remove(agent)
            runner.progress(
                f"the pinned set of {agent.title()}, copied from {found[0]}, the newest run in "
                f"the record of this start's configuration with {spec.plays} plays"
            )
        if not missing:
            return

    def one(agent: str) -> PinnedSetRecorded:
        store = plan.stores[agent]
        passed = [v for v in surveys[agent].visits if v.outcome == "pass"]
        began = runner.clock()
        plays = (
            executor.replay_visits(
                [start.config], class_targets(passed), spec.plays, f"pinned-{agent}"
            )[0]
            if passed
            else ()
        )
        return PinnedSetRecorded(
            agent=agent, store=store, config=start.config, tasks=tuple(v.task for v in passed),
            plays=plays, least=spec.least,
            pinned=pinned_tasks([v for task in plays for v in task], spec.least),
            seconds=round(runner.clock() - began, 3),
        )  # fmt: skip

    runner.progress(
        f"learning loop {number}: the pinned set, each task {', '.join(missing)}'s survey "
        f"passed played {spec.plays} times alone, all at once"
    )
    with ThreadPoolExecutor(max_workers=len(missing)) as pool:
        futures = [pool.submit(one, agent) for agent in missing]
        for done in as_completed(futures):
            record = done.result()
            runner.append(record)
            runner.progress(
                f"the pinned set of {record.agent.title()}: {len(record.pinned)} of "
                f"{len(record.tasks)} tasks passed at least {spec.least} of {spec.plays} plays"
            )


def _class_loop(
    runner: "LabRunner",
    plan: Plan,
    number: int,
    start: StartRecord,
    previous: MemoryUpdated | None,
) -> None:
    """Design note 158 (B158.16 to B158.23): one learning loop for one failure class of the
    turn's agent: its class, one step at the class's layer (its learners reading the learning
    tasks only, its change measured at the held-out tasks and the canaries), the run of the
    processes after an adoption and its check, the loop's end and the memory."""
    executor = _scenarios(runner)
    ranked = _recorded(runner, AgentsRanked)[-1]
    began = ranked.began if ranked.began is not None else runner.clock()
    agent = ranked.chosen
    assert agent is not None
    store = plan.stores[agent]
    memory = _refreshed(runner, plan, number, start.journeys, previous)
    mine = _agent_memory(memory, agent, store)
    scoped = executor.for_agent(agent, store)
    survey = {s.agent: s for s in _recorded(runner, SurveyRecorded)}[agent]
    named = _class(runner, number, agent, store, survey, scoped)
    found = named.failure_class
    by_task = {v.task: v for v in survey.visits}
    learning = [by_task[t] for t in found.learning]
    held = [by_task[t] for t in found.held_out]
    canary = [by_task[t] for t in found.canaries]
    # B158.20: the screen asks at the held-out tasks' failures and the canaries' decisions.
    failures = failure_points(class_journeys(held), agent)
    points = (*failures, *canary_points(scoped.canaries(class_journeys(canary))))
    classes = runner.spec.classes
    assert classes is not None
    planned = _recorded(runner, LoopPlanned)[-1]
    layer = found.layer
    spec_pinned = classes.pinned
    measured = HeldOut(
        targets=class_targets(held), replays=found.replays,
        canaries=class_targets(canary) if spec_pinned is None else (),
        canary_replays=classes.canary_replays,
        pinned=class_targets([by_task[t] for t in _pinned_of(runner, agent) if t in by_task])
        if spec_pinned is not None else (),
        pinned_replays=spec_pinned.replays if spec_pinned is not None else 0,
        margin=spec_pinned.margin if spec_pinned is not None else None,
    )  # fmt: skip
    current = start.config
    done = _done(runner, agent, layer)
    if not done and classes.change_from:
        # Design note 159 §6 (B159.16): the named run's change, measured again.
        _copied_step(runner, layer, agent, store, current, points, measured, number)
        done = _done(runner, agent, layer)
    elif not done:
        # B158.19: the learners read the learning tasks' visits only.
        diagnosed = scoped.diagnosed_from(
            class_journeys(learning), start.config.of_agent(agent),
            failure_points(class_journeys(learning), agent),
        )  # fmt: skip
        texts, allowed = executor.leak_texts(learning)
        leaks = specifics(texts, allowed)
        asked = _measurable(runner, agent, mine, points)
        if failures and not any(p.failure for p in asked):
            _not_measurable(runner, layer, agent, current, len(failures))
        else:
            _attempt_step(
                runner, scoped, layer, agent, store, current, asked, diagnosed, planned, number,
                memory, (f"the class: {found.statement}", HELD_OUT_WORDS, LEAK_RULE),
                leaks=leaks, held=measured,
            )  # fmt: skip
        done = _done(runner, agent, layer)
    winner = next((s for s in done if s.outcome in PROMOTED), None)
    shown = winner or _best_shown(done)
    taken: list[tuple[LabLayer, str, ScreenVerdict | None, LabStepped | None]] = [
        (layer, _finding_label(shown, layer), shown.screen if shown else None, winner)
    ]
    adopted: list[LabStepped] = []
    if winner is not None and winner.candidate is not None:
        current = winner.candidate
        adopted.append(winner)
    final = start.journeys
    withdrawn: tuple[int, ...] = ()
    checked: LoopChecked | None = None
    if adopted:
        final, withdrawn = _after(runner, plan, scoped, agent, start, current, adopted, number)
        ended = [r for r in _recorded(runner, ScenariosRan) if r.purpose in ("after", "repeat")]
        if ended and (not runner.spec.visit_replays or runner.spec.reference_plays):
            _plays(runner, number, ended[-1].purpose, ended[-1].config,
                   f"processes-{ended[-1].purpose}-{number}")  # fmt: skip
        checked = _check(runner, number, start, adopted)
    settled = withdrawn
    if checked is not None and checked.reverted:
        final = start.journeys
        withdrawn = tuple(sorted({*withdrawn, *checked.reverted}))
    finding = (
        f"Learning loop {number}: {agent.title()}, the {store_word(store)}, the class "
        f"\"{found.statement}\" ({len(found.tasks)} tasks: {len(found.learning)} learning, "
        f"{len(found.held_out)} held out). "
        + loop_finding(
            number, agent, store, len(failures),
            [(lay, label, verdict, w is not None and w.step not in withdrawn)
             for lay, label, verdict, w in taken],
            start.journeys,
            final if adopted and not (checked is not None and checked.reverted) else None,
        )
    )  # fmt: skip
    if settled:
        numbers = ", ".join(str(step + 1) for step in settled)
        finding += f" Withdrawn after a settled break: intervention {numbers}."
    if checked is not None and checked.reverted:
        finding += f" Reverted, against the start: {_broken_words(checked.broken)}."
    episodes = sum(s.episodes for s in runner.state().steps if s.agent == agent)
    played = [r for r in _recorded(runner, ScenariosRan) if r.purpose in ("after", "repeat")]
    episodes += sum(len(v.visits) for r in played for v in r.journeys)
    episodes += sum(
        len(target)
        for r in _recorded(runner, VisitsReplayed)
        for arm in (r.changed, r.unchanged)
        for target in arm
    )
    asks = sum(
        sum(a.asks for a in s.screen.answers) * 2
        for s in runner.state().steps
        if s.agent == agent and s.screen is not None
    )
    kept = [s for s in adopted if s.step not in withdrawn]
    runner.append(
        AgentLoopFinished(
            loop=number, agent=agent, store=store, steps=tuple(s.step for s in done),
            adopted=tuple(s.step for s in kept), withdrawn=withdrawn, finding=finding,
            minutes=round((runner.clock() - began) / 60, 2), episodes=episodes, asks=asks,
            failures=failure_keys(start.journeys, agent), nothing_adopted=not kept,
            adopted_by=Adopter(by="rule", name=SCREEN_RULE) if kept else None,
        )
    )  # fmt: skip
    runner.progress(finding)
    _record_verification(runner)
    seen = _seen(runner, plan, number, agent, store, start, final, taken, withdrawn, None)
    _remember(runner, plan, number, final, previous, seen)


def _held_out(
    runner: "LabRunner",
    index: int,
    layer: LabLayer,
    agent: str,
    incumbent: LabConfig,
    candidate: LabConfig,
    held: HeldOut,
    route: ScreenRoute,
) -> ReplayVerdict:
    """B158.21 to B158.23: a positive step's held-out tasks replayed with the change and
    without, its canary tasks beside them, every replay in flight at once; the held-out pairs
    pooled and judged by note 157's rule; canaries that lose more pairs than they win refuse
    the change. Design note 159 §6 (B159.3, B159.13 to B159.15): under a pinned set, the pinned
    tasks are replayed in the canaries' place, and a pass rate more than the margin below the
    arm without the change refuses it. §8 (B159.7): each set's work names the change, so a
    step run again reads the replays graded under it and plays only the others; a set recorded
    whole is read from its record."""
    found = {
        r.purpose: r for r in _recorded(runner, VisitsReplayed)
        if r.step == index and r.layer == layer and r.candidate == candidate
    }  # fmt: skip
    margin = runner.spec.policy.efficiency.min_saving
    digest = candidate_digest(candidate)
    sets: list[tuple[str, tuple[VisitTarget, ...], int, str]] = [
        ("held_out", held.targets, held.replays, f"held-out-{index}-{digest}")
    ]
    if held.margin is None and held.canaries:
        sets.append(("canaries", held.canaries, held.canary_replays, f"canaries-{index}-{digest}"))
    if held.margin is not None and held.pinned:
        sets.append(("pinned", held.pinned, held.pinned_replays, f"pinned-{index}-{digest}"))
    lacking = [s for s in sets if s[0] not in found]
    if lacking:
        runner.progress(
            f"{step_name(layer)}: replaying "
            + " and ".join(
                f"{len(targets)} {purpose.replace('_', '-')} tasks {replays} times a side"
                for purpose, targets, replays, _ in lacking
            )
            + ", at once"
        )

        # Design note 166, part 2: what the record holds of the arm without the change, read
        # once for every set.
        held_arms = recorded_replays(runner, incumbent) if screens(runner.spec) else None

        def replay(
            which: tuple[str, tuple[VisitTarget, ...], int, str],
        ) -> tuple[
            tuple[tuple[VisitRecord, ...], ...], tuple[tuple[VisitRecord, ...], ...],
            tuple[str, ...],
        ]:  # fmt: skip
            _, targets, replays, work = which
            # Design note 165 (B165.2): the arm without the change is read when it was played
            # ahead; else both arms are played here. Design note 166 (B166.10): under
            # `harness.screen` it is read from the record when the record holds it.
            return replay_arms(runner, candidate, incumbent, targets, replays, work, held_arms)

        with ThreadPoolExecutor(max_workers=len(lacking)) as pool:
            results = list(pool.map(replay, lacking))
        for (purpose, targets, _, _), (changed, unchanged, runs) in zip(
            lacking, results, strict=True
        ):
            record = VisitsReplayed(
                step=index, layer=layer, agent=agent, candidate=candidate, targets=targets,
                changed=changed, unchanged=unchanged, unchanged_from=runs,
                verdict=replay_verdict(
                    [v for t in changed for v in t], [v for t in unchanged for v in t], route,
                    margin=margin,
                    # Design note 166, part 3 (B166.12): under `harness.screen` the held-out
                    # replays are read one pair a task.
                    by_task=purpose == "held_out" and screens(runner.spec),
                ),
                purpose=purpose,  # type: ignore[arg-type]
            )  # fmt: skip
            runner.append(record)
            found[purpose] = record
    verdict = found["held_out"].verdict
    text = verdict.text.replace("on its visits:", "on its held-out tasks:", 1)
    adopted = verdict.adopted
    beside: list[tuple[bool, str]] = []
    canary_rec = found.get("canaries")
    if canary_rec is not None:
        beside.append(
            canary_verdict(
                [v for t in canary_rec.changed for v in t],
                [v for t in canary_rec.unchanged for v in t],
            )
        )
    if held.margin is not None:
        pinned_rec = found.get("pinned")
        beside.append(
            pinned_verdict(
                [v for t in pinned_rec.changed for v in t] if pinned_rec else (),
                [v for t in pinned_rec.unchanged for v in t] if pinned_rec else (),
                held.margin,
            )
        )
    for refused, said in beside:
        head, _, tail = text.rpartition(": ")
        if refused and adopted:
            adopted = False
            text = f"{head}; {said}"
        else:
            text = f"{head}; {said.removesuffix(': not adopted')}: {tail}"
    found_verdict = verdict.model_copy(update={"adopted": adopted, "text": text})
    runner.progress(f"{step_name(layer)}: {found_verdict.text}")
    return found_verdict
