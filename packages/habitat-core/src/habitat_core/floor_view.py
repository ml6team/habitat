"""The floor as the inspector and the Agent view see it: a projection of a town run's log
(design notes 031, 033 and 035). Pure."""

from collections.abc import Iterable

from .domain import Value
from .events import (
    CaseHandedOff,
    ClockAdvanced,
    DayStarted,
    Envelope,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeReviewed,
    EpisodeStarted,
    MemoryRecorded,
    PlanMade,
    TaskQueued,
    TaskWithdrawn,
)
from .floor_types import AgentBundle, Memory, PlanBlock, minutes_of, time_of
from .memory import importance_since, reflection_due
from .state import DayView, RunState, fold

LAST_OUTCOMES = 16
MEMORIES_SHOWN = 40


class CaseRow(Value):
    case: str
    task_id: str
    queued: int
    visit: str | None = None
    agent: str | None = None
    started: int | None = None


class OutcomeRow(Value):
    case: str | None
    task_id: str
    agent: str
    passed: bool
    minute: int
    trajectory: str | None = None


class HandoffRow(Value):
    case: str | None
    department: str
    task_id: str
    agent: str
    minute: int
    episode_id: str | None = None


class EventRow(Value):
    """The latest thing that happened in a department, in words."""

    minute: int
    time: str
    agent: str | None
    text: str
    trajectory: str | None = None


class PlanRow(Value):
    minute: int
    time: str
    trigger: str
    planner: str
    valid: bool
    reason: str
    blocks: tuple[PlanBlock, ...]
    tokens: int | None = None


class AgentFloor(Value):
    id: str
    name: str
    badges: tuple[str, ...]
    home: str | None
    bundle: AgentBundle | None
    plans: tuple[PlanRow, ...]
    memories: tuple[Memory, ...]
    importance: int
    reflection_due: bool
    completed: int
    verified: int


class DepartmentFloor(Value):
    id: str
    waiting: tuple[CaseRow, ...]
    working: tuple[CaseRow, ...]
    outcomes: tuple[OutcomeRow, ...]
    sla_misses: int
    handoffs: int
    latest: EventRow | None


class FloorView(Value):
    day: DayView | None
    matrix: str | None
    sla_minutes: int | None
    agents: tuple[AgentFloor, ...]
    departments: tuple[DepartmentFloor, ...]
    review: tuple[HandoffRow, ...]
    plans_today: int


def _local(day: DayStarted | None, clock: int) -> str:
    if day is None:
        return time_of(9 * 60 + clock)
    return time_of(minutes_of(day.opens) + clock - day.minute)


