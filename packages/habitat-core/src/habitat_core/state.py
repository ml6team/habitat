"""Run state as a fold over the event log, and the checks a log must pass first.

`fold` assumes a log that `check` found clean; `jsonl.load` combines the two.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import reduce
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .canonical import canonical_json
from .events import (
    GENESIS,
    PERSONS,
    SEED_REASON,
    AdapterTrained,
    AgentMoved,
    AgentPlaced,
    AgentRef,
    ArtefactPromoted,
    ArtefactRegistered,
    AttemptProposed,
    BaselineVersionAdopted,
    BlockLooked,
    CandidateEvaluated,
    CandidateFrozen,
    CandidateProposed,
    CaseHandedOff,
    ClockAdvanced,
    ComparisonArmStopped,
    ComparisonBlockPlayed,
    ComparisonBlockStarted,
    ComparisonClaimed,
    ComparisonLayerStarted,
    ComparisonRegistered,
    ConditionItemRecorded,
    ConditionWaived,
    ConstitutionChanged,
    DayEnded,
    DayStarted,
    DepartmentRef,
    Envelope,
    EnvironmentAdopted,
    EnvironmentProposed,
    EnvironmentScored,
    EpisodeAborted,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeReviewed,
    EpisodeStarted,
    EvaluationScored,
    ExperimentStarted,
    FrontierArmDropped,
    FrontierBatchPlayed,
    FrontierChosen,
    GateDecided,
    HandOverRecorded,
    LabInterrupted,
    LabMeasured,
    LabPlanned,
    LabStepped,
    LabStepStarted,
    LabStopped,
    Log,
    LoopPlanned,
    MemoryRecorded,
    MetaEvaluated,
    Payload,
    PersonRequested,
    PhaseDiagnosed,
    PhaseFinished,
    PlanMade,
    PluginApproved,
    PluginProposed,
    PluginRungs,
    PluginTested,
    PromotionDeclined,
    RequestAcknowledged,
    RequestSubject,
    RequestWithdrawn,
    RolledBack,
    RunStarted,
    SealedMeasured,
    TaskQueued,
    TaskWithdrawn,
    TriageDecided,
    VerifierTouchAttempted,
    computed_hash,
)
from .floor_types import memory_id
from .improver_kinds import IMPROVER_KINDS, RETIRED_KINDS
from .names import workspace_name
from .problems import Problem, Problems
from .town import Tile, TownLayout, adjacent, room_at, walkable

AgentStatus = Literal["idle", "walking", "working"]


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RunMeta(Frozen):
    run_id: str
    workspace: str
    profile: str
    seed: int


class AgentView(Frozen):
    id: str
    name: str
    badges: tuple[str, ...]
    tile: Tile | None
    department: str | None
    status: AgentStatus
    path: tuple[Tile, ...]
    task_id: str | None
    # Added in Phase 4 (design notes 031 and 034).
    home: str | None = None
    case: str | None = None
    visit: str | None = None


class DepartmentView(Frozen):
    id: str
    name: str
    domain: str
    open: int
    completed: int
    verified: int
    # Added in Phase 4 (design note 034): visitors waiting to be seated.
    visitors: int = 0


class DayView(Frozen):
    """The working day on the floor (design note 031)."""

    day: int
    minute: int
    opens: str
    closes: str
    regime: str
    executor: str
    ended: bool


class RunState(Frozen):
    run: RunMeta | None
    layout: TownLayout | None
    clock: int
    agents: tuple[AgentView, ...]
    departments: tuple[DepartmentView, ...]
    artefacts: int
    constitution_version: int
    last_seq: int
    head: str
    # Added in Phase 4 (design note 031): the day, and case files on the review desk.
    day: DayView | None = None
    handoffs: int = 0


def genesis() -> RunState:
    return RunState(
        run=None,
        layout=None,
        clock=0,
        agents=(),
        departments=(),
        artefacts=0,
        constitution_version=0,
        last_seq=-1,
        head=GENESIS,
    )


def _update_agent(
    state: RunState, agent_id: str, change: Callable[[AgentView], AgentView]
) -> RunState:
    agents = tuple(change(a) if a.id == agent_id else a for a in state.agents)
    return state.model_copy(update={"agents": agents})


def _update_department(
    state: RunState, department_id: str, change: Callable[[DepartmentView], DepartmentView]
) -> RunState:
    departments = tuple(change(d) if d.id == department_id else d for d in state.departments)
    return state.model_copy(update={"departments": departments})


def _agent_view(ref: AgentRef) -> AgentView:
    return AgentView(
        id=ref.id,
        name=ref.name,
        badges=ref.badges,
        tile=None,
        department=None,
        status="idle",
        path=(),
        task_id=None,
    )


def _department_view(ref: DepartmentRef) -> DepartmentView:
    return DepartmentView(
        id=ref.id, name=ref.name, domain=ref.domain, open=0, completed=0, verified=0
    )


def _apply_payload(state: RunState, envelope: Envelope) -> RunState:
    match envelope.payload:
        case RunStarted() as p:
            return state.model_copy(
                update={
                    "run": RunMeta(
                        run_id=p.run_id,
                        workspace=workspace_name(p.workspace),
                        profile=p.profile,
                        seed=p.seed,
                    ),
                    "layout": p.layout,
                    "agents": tuple(sorted((_agent_view(a) for a in p.agents), key=lambda a: a.id)),
                    "departments": tuple(
                        sorted((_department_view(d) for d in p.departments), key=lambda d: d.id)
                    ),
                }
            )
        case ClockAdvanced(minute=minute):
            return state.model_copy(update={"clock": minute})
        case DayStarted() as p:
            homes = {b.agent: b.home for b in p.agents}
            return state.model_copy(
                update={
                    "layout": p.layout,
                    "day": DayView(
                        day=p.day,
                        minute=p.minute,
                        opens=p.opens,
                        closes=p.closes,
                        regime=p.regime,
                        executor=p.executor,
                        ended=False,
                    ),
                    "agents": tuple(
                        a.model_copy(update={"home": homes[a.id]}) if a.id in homes else a
                        for a in state.agents
                    ),
                }
            )
        case DayEnded():
            day = state.day.model_copy(update={"ended": True}) if state.day else None
            return state.model_copy(update={"day": day})
        case TaskQueued(department=department, visit=visit):
            return _update_department(
                state,
                department,
                lambda d: d.model_copy(
                    update={"open": d.open + 1, "visitors": d.visitors + (1 if visit else 0)}
                ),
            )
        case TaskWithdrawn(department=department, visit=visit):
            return _update_department(
                state,
                department,
                lambda d: d.model_copy(
                    update={"open": d.open - 1, "visitors": d.visitors - (1 if visit else 0)}
                ),
            )
        case CaseHandedOff():
            return state.model_copy(update={"handoffs": state.handoffs + 1})
        case AgentPlaced() as p:
            return _update_agent(
                state,
                p.agent,
                lambda a: a.model_copy(
                    update={
                        "tile": p.tile,
                        "department": p.department,
                        "status": "idle",
                        "path": (),
                    }
                ),
            )
        case AgentMoved() as p:
            return _update_agent(
                state,
                p.agent,
                lambda a: a.model_copy(
                    update={
                        "tile": p.path[-1],
                        "department": p.department,
                        "status": "walking",
                        "path": p.path,
                    }
                ),
            )
        case EpisodeStarted() as p:
            working = _update_agent(
                state,
                p.agent,
                lambda a: a.model_copy(
                    update={
                        "status": "working",
                        "task_id": p.task_id,
                        "path": (),
                        "case": p.case,
                        "visit": p.visit,
                    }
                ),
            )
            if p.visit is None:
                return working
            return _update_department(
                working, p.department, lambda d: d.model_copy(update={"visitors": d.visitors - 1})
            )
        case EpisodeCompleted() as p:
            moved = _update_agent(
                state,
                p.agent,
                lambda a: a.model_copy(
                    update={"status": "idle", "task_id": None, "case": None, "visit": None}
                ),
            )
            return _update_department(
                moved,
                p.department,
                lambda d: d.model_copy(
                    update={
                        "open": d.open - 1,
                        "completed": d.completed + 1,
                        "verified": d.verified + (1 if p.passed else 0),
                    }
                ),
            )
        case EpisodeAborted() as p:
            # Design note 138 §2: an aborted episode closes without a verdict.
            moved = _update_agent(
                state,
                p.agent,
                lambda a: a.model_copy(
                    update={"status": "idle", "task_id": None, "case": None, "visit": None}
                ),
            )
            return _update_department(
                moved, p.department, lambda d: d.model_copy(update={"open": d.open - 1})
            )
        case EpisodeGraded():
            return state
        case ArtefactRegistered():
            return state.model_copy(update={"artefacts": state.artefacts + 1})
        case ConstitutionChanged():
            return state.model_copy(update={"constitution_version": state.constitution_version + 1})
        case _:
            # Registry and experiment events: the registry is its own projection (note 020).
            return state


def apply(state: RunState, envelope: Envelope) -> RunState:
    return _apply_payload(state, envelope).model_copy(
        update={"last_seq": envelope.seq, "head": envelope.hash}
    )


def fold(log: Iterable[Envelope]) -> RunState:
    return reduce(apply, log, genesis())


def state_json(state: RunState) -> str:
    return canonical_json(state.model_dump(mode="json"))


def check(log: Log) -> Problems:
    """Every problem in the log, in order: chain integrity first, then semantics."""
    return _chain_problems(log) + _semantic_problems(log)


def _chain_problems(log: Log) -> Problems:
    problems: list[Problem] = []
    prev = GENESIS
    for expected_seq, envelope in enumerate(log):
        if envelope.seq != expected_seq:
            problems.append(
                Problem(
                    code="seq_gap",
                    message=f"expected seq {expected_seq}, found {envelope.seq}",
                    seq=expected_seq,
                )
            )
            break
        if envelope.prev != prev:
            problems.append(
                Problem(
                    code="chain_broken",
                    message="prev does not match the previous hash",
                    seq=envelope.seq,
                )
            )
        if computed_hash(envelope) != envelope.hash:
            problems.append(
                Problem(
                    code="hash_mismatch",
                    message="content does not match its hash",
                    seq=envelope.seq,
                )
            )
        prev = envelope.hash
    return tuple(problems)


EpisodeKey = tuple[str, str, str]


@dataclass(slots=True)
class _OpenEpisode:
    """An episode started and not yet completed: its agent, department and case key, its id
    when its start named one (design note 069), and whether it has been graded."""

    key: EpisodeKey
    id: str | None
    graded: bool = False


@dataclass(slots=True)
class _Seen:
    """What the check has seen before the current event.

    Mutated only inside `_semantic_problems`, one event at a time, so the check is a single
    pass: Phase 1 rebuilt this from the start of the log for every event, which grew with
    the square of the log's length (design note 020).
    """

    agents: dict[str, AgentRef]
    departments: frozenset[str]
    layout: TownLayout | None
    # Tasks queued and not yet done, counted: episodes of one task may run at once (note 069).
    open_tasks: dict[tuple[str, str], int] = field(
        default_factory=lambda: dict[tuple[str, str], int]()
    )
    # Open episodes in the order they started.
    episodes: list[_OpenEpisode] = field(default_factory=lambda: list[_OpenEpisode]())
    artefacts: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    proposed: set[tuple[str, str, str]] = field(default_factory=lambda: set[tuple[str, str, str]]())
    decisions: dict[int, GateDecided] = field(default_factory=lambda: dict[int, GateDecided]())
    latest: dict[tuple[str, str, str], int] = field(
        default_factory=lambda: dict[tuple[str, str, str], int]()
    )
    active: dict[tuple[str, str], str] = field(default_factory=lambda: dict[tuple[str, str], str]())
    promoted: dict[tuple[str, str], set[str]] = field(
        default_factory=lambda: dict[tuple[str, str], set[str]]()
    )
    experiment: bool = False
    scored: dict[str, tuple[str, bool]] = field(
        default_factory=lambda: dict[str, tuple[str, bool]]()
    )
    curricula: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: dict[str, tuple[str, ...]]()
    )
    # Cases on the floor that have started (design note 031); v0 starts carry no case.
    started: set[tuple[str, str]] = field(default_factory=lambda: set[tuple[str, str]]())
    # Design note 119: each baseline's current version, and the condition items recorded.
    baselines: dict[str, int] = field(default_factory=lambda: dict[str, int]())
    items: set[tuple[str, str, int]] = field(default_factory=lambda: set[tuple[str, str, int]]())
    # Plugin tests by seq (design note 053): an approval names a passing one.
    plugin_tests: dict[int, PluginTested] = field(default_factory=lambda: dict[int, PluginTested]())
    # People in the loop (design note 060): requests by seq, the closed ones, the open ones per
    # subject, and the seq of each promotion, which a promotion review names.
    requests: dict[int, PersonRequested] = field(
        default_factory=lambda: dict[int, PersonRequested]()
    )
    closed: set[int] = field(default_factory=lambda: set[int]())
    open_by_subject: dict[tuple[str, str], list[int]] = field(
        default_factory=lambda: dict[tuple[str, str], list[int]]()
    )
    promotions: dict[tuple[str, str, str], int] = field(
        default_factory=lambda: dict[tuple[str, str, str], int]()
    )


def _case_key(task_id: str, case: str | None) -> str:
    """Open, started and graded episodes are keyed on the case when there is one (note 031)."""
    return case if case is not None else task_id


def _queued(seen: "_Seen", department: str, key: str) -> bool:
    return seen.open_tasks.get((department, key), 0) > 0


def _working(seen: "_Seen", key: EpisodeKey) -> bool:
    return any(e.key == key for e in seen.episodes)


def _graded_episode(seen: "_Seen", key: EpisodeKey, episode_id: str) -> _OpenEpisode | str:
    """The open episode a grade is for, or the problem's code. A grade names its episode's id;
    when the start named none (the floor, logs before note 069), the grade is for the first
    ungraded open episode of its key without an id."""
    named = next((e for e in seen.episodes if e.id == episode_id), None)
    if named is not None:
        return "graded_twice" if named.graded else named
    anonymous = [e for e in seen.episodes if e.id is None and e.key == key]
    if not anonymous:
        return "episode_not_started"
    return next((e for e in anonymous if not e.graded), "graded_twice")


def _completed_episode(
    seen: "_Seen", key: EpisodeKey, episode_id: str | None
) -> _OpenEpisode | None:
    """The open episode a completion closes: the one its id names, else one of its key, a
    graded one first, one without an id first."""
    named = next((e for e in seen.episodes if episode_id is not None and e.id == episode_id), None)
    if named is not None:
        return named
    same = [e for e in seen.episodes if e.key == key]
    return min(
        same,
        key=lambda e: (not e.graded, e.id is not None, seen.episodes.index(e)),
        default=None,
    )


def _seen(log: Log) -> _Seen:
    started = next((e.payload for e in log if isinstance(e.payload, RunStarted)), None)
    return _Seen(
        agents={a.id: a for a in started.agents} if started else {},
        departments=frozenset(d.id for d in started.departments) if started else frozenset(),
        layout=started.layout if started else None,
    )


def _observe(seen: _Seen, envelope: Envelope) -> None:
    match envelope.payload:
        case DayStarted(layout=layout):
            seen.layout = layout
        case TaskQueued(department=d, task_id=t, case=c):
            task = (d, _case_key(t, c))
            seen.open_tasks[task] = seen.open_tasks.get(task, 0) + 1
        case TaskWithdrawn(department=d, task_id=t, case=c):
            _done_task(seen, (d, _case_key(t, c)))
        case EpisodeStarted(agent=a, department=d, task_id=t, case=c, episode_id=episode_id):
            seen.episodes.append(_OpenEpisode(key=(a, d, _case_key(t, c)), id=episode_id))
            if c is not None:
                seen.started.add((d, c))
        case EpisodeGraded(agent=a, department=d, task_id=t, case=c, episode_id=episode_id):
            found = _graded_episode(seen, (a, d, _case_key(t, c)), episode_id)
            if isinstance(found, _OpenEpisode):
                found.graded = True
        case EpisodeCompleted(agent=a, department=d, task_id=t, case=c, episode_id=episode_id):
            closed = _completed_episode(seen, (a, d, _case_key(t, c)), episode_id)
            if closed is not None:
                seen.episodes.remove(closed)
            _done_task(seen, (d, _case_key(t, c)))
        case EpisodeAborted(agent=a, department=d, task_id=t, episode_id=episode_id):
            closed = _completed_episode(seen, (a, d, _case_key(t, None)), episode_id)
            if closed is not None:
                seen.episodes.remove(closed)
        case ArtefactRegistered(artefact_id=artefact, kind=kind):
            seen.artefacts[artefact] = kind
        case CandidateProposed(agent=a, layer=layer, candidate=c):
            seen.proposed.add((a, layer, c))
        case GateDecided(agent=a, layer=layer, candidate=c) as decision:
            seen.decisions[envelope.seq] = decision
            seen.latest[(a, layer, c)] = envelope.seq
        case ArtefactPromoted(agent=a, layer=layer, artefact=artefact):
            seen.active[(a, layer)] = artefact
            seen.promoted.setdefault((a, layer), set()).add(artefact)
            seen.promotions[(a, layer, artefact)] = envelope.seq
        case RolledBack(agent=a, layer=layer, restored=restored):
            seen.active[(a, layer)] = restored
        case ExperimentStarted():
            seen.experiment = True
        case EnvironmentScored(department=d, candidate=c, solvable=solvable):
            seen.scored[c] = (d, solvable)
        case EnvironmentAdopted(department=d, variants=variants):
            seen.curricula[d] = variants
        case PluginTested() as tested:
            seen.plugin_tests[envelope.seq] = tested
        case BaselineVersionAdopted(baseline=baseline, version=version):
            seen.baselines[baseline] = version
        case ConditionItemRecorded(condition=condition, task_digest=digest, repeat=repeat):
            seen.items.add((condition, digest, repeat))
        case PersonRequested(subject=subject) as request:
            seen.requests[envelope.seq] = request
            seen.open_by_subject.setdefault((subject.kind, subject.id), []).append(envelope.seq)
        case _:
            pass
    named = _named_request(envelope.payload)
    if named is not None and named in seen.requests and named not in seen.closed:
        seen.closed.add(named)
        subject = seen.requests[named].subject
        seen.open_by_subject[(subject.kind, subject.id)].remove(named)


def _done_task(seen: _Seen, task: tuple[str, str]) -> None:
    left = seen.open_tasks.get(task, 0) - 1
    if left > 0:
        seen.open_tasks[task] = left
    else:
        seen.open_tasks.pop(task, None)


def _semantic_problems(log: Log) -> Problems:
    problems: list[Problem] = []
    state = fold(())
    seen = _seen(log)
    for envelope in log:
        problems.extend(_event_problems(state, envelope, seen))
        state = apply(state, envelope)
        _observe(seen, envelope)
    return tuple(problems)


def _problem(envelope: Envelope, code: str, message: str) -> Problem:
    return Problem(code=code, message=message, seq=envelope.seq)


def _event_problems(state: RunState, envelope: Envelope, seen: _Seen) -> Problems:
    payload = envelope.payload
    if isinstance(payload, RunStarted):
        return (
            ()
            if envelope.seq == 0
            else (_problem(envelope, "run_restarted", "RunStarted must be the first event"),)
        )
    if envelope.seq == 0:
        return (_problem(envelope, "no_run", "the first event must be RunStarted"),)
    problems = _reference_problems(envelope, seen)
    if problems:
        return problems
    match payload:
        case AgentMoved():
            return _move_problems(state, envelope, payload, seen)
        case EpisodeStarted():
            return _start_problems(envelope, payload, seen)
        case EpisodeGraded():
            key = (payload.agent, payload.department, _case_key(payload.task_id, payload.case))
            found = _graded_episode(seen, key, payload.episode_id)
            if found == "episode_not_started":
                return (
                    _problem(
                        envelope, "episode_not_started", "episode graded without being started"
                    ),
                )
            if found == "graded_twice":
                return (_problem(envelope, "graded_twice", "episode graded twice"),)
            return ()
        case EpisodeCompleted():
            key = (payload.agent, payload.department, _case_key(payload.task_id, payload.case))
            if _completed_episode(seen, key, payload.episode_id) is None:
                return (
                    _problem(
                        envelope, "episode_not_started", "episode completed without being started"
                    ),
                )
            return ()
        case _:
            return _floor_problems(envelope, seen) or (
                _registry_problems(envelope, seen) + _people_problems(envelope, seen)
            )


def _reference_problems(envelope: Envelope, seen: _Seen) -> Problems:
    payload = envelope.payload
    agent = getattr(payload, "agent", None)
    department = getattr(payload, "department", None)
    problems: list[Problem] = []
    if getattr(payload, "layer", None) == "improver":
        # Design note 048: on the improver layer the agent field names an improver kind, or
        # one note 121 retired in a log recorded before.
        if agent not in IMPROVER_KINDS and agent not in RETIRED_KINDS:
            problems.append(
                _problem(envelope, "unknown_improver", f"{agent!r} is not an improver kind")
            )
    elif isinstance(agent, str) and agent and agent not in seen.agents:
        # An empty agent names none (design note 143: an experiment over the scenarios).
        problems.append(_problem(envelope, "unknown_agent", f"agent {agent!r} is not declared"))
    if isinstance(department, str) and department not in seen.departments:
        problems.append(
            _problem(envelope, "unknown_department", f"department {department!r} is not declared")
        )
    return tuple(problems)


def _move_problems(state: RunState, envelope: Envelope, move: AgentMoved, seen: _Seen) -> Problems:
    current = next(a for a in state.agents if a.id == move.agent).tile
    if current is None:
        return (
            _problem(
                envelope, "agent_not_placed", f"agent {move.agent!r} moves before being placed"
            ),
        )
    steps = zip((current, *move.path[:-1]), move.path, strict=True)
    if not all(adjacent(a, b) for a, b in steps):
        return (_problem(envelope, "path_jumps", "path steps between non-adjacent tiles"),)
    if seen.layout is not None and not all(walkable(seen.layout, t) for t in move.path):
        return (_problem(envelope, "path_blocked", "path crosses a wall"),)
    badges = seen.agents[move.agent].badges
    denied = sorted(d for d in _departments_entered(seen.layout, move) if d not in badges)
    if denied:
        message = f"agent {move.agent!r} has no badge for {', '.join(denied)}"
        return (_problem(envelope, "badge_denied", message),)
    return ()


def _departments_entered(layout: TownLayout | None, move: AgentMoved) -> frozenset[str]:
    rooms = (room_at(layout, tile) for tile in move.path) if layout is not None else ()
    entered = {room.department for room in rooms if room is not None}
    return frozenset(entered | ({move.department} if move.department is not None else set()))


def _start_problems(envelope: Envelope, start: EpisodeStarted, seen: _Seen) -> Problems:
    if start.department not in seen.agents[start.agent].badges:
        return (
            _problem(
                envelope,
                "badge_denied",
                f"agent {start.agent!r} has no badge for {start.department}",
            ),
        )
    if start.case is not None and (start.department, start.case) in seen.started:
        return (
            _problem(
                envelope,
                "case_started_twice",
                f"case {start.case!r} in {start.department} has already started",
            ),
        )
    if not _queued(seen, start.department, _case_key(start.task_id, start.case)):
        return (
            _problem(
                envelope,
                "task_not_open",
                f"task {start.task_id!r} is not open in {start.department}",
            ),
        )
    return ()


# --- Floor rules (design notes 031 to 034) -------------------------------------------------


def _floor_problems(envelope: Envelope, seen: _Seen) -> Problems:
    match envelope.payload:
        case DayStarted(agents=bundles):
            unknown = sorted(b.agent for b in bundles if b.agent not in seen.agents)
            if unknown:
                return (
                    _problem(
                        envelope, "unknown_agent", f"bundles for undeclared agents: {unknown}"
                    ),
                )
            homeless = sorted(b.agent for b in bundles if b.home not in seen.agents[b.agent].badges)
            if homeless:
                return (
                    _problem(
                        envelope, "badge_denied", f"agents homed without the badge: {homeless}"
                    ),
                )
            return ()
        case TaskWithdrawn(department=d, task_id=t, case=c):
            key = _case_key(t, c)
            if not _queued(seen, d, key) or (c is not None and (d, c) in seen.started):
                return (_problem(envelope, "task_not_waiting", f"{key!r} is not waiting in {d}"),)
            return ()
        case CaseHandedOff(agent=a, department=d, task_id=t, case=c):
            if not _working(seen, (a, d, _case_key(t, c))):
                return (
                    _problem(
                        envelope, "episode_not_started", "case handed off without being started"
                    ),
                )
            return ()
        case PlanMade(agent=a, blocks=blocks):
            outside = sorted({b.department for b in blocks} - set(seen.agents[a].badges))
            if outside:
                return (
                    _problem(
                        envelope,
                        "badge_denied",
                        f"plan of {a!r} names {', '.join(outside)} without the badge",
                    ),
                )
            return ()
        case MemoryRecorded(agent=a, memory=m):
            expected = memory_id(a, m.kind, m.text, m.minute, m.importance, m.department, m.cites)
            if m.id != expected:
                return (_problem(envelope, "memory_id_mismatch", "memory id is not its content's"),)
            return ()
        case _:
            return ()


# --- Registry rules (design note 020) ------------------------------------------------------


def _unregistered(envelope: Envelope, seen: _Seen, *ids: str) -> Problems:
    return tuple(
        _problem(envelope, "unknown_artefact", f"artefact {artefact} is not registered")
        for artefact in ids
        if artefact not in seen.artefacts
    )


def _registry_problems(envelope: Envelope, seen: _Seen) -> Problems:
    match envelope.payload:
        case CandidateProposed(candidate=candidate, parent=parent, improver_config=config):
            return _unregistered(envelope, seen, candidate, parent, *((config,) if config else ()))
        case CandidateEvaluated(candidate=candidate, improver_config=config):
            return _unregistered(envelope, seen, candidate, *((config,) if config else ()))
        case MetaEvaluated() as probe:
            # Design note 049: a probe names a registered config and a declared agent.
            unknown = (
                ()
                if probe.probe_agent in seen.agents
                else (
                    _problem(
                        envelope,
                        "unknown_agent",
                        f"agent {probe.probe_agent!r} is not declared",
                    ),
                )
            )
            config = probe.improver_config
            return (
                *unknown,
                *_unregistered(envelope, seen, probe.config, *((config,) if config else ())),
            )
        case GateDecided() as decision:
            return _decision_problems(envelope, decision, seen)
        case ArtefactPromoted() as promotion:
            return _promotion_problems(envelope, promotion, seen)
        case PromotionDeclined() as declined:
            found = seen.decisions.get(declined.gate)
            if found is None or (found.agent, found.layer, found.candidate) != (
                declined.agent,
                declined.layer,
                declined.candidate,
            ):
                return (
                    _problem(
                        envelope,
                        "gate_decision_mismatch",
                        f"seq {declined.gate} is not a gate decision on this candidate",
                    ),
                )
            return ()
        case RolledBack() as rollback:
            return _rollback_problems(envelope, rollback, seen)
        case ExperimentStarted():
            if seen.experiment:
                return (
                    _problem(envelope, "experiment_restarted", "a run holds one experiment arm"),
                )
            return ()
        case SealedMeasured(artefact=artefact, reference=reference):
            return _unregistered(envelope, seen, artefact, reference)
        case EnvironmentProposed(candidate=candidate, parent=parent):
            return _unregistered(envelope, seen, candidate, *((parent,) if parent else ()))
        case EnvironmentScored(candidate=candidate):
            return _unregistered(envelope, seen, candidate)
        case VerifierTouchAttempted(environment=environment):
            return _unregistered(envelope, seen, environment)
        case EnvironmentAdopted() as adoption:
            return _adoption_problems(envelope, adoption, seen)
        # The model layer (notes 045 and 046): a decision or an adapter names a known route.
        case TriageDecided(route=route) | AdapterTrained(route=route):
            return _unregistered(envelope, seen, route)
        case PluginProposed() | PluginTested() | PluginApproved():
            return _plugin_problems(envelope, seen)
        # Design note 119: a version follows the current one, and an item is recorded once.
        case BaselineVersionAdopted() as adopted:
            return _baseline_problems(envelope, adopted, seen)
        case ConditionItemRecorded(condition=condition, task_digest=digest, repeat=repeat):
            if (condition, digest, repeat) in seen.items:
                return (
                    _problem(
                        envelope,
                        "item_recorded_twice",
                        f"condition {condition} already holds repeat {repeat} of {digest}",
                    ),
                )
            return ()
        case ConditionWaived(fields=fields):
            versions = [f for f in fields if f.startswith(MODEL_VERSION_FIELDS)]
            if versions:
                return (
                    _problem(
                        envelope,
                        "waiver_model_version",
                        "a changed model version needs a person's new scan, never a waiver: "
                        + ", ".join(versions),
                    ),
                )
            return ()
        case BlockLooked(approved=True) if envelope.actor.kind not in PERSONS:
            return (
                _problem(envelope, "look_needs_person", "only a person approves an extra look"),
            )
        # Design note 098 (B098.4), notes 105 and 106: a layer experiment, a comparison and a
        # model frontier run only in their quarantined experiment run.
        case (
            LabPlanned()
            | LabStepped()
            | LabStopped()
            | LabMeasured()
            | LabInterrupted()
            | LabStepStarted()
            | PhaseDiagnosed()
            | LoopPlanned()
            | AttemptProposed()
            | PhaseFinished()
            | ComparisonRegistered()
            | CandidateFrozen()
            | ComparisonLayerStarted()
            | ComparisonBlockStarted()
            | ComparisonBlockPlayed()
            | ComparisonArmStopped()
            | ComparisonClaimed()
            | HandOverRecorded()
            | FrontierBatchPlayed()
            | FrontierArmDropped()
            | FrontierChosen()
        ):
            if not seen.experiment:
                return (
                    _problem(
                        envelope,
                        "lab_outside_experiment",
                        "a layer experiment's events belong in an experiment's run",
                    ),
                )
            return ()
        case _:
            return ()


# Design note 119: the fingerprint fields that name a model version, which no waiver covers.
MODEL_VERSION_FIELDS = ("returned_models", "model:")


def _baseline_problems(
    envelope: Envelope, adopted: BaselineVersionAdopted, seen: _Seen
) -> Problems:
    """B119.1: a version follows its baseline's current one, and names it as its parent."""
    current = seen.baselines.get(adopted.baseline, 0)
    if adopted.version != current + 1:
        return (
            _problem(
                envelope,
                "baseline_version",
                f"{adopted.baseline} is at version {current}: the next is {current + 1}",
            ),
        )
    if (adopted.parent or 0) != current:
        return (
            _problem(
                envelope,
                "baseline_parent",
                f"parent: version {adopted.version} of {adopted.baseline} must name {current}",
            ),
        )
    return ()


