"""What a run's log says of its cases, steps and learning loop (design note 150 §1). Pure.

Every projection of the read contracts starts here, so the pages agree on what a case is and
how it ended. The rules:

- A case is a journey played once, a floor case, or a lone episode; a step is a case at one
  department (`habitat_core.record.episode_keys`).
- A step's outcome is its grade's: a pass is right, an ungradable one not verified, anything
  else wrong; a step that ended and was never graded is not verified (the map's rule,
  `web/src/map/cases.ts`).
- A case is handed to a person while a request to a person about it is open. Otherwise, once
  it is finished, it is wrong when a step is wrong, not verified when none is wrong and one is
  not verified, and right only when every step is right: a journey passes only when every
  visit passed (B127.4).
- An episode on the sealed split is in no case, no step and no count (B150.5).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from habitat_core.events import (
    AgentLoopFinished,
    AgentsRanked,
    BaselineKept,
    CandidatesRanked,
    CaseHandedOff,
    ChainResumed,
    ChainStopped,
    ChangeSetRecorded,
    CheckPlayed,
    ClassNamed,
    ComparisonArmStopped,
    ComparisonBlockPlayed,
    ComparisonLayerStarted,
    DiagnosisRecorded,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    ExperimentRunEnded,
    ExperimentRunStarted,
    JourneyCompleted,
    JourneyStarted,
    LabPlanned,
    LabStepped,
    LocatedFailure,
    Log,
    LoopPlanned,
    MemoryUpdated,
    MoveMade,
    ObservationRecorded,
    PlanRecorded,
    PlaysRecorded,
    ResultRecorded,
    RunStarted,
    ScenariosRan,
    ScreenRan,
    SurveyRecorded,
    VisitsReplayed,
)
from habitat_core.harness_clock import LoopClock, loop_clock, ticks
from habitat_core.harness_records import Move
from habitat_core.lab_types import JourneyRecord
from habitat_core.record import SEALED_SPLIT, EpisodeKey, episode_keys, journey_case
from habitat_core.requests import request_rows
from habitat_core.study_types import ComparisonPair

from habitat_control.core.workbench.types import Outcome


def grade_outcome(grade: str) -> Outcome:
    """A grade as one of the map's outcomes (`gradeOutcome` in `web/src/map/cases.ts`)."""
    if grade == "pass":
        return "right"
    return "not_verified" if grade == "ungradable" else "wrong"


def case_outcome(steps: tuple[Outcome | None, ...]) -> Outcome:
    """A finished case's outcome from its steps: right only when every step is."""
    if "wrong" in steps:
        return "wrong"
    if "to_person" in steps:
        return "to_person"
    return "right" if steps and all(s == "right" for s in steps) else "not_verified"


@dataclass(frozen=True)
class StepFact:
    """A case at one department: an episode, or a person's part (no episode)."""

    step: int
    department: str
    episode: str | None = None
    agent: str | None = None
    person: bool = False
    task: str | None = None
    outcome: Outcome | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    ended: bool = False
    handed: bool = False
    archive: str | None = None
    located: LocatedFailure | None = None
    # The first check the grade failed, in the check's own words.
    check: str = ""
    title: str | None = None


@dataclass(frozen=True)
class CaseFact:
    run: str
    case: str
    number: int
    steps: tuple[StepFact, ...]
    journey: str | None = None
    process: str | None = None
    title: str | None = None
    # Null while the case is open.
    outcome: Outcome | None = None
    finished_at: datetime | None = None

    @property
    def decided(self) -> int | None:
        """The step that decided a wrong outcome: the first wrong one."""
        if self.outcome != "wrong":
            return None
        return next((s.step for s in self.steps if s.outcome == "wrong"), None)


@dataclass(frozen=True)
class HarnessFact:
    """Design note 168: what a learning loop of the harness recorded, in the order of its log:
    the diagnoses, the choice among them, the class, the plans, change sets, replays, results,
    moves and checks, the surveys and later observations, its experiment run, and its clock."""

    diagnoses: tuple[DiagnosisRecorded, ...] = ()
    ranked: CandidatesRanked | None = None
    named: ClassNamed | None = None
    plans: tuple[PlanRecorded, ...] = ()
    change_sets: tuple[ChangeSetRecorded, ...] = ()
    screens: tuple[ScreenRan, ...] = ()
    replays: tuple[VisitsReplayed, ...] = ()
    results: tuple[ResultRecorded, ...] = ()
    moves: tuple[Move, ...] = ()
    checks: tuple[CheckPlayed, ...] = ()
    surveys: tuple[SurveyRecorded, ...] = ()
    observations: tuple[ObservationRecorded, ...] = ()
    experiment_run: int | None = None
    ended: ExperimentRunEnded | None = None
    clock: LoopClock | None = None

    @property
    def held(self) -> bool:
        """Whether the run is a loop of the harness: it recorded a move or a class of one."""
        return bool(self.moves or self.named or self.results)