def floor_view(log: Iterable[Envelope]) -> FloorView:
    """Everything the floor's inspector shows, from the log alone (B033.7, B035.9)."""
    envelopes = tuple(log)
    state: RunState = fold(envelopes)
    names = {d.id for d in state.departments}
    day: DayStarted | None = None
    bundles: dict[str, AgentBundle] = {}
    open_cases: dict[str, CaseRow] = {}
    outcomes: dict[str, list[OutcomeRow]] = {d: [] for d in names}
    handoffs: list[HandoffRow] = []
    handed: dict[str, int] = {}
    trajectories: dict[str, str] = {}
    latest: dict[str, EventRow] = {}
    plans: dict[str, list[PlanRow]] = {}
    memories: dict[str, list[Memory]] = {}
    tally: dict[str, list[int]] = {}
    late: dict[str, int] = dict.fromkeys(names, 0)
    clock = 0
    agent_names = {a.id: a.name for a in state.agents}

    def note(department: str, agent: str | None, text: str, trajectory: str | None = None) -> None:
        latest[department] = EventRow(
            minute=clock, time=_local(day, clock), agent=agent, text=text, trajectory=trajectory
        )

    for envelope in envelopes:
        payload = envelope.payload
        match payload:
            case DayStarted() as started:
                day = started
                bundles = {b.agent: b for b in started.agents}
                plans = {}
            case TaskQueued(case=str() as case) as queued:
                open_cases[case] = CaseRow(
                    case=case, task_id=queued.task_id, queued=clock, visit=queued.visit
                )
                note(queued.department, None, f"case queued: task {queued.task_id}")
            case TaskWithdrawn(case=str() as case):
                open_cases.pop(case, None)
            case EpisodeStarted(case=str() as case) as start if case in open_cases:
                row = open_cases[case]
                if day is not None and clock - row.queued > day.sla_minutes:
                    late[start.department] = late.get(start.department, 0) + 1
                open_cases[case] = row.model_copy(update={"agent": start.agent, "started": clock})
                who = agent_names.get(start.agent, start.agent)
                note(start.department, start.agent, f"{who} started task {start.task_id}")
            case EpisodeGraded(case=str() as case) as graded:
                trajectories[case] = graded.trajectory
            case CaseHandedOff() as handed_off:
                handed[handed_off.department] = handed.get(handed_off.department, 0) + 1
                handoffs.append(
                    HandoffRow(
                        case=handed_off.case,
                        department=handed_off.department,
                        task_id=handed_off.task_id,
                        agent=handed_off.agent,
                        minute=clock,
                        episode_id=handed_off.episode_id,
                    )
                )
                who = agent_names.get(handed_off.agent, handed_off.agent)
                note(
                    handed_off.department,
                    handed_off.agent,
                    f"{who} handed task {handed_off.task_id} to a person",
                )
            case EpisodeReviewed() as reviewed:
                # Note 061: a review clears a handed-off case from the review desk.
                handoffs = [
                    h
                    for h in handoffs
                    if not (
                        (reviewed.case is not None and h.case == reviewed.case)
                        or (h.episode_id is not None and h.episode_id == reviewed.episode_id)
                    )
                ]
            case EpisodeCompleted() as done:
                if done.case is not None:
                    open_cases.pop(done.case, None)
                trajectory = trajectories.get(done.case) if done.case else None
                outcomes.setdefault(done.department, []).append(
                    OutcomeRow(
                        case=done.case,
                        task_id=done.task_id,
                        agent=done.agent,
                        passed=done.passed,
                        minute=clock,
                        trajectory=trajectory,
                    )
                )
                counts = tally.setdefault(done.agent, [0, 0])
                counts[0] += 1
                counts[1] += 1 if done.passed else 0
                who = agent_names.get(done.agent, done.agent)
                verdict = "verified" if done.passed else "failed"
                note(
                    done.department, done.agent, f"{who} {verdict} task {done.task_id}", trajectory
                )
            case PlanMade() as plan:
                plans.setdefault(plan.agent, []).append(
                    PlanRow(
                        minute=clock,
                        time=_local(day, clock),
                        trigger=plan.trigger,
                        planner=plan.planner,
                        valid=plan.valid,
                        reason=plan.reason,
                        blocks=plan.blocks,
                        tokens=plan.usage.tokens if plan.usage else None,
                    )
                )
            case MemoryRecorded(agent=agent, memory=memory):
                memories.setdefault(agent, []).append(memory)
            case ClockAdvanced(minute=minute):
                clock = minute
            case _:
                pass
    waiting_late: dict[str, int] = {}
    by_department: dict[str, list[CaseRow]] = {d: [] for d in names}
    case_department = _case_departments(envelopes)
    for row in open_cases.values():
        department = case_department.get(row.case)
        if department is None:
            continue
        by_department.setdefault(department, []).append(row)
        if day is not None and row.started is None and clock - row.queued > day.sla_minutes:
            waiting_late[department] = waiting_late.get(department, 0) + 1
    agents = tuple(
        AgentFloor(
            id=a.id,
            name=a.name,
            badges=a.badges,
            home=a.home,
            bundle=bundles.get(a.id),
            plans=tuple(plans.get(a.id, ())),
            memories=tuple(reversed(memories.get(a.id, ())))[:MEMORIES_SHOWN],
            importance=importance_since(memories.get(a.id, ()), None),
            reflection_due=reflection_due(memories.get(a.id, ()), None),
            completed=tally.get(a.id, [0, 0])[0],
            verified=tally.get(a.id, [0, 0])[1],
        )
        for a in state.agents
        if a.id in bundles or a.id in memories or a.id in tally
    )
    departments = tuple(
        DepartmentFloor(
            id=d.id,
            waiting=tuple(
                sorted(
                    (r for r in by_department.get(d.id, ()) if r.agent is None),
                    key=lambda r: (r.visit is None, r.queued, r.case),
                )
            ),
            working=tuple(r for r in by_department.get(d.id, ()) if r.agent is not None),
            outcomes=tuple(outcomes.get(d.id, ())[-LAST_OUTCOMES:]),
            sla_misses=late.get(d.id, 0) + waiting_late.get(d.id, 0),
            handoffs=handed.get(d.id, 0),
            latest=latest.get(d.id),
        )
        for d in state.departments
    )
    return FloorView(
        day=state.day,
        matrix=day.matrix if day else None,
        sla_minutes=day.sla_minutes if day else None,
        agents=agents,
        departments=departments,
        review=tuple(handoffs),
        plans_today=sum(len(rows) for rows in plans.values()),
    )


def _case_departments(envelopes: tuple[Envelope, ...]) -> dict[str, str]:
    return {
        e.payload.case: e.payload.department
        for e in envelopes
        if isinstance(e.payload, TaskQueued) and e.payload.case is not None
    }