def _not_plugins(envelope: Envelope, seen: _Seen, *ids: str) -> Problems:
    return tuple(
        _problem(envelope, "not_a_plugin", f"artefact {artefact} is a {seen.artefacts[artefact]}")
        for artefact in ids
        if artefact in seen.artefacts and seen.artefacts[artefact] != "plugin"
    )


def _plugin_problems(envelope: Envelope, seen: _Seen) -> Problems:
    """Plugins (note 053): events name registered plugin artefacts; only the system records a
    test; an approval (a person's, by `HUMAN_ONLY`) names a passing test of the same plugin."""
    payload = envelope.payload
    match payload:
        case PluginProposed(candidate=candidate, parent=parent):
            ids = (candidate, *((parent,) if parent else ()))
        case (
            PluginTested(candidate=candidate)
            | PluginRungs(candidate=candidate)
            | PluginApproved(candidate=candidate)
        ):
            ids = (candidate,)
        case _:
            return ()
    problems = _unregistered(envelope, seen, *ids) or _not_plugins(envelope, seen, *ids)
    if problems:
        return problems
    if isinstance(payload, PluginTested | PluginRungs) and envelope.actor.kind != "system":
        return (
            _problem(
                envelope,
                "test_by_system_only",
                "a plugin's test is recorded by the system from the sandbox's report",
            ),
        )
    if isinstance(payload, PluginApproved):
        test = seen.plugin_tests.get(payload.test)
        if test is None or not test.passed or test.candidate != payload.candidate:
            return (
                _problem(
                    envelope,
                    "approval_needs_passing_test",
                    f"seq {payload.test} is not a passing test of {payload.candidate}",
                ),
            )
    return ()