@dataclass(frozen=True)
class LoopFact:
    """A learning loop as its run's log holds it (note 143): whom it changes, its runs of the
    processes, its steps, its screens and its end."""

    agent: str | None = None
    store: str | None = None
    start: ScenariosRan | None = None
    after: ScenariosRan | None = None
    checkpoint: ScenariosRan | None = None
    steps: tuple[LabStepped, ...] = ()
    screens: tuple[ScreenRan, ...] = ()
    finished: AgentLoopFinished | None = None
    finished_at: datetime | None = None
    # The experiment memory as the loop left it (note 144 §1), and whether its run recorded
    # the chain's stop: the final checkpoint's run (note 153).
    memory: MemoryUpdated | None = None
    stopped: bool = False
    # Design note 154 §7 (B154.13): the baseline version the loop kept when the workspace had
    # changed under its experiment.
    kept: BaselineKept | None = None
    # Design note 154 §1: the baseline condition on the evaluation layout, played by the
    # experiment's first loop before its ranking.
    starting: ScenariosRan | None = None
    # Design note 154 §2: the plays after the first of each purpose's run of the processes.
    plays: Mapping[str, tuple[tuple[JourneyRecord, ...], ...]] = field(
        default_factory=dict[str, tuple[tuple[JourneyRecord, ...], ...]]
    )
    # Design note 156 §1 (B156.1): the visits the loop's plan held out of reach, each with its
    # reason (`scenario/store`).
    out_of_reach: Mapping[str, str] = field(default_factory=dict[str, str])
    # Design note 168: the harness's records, for a loop of the harness.
    harness: HarnessFact = HarnessFact()


@dataclass(frozen=True)
class ProofFact:
    """A proof run's comparison as its log holds it (note 145 §1): the pairs its blocks
    played, and per layer the agent it learns for and how its arm stopped."""

    pairs: tuple[ComparisonPair, ...] = ()
    agents: Mapping[str, str] = field(default_factory=dict[str, str])
    decisions: Mapping[str, str] = field(default_factory=dict[str, str])


@dataclass(frozen=True)
class RunReading:
    """One run read once: its cases, its sealed episodes, whom its start names, and its
    learning loop's facts when it is one."""

    run: str
    cases: tuple[CaseFact, ...] = ()
    sealed: frozenset[str] = frozenset()
    # Every episode that is not sealed, with its case.
    episodes: Mapping[str, str] = field(default_factory=dict[str, str])
    agents: Mapping[str, str] = field(default_factory=dict[str, str])
    departments: Mapping[str, str] = field(default_factory=dict[str, str])
    profile: str | None = None
    executors: frozenset[str] = frozenset()
    # Located failures the runs of the processes recorded, by the run and episode they name.
    located: Mapping[tuple[str, str], LocatedFailure] = field(
        default_factory=dict[tuple[str, str], LocatedFailure]
    )
    loop: LoopFact = LoopFact()
    proof: ProofFact = ProofFact()
    scenarios: tuple[ScenariosRan, ...] = ()
    started_at: datetime | None = None
    last_at: datetime | None = None
    # The episodes still open, by agent: what an agent is working on now.
    open: Mapping[str, str] = field(default_factory=dict[str, str])

    def case(self, case: str) -> CaseFact | None:
        return next((c for c in self.cases if c.case == case), None)

    def case_of(self, episode: str) -> str | None:
        return self.episodes.get(episode)

    def step_of(self, episode: str) -> tuple[CaseFact, StepFact] | None:
        case = self.episodes.get(episode)
        found = self.case(case) if case is not None else None
        if found is None:
            return None
        step = next((s for s in found.steps if s.episode == episode), None)
        return (found, step) if step is not None else None


def _check(grade: EpisodeGraded) -> str:
    failed = next((c for c in grade.checks if not c.passed), None)
    if failed is None:
        return ""
    return failed.detail or f"the check {failed.name} failed"