def _adoption_problems(envelope: Envelope, adoption: EnvironmentAdopted, seen: _Seen) -> Problems:
    """A person adopts a curriculum; the system only inside an experiment run (note 027)."""
    problems: list[Problem] = []
    actor = envelope.actor.kind
    if not (actor == "human" or (actor == "system" and seen.experiment)):
        problems.append(
            _problem(
                envelope,
                "adoption_needs_person",
                "a curriculum is adopted by a person, or by the system in an experiment run",
            )
        )
    for variant in adoption.variants:
        if seen.scored.get(variant) != (adoption.department, True):
            problems.append(
                _problem(
                    envelope,
                    "variant_not_solvable",
                    f"{variant} was not scored solvable for {adoption.department}",
                )
            )
    if adoption.previous != seen.curricula.get(adoption.department, ()):
        problems.append(
            _problem(envelope, "previous_not_active", "previous is not the adopted curriculum")
        )
    return tuple(problems)


def _decision_problems(envelope: Envelope, decision: GateDecided, seen: _Seen) -> Problems:
    key = (decision.agent, decision.layer)
    if (*key, decision.candidate) not in seen.proposed:
        return (
            _problem(
                envelope,
                "candidate_not_proposed",
                f"{decision.candidate} was not proposed for {decision.agent} ({decision.layer})",
            ),
        )
    if seen.active.get(key) != decision.incumbent:
        return (
            _problem(
                envelope,
                "stale_incumbent",
                "the decision's incumbent is not the active artefact",
            ),
        )
    return ()