def visit_failures(ran: ScenariosRan) -> dict[tuple[str, str], LocatedFailure]:
    """Each failed visit's located failure, by the run and episode the visit names."""
    return {
        (visit.run, visit.episode): LocatedFailure(
            kind=visit.failure.turn.kind,
            tool=visit.failure.turn.tool,
            action=visit.failure.turn.action,
        )
        for journey in ran.journeys
        for visit in journey.visits
        if visit.failure is not None
    }


def journey_steps(journey: JourneyRecord) -> tuple[Outcome, ...]:
    return tuple(grade_outcome(visit.outcome) for visit in journey.visits)


def _loop(log: Log) -> LoopFact:
    agent = store = None
    start = after = checkpoint = None
    finished, finished_at = None, None
    memory: MemoryUpdated | None = None
    stopped = False
    kept: BaselineKept | None = None
    starting: ScenariosRan | None = None
    plays: dict[str, tuple[tuple[JourneyRecord, ...], ...]] = {}
    steps: list[LabStepped] = []
    screens: list[ScreenRan] = []
    out_of_reach: dict[str, str] = {}
    harness = _harness(log)
    for envelope in log:
        match envelope.payload:
            case LabPlanned() as p if isinstance(p.policy.get("out_of_reach"), dict):
                held = p.policy["out_of_reach"]
                assert isinstance(held, dict)
                out_of_reach = {str(k): str(v) for k, v in held.items()}
            case AgentsRanked() as p if p.chosen is not None and agent is None:
                agent = p.chosen
                store = next((r.store for r in p.ranks if r.agent == p.chosen), store)
            case LoopPlanned() as p if p.agent is not None:
                agent, store = p.agent, p.store or store
            case ScenariosRan() as p:
                if p.purpose in ("start", "baseline"):
                    start = p
                elif p.purpose in ("after", "repeat"):
                    after = p
                elif p.purpose == "checkpoint":
                    checkpoint = p
                elif p.purpose == "starting_checkpoint":
                    starting = p
            case LabStepped() as p:
                steps.append(p)
            case ScreenRan() as p:
                screens.append(p)
            case AgentLoopFinished() as p:
                finished, finished_at = p, envelope.at
                agent, store = p.agent, p.store
            case MemoryUpdated() as p:
                memory = p
            case ChainStopped():
                stopped = True
            case ChainResumed():
                # Design note 159 (B159.47): a run resumed after its chain's stop.
                stopped = False
            case BaselineKept() as p:
                kept = p
            case PlaysRecorded() as p:
                plays[p.purpose] = p.plays
            case _:
                pass
    return LoopFact(
        agent=agent,
        store=store,
        start=start,
        after=after,
        checkpoint=checkpoint,
        steps=tuple(steps),
        screens=tuple(screens),
        finished=finished,
        finished_at=finished_at,
        memory=memory,
        stopped=stopped,
        kept=kept,
        starting=starting,
        plays=plays,
        out_of_reach=out_of_reach,
        harness=harness,
    )


def _harness(log: Log) -> HarnessFact:
    """Design note 168: the harness's records of one run, in the order of its log."""
    found: dict[str, list[object]] = {}
    ranked: CandidatesRanked | None = None
    named: ClassNamed | None = None
    experiment_run: int | None = None
    ended: ExperimentRunEnded | None = None
    kinds = (
        DiagnosisRecorded, PlanRecorded, ChangeSetRecorded, ScreenRan, VisitsReplayed,
        ResultRecorded, CheckPlayed, SurveyRecorded, ObservationRecorded,
    )  # fmt: skip
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, kinds):
            found.setdefault(payload.type, []).append(payload)
        match payload:
            case CandidatesRanked() as p:
                ranked = ranked or p
            case ClassNamed() as p:
                named = p
            case MoveMade() as p:
                found.setdefault("MoveMade", []).append(p.move)
                experiment_run = experiment_run or p.experiment_run
            case ExperimentRunStarted() as p:
                experiment_run = p.experiment_run
            case ExperimentRunEnded() as p:
                ended = p
            case _:
                pass

    def of[T](kind: type[T]) -> tuple[T, ...]:
        return tuple(x for x in found.get(kind.__name__, ()) if isinstance(x, kind))

    moves = tuple(x for x in found.get("MoveMade", ()) if isinstance(x, Move))
    fact = HarnessFact(
        diagnoses=of(DiagnosisRecorded), ranked=ranked, named=named, plans=of(PlanRecorded),
        change_sets=of(ChangeSetRecorded),
        screens=tuple(s for s in of(ScreenRan) if s.change_set is not None),
        replays=of(VisitsReplayed), results=of(ResultRecorded), moves=moves,
        checks=of(CheckPlayed), surveys=of(SurveyRecorded),
        observations=of(ObservationRecorded), experiment_run=experiment_run, ended=ended,
    )  # fmt: skip
    if not fact.held:
        return HarnessFact()
    return replace(fact, clock=loop_clock(ticks(log)))


def plays_of(log: Log) -> tuple[dict[str, str], dict[int, str]]:
    """Design note 168 (B168.19): a journey played several times at once records every start
    before any visit, so the latest start names no play. Each completion names its play's
    episodes and takes the earliest start of its journey not yet taken: the case of each of
    those episodes, and of the completion itself (by its sequence number)."""
    starts: dict[str, list[int]] = {}
    taken: set[int] = set()
    episodes: dict[str, str] = {}
    completions: dict[int, str] = {}
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, JourneyStarted):
            starts.setdefault(payload.journey, []).append(envelope.seq)
        elif isinstance(payload, JourneyCompleted):
            free = [s for s in starts.get(payload.journey, ()) if s not in taken]
            if not free:
                continue
            taken.add(free[0])
            case = journey_case(payload.journey, free[0])
            completions[envelope.seq] = case
            for episode in payload.episodes:
                episodes[episode] = case
    return episodes, completions


def _by_play(log: Log, keys: tuple[EpisodeKey, ...]) -> tuple[EpisodeKey, ...]:
    """B168.19: each episode of a journey in the case of the play whose completion names it;
    one in flight in the case of the latest start before it that no completion took (else
    the latest start, as before). A step is the episode's place among its case's episodes."""
    claimed, completions = plays_of(log)
    if not claimed:
        return keys
    taken = set(completions.values())
    starts: dict[str, list[int]] = {}
    seqs: dict[str, int] = {}
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, JourneyStarted):
            starts.setdefault(payload.journey, []).append(envelope.seq)
        elif isinstance(payload, EpisodeStarted):
            seqs[payload.episode_id or f"seq-{envelope.seq}"] = envelope.seq
    steps: dict[str, int] = {}
    found: list[EpisodeKey] = []
    for key in keys:
        case = key.case
        if key.journey is not None and case.startswith(f"{key.journey}#"):
            case = claimed.get(key.episode) or next(
                (
                    journey_case(key.journey, s)
                    for s in reversed(starts.get(key.journey, ()))
                    if s < seqs.get(key.episode, 0) and journey_case(key.journey, s) not in taken
                ),
                case,
            )
        step = steps.get(case, 0)
        steps[case] = step + 1
        found.append(key.model_copy(update={"case": case, "step": step}))
    return tuple(found)