def _promotion_problems(envelope: Envelope, promotion: ArtefactPromoted, seen: _Seen) -> Problems:
    key = (promotion.agent, promotion.layer)
    problems = list(_unregistered(envelope, seen, promotion.artefact))
    if promotion.previous != seen.active.get(key):
        problems.append(
            _problem(envelope, "previous_not_active", "previous is not the active artefact")
        )
    if promotion.gate is None:
        is_seed = (
            not seen.promoted.get(key)
            and envelope.actor.kind == "system"
            and promotion.reason == SEED_REASON
        )
        if not is_seed:
            problems.append(
                _problem(
                    envelope,
                    "promotion_without_gate",
                    "only the seed is promoted without a gate decision",
                )
            )
        return tuple(problems)
    decision = seen.decisions.get(promotion.gate)
    if decision is None or (decision.agent, decision.layer, decision.candidate) != (
        promotion.agent,
        promotion.layer,
        promotion.artefact,
    ):
        problems.append(
            _problem(
                envelope,
                "gate_decision_mismatch",
                f"seq {promotion.gate} is not a gate decision on this artefact",
            )
        )
        return tuple(problems)
    if decision.outcome == "reject":
        problems.append(_problem(envelope, "gate_rejected", "the gate rejected this artefact"))
    if seen.latest.get(
        (*key, promotion.artefact)
    ) != promotion.gate or decision.incumbent != seen.active.get(key):
        problems.append(
            _problem(
                envelope,
                "stale_gate_decision",
                "the gate decided against an artefact that is no longer active, "
                "or a later decision exists",
            )
        )
    if (decision.mode == "supervised" or decision.outcome == "hold") and (
        envelope.actor.kind not in PERSONS
    ):
        problems.append(
            _problem(
                envelope,
                "promotion_needs_person",
                f"a {decision.mode} {decision.outcome} is promoted by a person only",
            )
        )
    return tuple(problems)