def read_run(run: str, log: Log) -> RunReading:
    """The run's cases and loop from its log alone. No store is asked: what is sealed is
    decided here, before any archive or call is read for it."""
    keys = _by_play(log, episode_keys(log))
    _, completions = plays_of(log)
    sealed = frozenset(k.episode for k in keys if k.split == SEALED_SPLIT)
    started: dict[str, datetime] = {}
    completed: dict[str, tuple[datetime, EpisodeCompleted]] = {}
    graded: dict[str, tuple[datetime, EpisodeGraded]] = {}
    handed: dict[str, datetime] = {}
    journeys: dict[str, JourneyStarted] = {}
    latest: dict[str, str] = {}
    closed: dict[str, datetime] = {}
    agents: dict[str, str] = {}
    departments: dict[str, str] = {}
    profile: str | None = None
    executors: set[str] = set()
    located: dict[tuple[str, str], LocatedFailure] = {}
    scenarios: list[ScenariosRan] = []
    pairs: list[ComparisonPair] = []
    proof_agents: dict[str, str] = {}
    decisions: dict[str, str] = {}
    for envelope in log:
        match envelope.payload:
            case RunStarted() as p:
                agents = {a.id: a.name for a in p.agents}
                departments = {d.id: d.title or d.name for d in p.departments}
                profile = p.profile
            case JourneyStarted() as p:
                case = journey_case(p.journey, envelope.seq)
                journeys[case] = p
                latest[p.journey] = case
            case JourneyCompleted() as p:
                # B168.19: a completion closes the play it names, else the latest start.
                if envelope.seq in completions:
                    closed[completions[envelope.seq]] = envelope.at
                elif p.journey in latest:
                    closed[latest[p.journey]] = envelope.at
            case EpisodeStarted() as p:
                started[p.episode_id or f"seq-{envelope.seq}"] = envelope.at
            case EpisodeCompleted() as p if p.episode_id is not None:
                completed[p.episode_id] = (envelope.at, p)
            case EpisodeGraded() as p:
                graded[p.episode_id] = (envelope.at, p)
            case CaseHandedOff() as p if p.episode_id is not None:
                handed[p.episode_id] = envelope.at
            case ScenariosRan() as p:
                scenarios.append(p)
                located.update(visit_failures(p))
            case ComparisonLayerStarted() as p:
                proof_agents[p.layer] = p.agent
            case ComparisonBlockPlayed() as p:
                pairs.extend(p.pairs)
            case ComparisonArmStopped() as p:
                decisions[p.layer] = p.decision
            case _:
                executor = getattr(envelope.payload, "executor", None)
                if envelope.payload.type == "DayStarted" and isinstance(executor, str):
                    executors.add(executor)
    asked = {
        row.subject.id
        for row in request_rows(log)
        if row.state == "open" and row.subject.kind == "case"
    }
    grouped: dict[str, list[StepFact]] = {}
    firsts: dict[str, tuple[str | None, str | None]] = {}
    working: dict[str, str] = {}
    for key in keys:
        if key.episode in sealed:
            continue
        grade = graded.get(key.episode)
        done = completed.get(key.episode)
        outcome: Outcome | None = None
        if grade is not None:
            outcome = grade_outcome(grade[1].outcome)
        elif done is not None:
            outcome = "not_verified"
        ended_at = done[0] if done is not None else grade[0] if grade is not None else None
        if ended_at is None:
            working[key.agent] = key.episode
        elif working.get(key.agent) == key.episode:
            del working[key.agent]
        grouped.setdefault(key.case, []).append(
            StepFact(
                step=key.step,
                department=key.department,
                episode=key.episode,
                agent=key.agent,
                task=key.task,
                outcome=outcome,
                started_at=started.get(key.episode),
                ended_at=ended_at,
                ended=ended_at is not None,
                handed=bool(done is not None and done[1].handed_off) or key.episode in handed,
                archive=grade[1].trajectory if grade is not None else None,
                located=grade[1].located if grade is not None else None,
                check=_check(grade[1]) if grade is not None else "",
                title=key.title,
            )
        )
        firsts.setdefault(key.case, (key.journey, key.title))
    cases: list[CaseFact] = []
    for number, (case, steps) in enumerate(grouped.items(), start=1):
        last = steps[-1]
        if last.episode is not None and last.episode in handed:
            # A hand-over to a person is a step with no episode (note 150 §1).
            steps = [
                *steps,
                StepFact(
                    step=len(steps),
                    department=last.department,
                    person=True,
                    outcome="to_person",
                    started_at=handed[last.episode],
                ),
            ]
        journey, title = firsts[case]
        begun = journeys.get(case)
        tasks = {s.task for s in steps if s.task is not None}
        waiting = case in asked or bool(tasks & asked)
        finished = case in closed if begun is not None else all(s.ended or s.person for s in steps)
        ends = [s.ended_at for s in steps if s.ended_at is not None]
        outcome = None
        if waiting:
            outcome = "to_person"
        elif finished:
            outcome = case_outcome(tuple(s.outcome for s in steps))
        cases.append(
            CaseFact(
                run=run,
                case=case,
                number=number,
                steps=tuple(steps),
                journey=journey,
                process=begun.template if begun is not None else None,
                title=(begun.title if begun is not None else None) or title,
                outcome=outcome,
                finished_at=closed.get(case) or (max(ends) if ends and finished else None),
            )
        )
    return RunReading(
        run=run,
        cases=tuple(cases),
        sealed=sealed,
        episodes={key.episode: key.case for key in keys if key.episode not in sealed},
        agents=agents,
        departments=departments,
        profile=profile,
        executors=frozenset(executors),
        located=located,
        loop=_loop(log),
        proof=ProofFact(pairs=tuple(pairs), agents=proof_agents, decisions=decisions),
        scenarios=tuple(scenarios),
        started_at=log[0].at if log else None,
        last_at=log[-1].at if log else None,
        open=working,
    )