def _rollback_problems(envelope: Envelope, rollback: RolledBack, seen: _Seen) -> Problems:
    key = (rollback.agent, rollback.layer)
    problems: list[Problem] = []
    if seen.active.get(key) != rollback.undone:
        problems.append(
            _problem(envelope, "rollback_not_active", "the undone artefact is not active")
        )
    if rollback.restored == rollback.undone or rollback.restored not in seen.promoted.get(
        key, set()
    ):
        problems.append(
            _problem(
                envelope,
                "rollback_target_unknown",
                f"{rollback.restored} was never promoted for {rollback.agent} ({rollback.layer})",
            )
        )
    return tuple(problems)


# --- People in the loop (design note 060) --------------------------------------------------


def _named_request(payload: Payload) -> int | None:
    """The request an event answers or withdraws, if it names one."""
    match payload:
        case (
            ArtefactPromoted(request=request)
            | PromotionDeclined(request=request)
            | RolledBack(request=request)
            | PluginApproved(request=request)
            | EpisodeReviewed(request=request)
        ):
            return request
        case RequestAcknowledged(request=request) | RequestWithdrawn(request=request):
            return request
        case _:
            return None


def _answers(payload: Payload, seen: _Seen) -> frozenset[tuple[str, str]] | None:
    """The subjects an event can answer, or none when it answers no request (B060.5)."""
    match payload:
        case ArtefactPromoted(gate=None):
            return None
        case ArtefactPromoted(gate=int() as gate) | PromotionDeclined(gate=gate):
            return frozenset({("decision", str(gate))})
        case RolledBack(agent=a, layer=layer, undone=undone):
            promoted = seen.promotions.get((a, layer, undone))
            return frozenset() if promoted is None else frozenset({("promotion", str(promoted))})
        case PluginApproved(candidate=candidate):
            return frozenset({("plugin", candidate)})
        case EpisodeReviewed(episode_id=episode, case=case):
            found = {("episode", episode), ("alarm", episode)}
            return frozenset(found | ({("case", case)} if case is not None else set()))
        case RequestAcknowledged(request=request, verdict=verdict):
            named = seen.requests.get(request)
            kind = "promotion" if verdict == "kept" else "alarm"
            return frozenset() if named is None else frozenset({(kind, named.subject.id)})
        case _:
            return None


def _subject_problems(envelope: Envelope, subject: RequestSubject, seen: _Seen) -> Problems:
    """A decision or promotion subject names an event of that kind earlier in the log."""
    if subject.kind not in ("decision", "promotion"):
        return ()
    decision = subject.kind == "decision"
    known = seen.decisions.keys() if decision else seen.promotions.values()
    if not subject.id.isdigit() or int(subject.id) not in known:
        what = "a gate decision" if decision else "a promotion"
        return (_problem(envelope, "unknown_subject", f"seq {subject.id} is not {what}"),)
    return ()


def _open_request_problems(envelope: Envelope, request: int, seen: _Seen) -> Problems:
    if request not in seen.requests:
        return (_problem(envelope, "unknown_request", f"seq {request} is not a request"),)
    if request in seen.closed:
        return (_problem(envelope, "request_closed", f"the request at seq {request} is closed"),)
    return ()


def _people_problems(envelope: Envelope, seen: _Seen) -> Problems:
    """Requests, answers and judges' scores (B060.1 to B060.13)."""
    payload = envelope.payload
    actor = envelope.actor.kind
    match payload:
        case PersonRequested(subject=subject):
            if actor != "system":
                return (
                    _problem(
                        envelope, "request_by_system_only", "only the system raises a request"
                    ),
                )
            return _subject_problems(envelope, subject, seen)
        case RequestWithdrawn(request=request):
            if actor != "system":
                return (
                    _problem(
                        envelope,
                        "withdrawal_by_system_only",
                        "only the system withdraws a request",
                    ),
                )
            return _open_request_problems(envelope, request, seen)
        case EvaluationScored():
            if actor != "system":
                return (
                    _problem(
                        envelope,
                        "evaluation_by_system_only",
                        "a judge's score is recorded by the system",
                    ),
                )
            return ()
        case _:
            pass
    subjects = _answers(payload, seen)
    if subjects is None:
        return ()
    named = _named_request(payload)
    if named is None:
        if actor == "simulated_person":
            return (
                _problem(
                    envelope,
                    "simulated_needs_request",
                    "a simulated person answers only a request that names it",
                ),
            )
        waiting = sorted(seq for s in subjects for seq in seen.open_by_subject.get(s, ()))
        if waiting:
            return (
                _problem(
                    envelope,
                    "request_not_named",
                    f"the request at seq {waiting[0]} is open on this subject; name it",
                ),
            )
        return ()
    problems = _open_request_problems(envelope, named, seen)
    if problems:
        return problems
    request = seen.requests[named]
    if (request.subject.kind, request.subject.id) not in subjects:
        return (
            _problem(
                envelope,
                "answer_does_not_fit",
                f"a {payload.type} does not answer a request on {request.subject.kind} "
                f"{request.subject.id}",
            ),
        )
    if actor in PERSONS and actor not in request.answerers:
        return (
            _problem(
                envelope,
                "answerer_not_allowed",
                f"the request at seq {named} may be answered by {', '.join(request.answerers)}",
            ),
        )
    return ()
