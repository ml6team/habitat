"""The town engine: a pure step function over the office floor's world (design note 031).

`open_day` places the agents and opens a working day; `step` takes one input (a minute's
tick, an executor's outcome, a plan, a visit) and returns the next world, the events to
record and what the shell must do: run a case, or make an agent a plan. Nothing here
reads a clock, a file or a random generator.
"""

import math
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Literal

from .allocation import (
    Action,
    Go,
    Take,
    allocate,
    planned_department,
    replan_due,
    rule_plan,
    validate_plan,
)
from .demand import FloorSettings, arrivals, pick_task, settings_digest
from .domain import Value
from .draws import uniform
from .events import (
    AgentMoved,
    AgentPlaced,
    AgentRef,
    ArriveInput,
    CaseHandedOff,
    ClockAdvanced,
    DayEnded,
    DayStarted,
    DepartmentRef,
    EpisodeCompleted,
    EpisodeReviewed,
    EpisodeStarted,
    EvaluationScored,
    InputRecorded,
    LeaveInput,
    Log,
    MemoryRecorded,
    Payload,
    PersonRequested,
    PlanMade,
    PlannedInput,
    RecordedInput,
    RequestAcknowledged,
    RequestWithdrawn,
    ResolvedInput,
    RunStarted,
    TaskQueued,
    TaskWithdrawn,
    VisitInput,
)
from .floor_types import (
    AgentBundle,
    ExecutorKind,
    Memory,
    PlanBlock,
    PlanReply,
    PlanTrigger,
    PlanView,
    QueueView,
    Regime,
    make_memory,
    time_of,
)
from .memory import (
    PLAN_IMPORTANCE,
    expected_pass,
    importance,
    observation_text,
    retrieve,
)
from .problems import Problem, Problems
from .splits import SplitLock, open_tasks
from .town import Tile, TownLayout, office_floor, paths_from, walk_minutes
from .workspace import Workspace, process_departments
from .world import (
    NO_PLAN,
    Case,
    Outcome,
    PlanState,
    Route,
    Worker,
    World,
    outcomes_of,
    replace_case,
    replace_worker,
    waiting,
)

CLOCK_EVERY = 5
PLAN_MEMORIES = 8
EPISODE_SEEDS = 1_000_000


# --- Inputs, outputs ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Tick:
    """One simulated minute passes."""


@dataclass(frozen=True, slots=True)
class Resolved:
    case: str
    outcome: Outcome


@dataclass(frozen=True, slots=True)
class Planned:
    agent: str
    trigger: PlanTrigger
    reply: PlanReply


@dataclass(frozen=True, slots=True)
class Visit:
    visit: str
    department: str
    task_id: str


@dataclass(frozen=True, slots=True)
class Leave:
    visit: str


@dataclass(frozen=True, slots=True)
class Arrive:
    """A case from outside the floor's own demand, such as an imported conversation."""

    department: str
    task_id: str


Input = Tick | Resolved | Planned | Visit | Leave | Arrive


@dataclass(frozen=True, slots=True)
class Emit:
    payload: Payload
    actor: Literal["system", "grader"] = "system"


@dataclass(frozen=True, slots=True)
class Run:
    """Run `case` for `agent`: the shell asks its executor and answers with `Resolved`."""

    agent: str
    case: str
    department: str
    task_id: str
    visit: str | None
    seed: int
    context: str | None


@dataclass(frozen=True, slots=True)
class PlanRequest:
    """Make `agent` a plan: the shell asks the planner and answers with `Planned`."""

    agent: str
    trigger: PlanTrigger
    view: PlanView


Request = Run | PlanRequest


@dataclass(frozen=True, slots=True)
class Step:
    world: World
    emitted: tuple[Emit, ...] = ()
    requests: tuple[Request, ...] = ()


class FloorAgent(Value):
    """An agent as the floor needs it: identity, badges and the day's bundle."""

    id: str
    name: str
    badges: tuple[str, ...]
    bundle: AgentBundle


# --- Opening a day -------------------------------------------------------------------------


def _home_seats(layout: TownLayout, agents: tuple[FloorAgent, ...]) -> dict[str, Tile | None]:
    """Home agents take their room's seats in id order; spare seats are hot desks."""
    seats: dict[str, Tile | None] = {}
    for room in layout.rooms:
        homed = sorted((a for a in agents if a.bundle.home == room.department), key=lambda a: a.id)
        for index, agent in enumerate(homed):
            seats[agent.id] = room.seats[index] if index < len(room.seats) else None
    return seats


def _routes(
    layout: TownLayout, agents: tuple[FloorAgent, ...]
) -> dict[tuple[str, Tile, Tile], Route]:
    """Paths between every pair of seats in each agent's badge rooms, under its badges."""
    found: dict[tuple[str, Tile, Tile], Route] = {}
    for agent in agents:
        seats = tuple(s for r in layout.rooms if r.department in agent.badges for s in r.seats)
        for start in seats:
            for goal, path in paths_from(layout, start, seats, agent.badges).items():
                found[(agent.id, start, goal)] = path
    return found


def open_day(
    *,
    seed: int,
    regime: Regime,
    executor: ExecutorKind,
    settings: FloorSettings,
    layout: TownLayout,
    departments: tuple[str, ...],
    tasks: Mapping[str, tuple[str, ...]],
    agents: tuple[FloorAgent, ...],
    day: int,
    clock: int,
    record: tuple[tuple[str, str, bool], ...] = (),
    memories: Mapping[str, tuple[Memory, ...]] | None = None,
    matrix: str | None = None,
    next_case: int = 1,
    capacity: int | None = None,
) -> Step:
    """A new working day: `DayStarted`, every agent at its seat, and the first plans asked."""
    seats = _home_seats(layout, agents)
    spawn = layout.spawn[0] if layout.spawn else Tile(x=0, y=0)
    workers = tuple(
        Worker(
            id=a.id,
            name=a.name,
            badges=a.badges,
            home=a.bundle.home,
            context=a.bundle.context,
            tile=seats.get(a.id) or spawn,
            seat=seats.get(a.id),
            room=a.bundle.home if seats.get(a.id) else None,
            status="idle",
            case=None,
            arrives=None,
            previous=None,
            harness=a.bundle.profile,
        )
        for a in sorted(agents, key=lambda a: a.id)
    )
    world = World(
        seed=seed,
        regime=regime,
        executor=executor,
        settings=settings,
        layout=layout,
        departments=departments,
        tasks=dict(tasks),
        routes=_routes(layout, agents),
        day=day,
        day_start=clock,
        clock=clock,
        workers=workers,
        cases=(),
        next_case=next_case,
        record=record,
        plans={},
        memories=dict(memories or {}),
        ended=False,
        matrix=matrix,
        capacity=capacity,
    )
    emitted = [
        Emit(ClockAdvanced(minute=clock)),
        Emit(
            DayStarted(
                day=day,
                minute=clock,
                opens=settings.opens,
                closes=settings.closes,
                regime=regime,
                executor=executor,
                settings=settings_digest(settings),
                sla_minutes=settings.sla_minutes,
                walk_tiles_per_minute=settings.walk_tiles_per_minute,
                layout=layout,
                agents=tuple(a.bundle for a in sorted(agents, key=lambda a: a.id)),
                matrix=matrix,
                floor=settings,
                tasks={d: tuple(tasks.get(d, ())) for d in departments},
                capacity=capacity,
            )
        ),
        *(Emit(AgentPlaced(agent=w.id, tile=w.tile, department=w.room)) for w in workers),
    ]
    if regime != "self_organised":
        return Step(world=world, emitted=tuple(emitted))
    requests = tuple(
        PlanRequest(agent=w.id, trigger="day_start", view=plan_view(world, w)) for w in workers
    )
    plans = {r.agent: replace(NO_PLAN, pending=True) for r in requests}
    return Step(world=replace(world, plans=plans), emitted=tuple(emitted), requests=requests)


# --- Stepping ------------------------------------------------------------------------------


def step(world: World, given: Input) -> Step:
    match given:
        case Tick():
            return _tick(world)
        case Resolved(case=case_id, outcome=outcome):
            return _resolved(world, case_id, outcome)
        case Planned(agent=agent, trigger=trigger, reply=reply):
            return _planned(world, agent, trigger, reply)
        case Visit(visit=visit, department=department, task_id=task_id):
            return _visit(world, visit, department, task_id)
        case Leave(visit=visit):
            return _leave(world, visit)
        case Arrive(department=department, task_id=task_id):
            return _arrive_case(world, department, task_id)


@dataclass(slots=True)
class _Out:
    """Collects one step's events and requests; local to a single call of `step`."""

    world: World
    emitted: list[Emit]
    requests: list[Request]

    def emit(self, payload: Payload, actor: Literal["system", "grader"] = "system") -> None:
        self.emitted.append(Emit(payload, actor))

    def done(self) -> Step:
        return Step(world=self.world, emitted=tuple(self.emitted), requests=tuple(self.requests))


def _tick(world: World) -> Step:
    if world.ended:
        return Step(world=world)
    out = _Out(world=replace(world, clock=world.clock + 1), emitted=[], requests=[])
    clock = out.world.clock
    due = sorted(
        (
            c
            for c in out.world.cases
            if c.started is not None
            and c.outcome is not None
            and c.started + c.outcome.minutes <= clock
        ),
        key=lambda c: (c.started or 0, c.id),
    )
    for case in due:
        _complete(out, case)
    for worker in sorted(out.world.workers, key=lambda w: w.id):
        if worker.status == "walking" and worker.arrives is not None and worker.arrives <= clock:
            _arrive(out, worker)
    if out.world.local < out.world.closes:
        _arrivals(out)
        for action in allocate(out.world):
            _act(out, action)
    if out.world.regime == "self_organised":
        _replans(out)
    _maybe_end(out)
    if out.emitted or clock % CLOCK_EVERY == 0:
        out.emitted.insert(0, Emit(ClockAdvanced(minute=clock)))
    return out.done()


def _arrivals(out: _Out) -> None:
    w = out.world
    for department in arrivals(w.settings, w.seed, w.day, w.local, w.departments):
        tasks = w.tasks.get(department, ())
        if not tasks:
            continue
        _queue(out, department, pick_task(tasks, w.seed, w.day, w.local, department), None)


def _queue(out: _Out, department: str, task_id: str, visit: str | None) -> Case:
    w = out.world
    case = Case(
        id=f"d{w.day}c{w.next_case:04d}",
        department=department,
        task_id=task_id,
        queued=w.clock,
        visit=visit,
    )
    out.world = replace(w, cases=(*w.cases, case), next_case=w.next_case + 1)
    out.emit(TaskQueued(department=department, task_id=task_id, case=case.id, visit=visit))
    return case


def _act(out: _Out, action: Action) -> None:
    w = out.world
    worker = w.worker(action.agent)
    case = w.case(action.case)
    if case is None or case.agent is not None:
        return
    match action:
        case Take():
            _start(out, worker, case)
        case Go(seat=seat, path=path):
            arrives = w.clock + walk_minutes(path, w.settings.walk_tiles_per_minute)
            moved = replace(
                worker,
                tile=path[-1],
                seat=seat,
                room=case.department,
                status="walking",
                case=case.id,
                arrives=arrives,
            )
            out.world = replace(
                w,
                workers=replace_worker(w, moved),
                cases=replace_case(w, replace(case, agent=worker.id)),
            )
            out.emit(AgentMoved(agent=worker.id, path=path, department=case.department))


def _start(out: _Out, worker: Worker, case: Case) -> None:
    w = out.world
    seed = int(uniform(w.seed, "episode", case.id) * EPISODE_SEEDS)
    working = replace(worker, status="working", case=case.id, arrives=None)
    started = replace(case, agent=worker.id, started=w.clock)
    out.world = replace(w, workers=replace_worker(w, working), cases=replace_case(w, started))
    out.emit(
        EpisodeStarted(
            agent=worker.id,
            department=case.department,
            task_id=case.task_id,
            split="train",
            seed=seed,
            context=worker.context,
            case=case.id,
            visit=case.visit,
            harness=worker.harness,
        )
    )
    out.requests.append(
        Run(
            agent=worker.id,
            case=case.id,
            department=case.department,
            task_id=case.task_id,
            visit=case.visit,
            seed=seed,
            context=worker.context,
        )
    )


def _arrive(out: _Out, worker: Worker) -> None:
    w = out.world
    seated = replace(worker, status="idle", arrives=None)
    out.world = replace(w, workers=replace_worker(w, seated))
    held = out.world.case(worker.case) if worker.case else None
    if held is not None and held.started is None:
        _start(out, seated, held)
    elif worker.case is not None:
        # The reserved case was withdrawn while the agent walked.
        out.world = replace(
            out.world, workers=replace_worker(out.world, replace(seated, case=None))
        )


def _complete(out: _Out, case: Case) -> None:
    w = out.world
    outcome = case.outcome
    if outcome is None or case.agent is None:
        return
    worker = w.worker(case.agent)
    passes, fails = outcomes_of(w, worker.id, case.department)
    if outcome.graded is not None:
        out.emit(outcome.graded.model_copy(update={"case": case.id}), "grader")
    if outcome.handed_off:
        out.emit(
            CaseHandedOff(
                agent=worker.id,
                department=case.department,
                task_id=case.task_id,
                case=case.id,
                episode_id=outcome.episode_id,
            )
        )
    out.emit(
        EpisodeCompleted(
            agent=worker.id,
            department=case.department,
            task_id=case.task_id,
            passed=outcome.passed,
            reward_basis=outcome.reward_basis,
            case=case.id,
            usage=outcome.usage,
            # Design note 071: a live episode's time and token cost, from its outcome.
            seconds=outcome.seconds,
            cost_usd=outcome.cost_usd,
        )
    )
    memory = make_memory(
        worker.id,
        "observation",
        observation_text(
            case.department,
            case.task_id,
            case.id,
            outcome.passed,
            outcome.failed_checks,
            outcome.termination,
            outcome.handed_off,
        ),
        minute=w.clock,
        importance=importance(expected_pass(passes, fails), outcome.passed, outcome.handed_off),
        department=case.department,
        cites=(outcome.episode_id,) if outcome.episode_id else (),
    )
    out.emit(MemoryRecorded(agent=worker.id, memory=memory))
    idle = replace(worker, status="idle", case=None, previous=case.department)
    out.world = replace(
        w,
        workers=replace_worker(w, idle),
        cases=tuple(c for c in w.cases if c.id != case.id),
        record=(*w.record, (worker.id, case.department, outcome.passed)),
        memories={**w.memories, worker.id: (*w.memories.get(worker.id, ()), memory)},
    )


def _maybe_end(out: _Out) -> None:
    w = out.world
    if w.ended or w.local < w.closes:
        return
    if any(c.agent is not None for c in w.cases) or any(x.status != "idle" for x in w.workers):
        return
    backlog = {d: len(waiting(w, d)) for d in w.departments}
    out.world = replace(w, ended=True)
    out.emit(DayEnded(day=w.day, minute=w.clock, backlog=backlog))


def _resolved(world: World, case_id: str, outcome: Outcome) -> Step:
    case = world.case(case_id)
    if world.ended or case is None or case.started is None or case.outcome is not None:
        return Step(world=world)
    out = _Out(
        world=replace(world, cases=replace_case(world, replace(case, outcome=outcome))),
        emitted=[],
        requests=[],
    )
    if case.started + outcome.minutes <= world.clock:
        _complete(out, replace(case, outcome=outcome))
        # A worker freed by a live outcome takes its next case on the next tick.
    return out.done()


# --- Plans ---------------------------------------------------------------------------------


def plan_view(world: World, worker: Worker) -> PlanView:
    """What the agent knows when it plans: its own queues, plan and memories (note 033)."""
    queues = tuple(
        QueueView(
            department=d,
            waiting=len(waiting(world, d)),
            oldest_wait=max((world.clock - c.queued for c in waiting(world, d)), default=0),
        )
        for d in worker.badges
    )
    state = world.plans.get(worker.id, NO_PLAN)
    query = f"which of {', '.join(worker.badges)} needs me now"
    memories = retrieve(world.memories.get(worker.id, ()), query, world.clock, PLAN_MEMORIES)
    return PlanView(
        agent=worker.id,
        name=worker.name,
        badges=worker.badges,
        home=worker.home,
        now=time_of(world.local),
        opens=world.settings.opens,
        closes=world.settings.closes,
        queues=queues,
        plan=state.blocks,
        memories=tuple(m.text for m in memories),
    )


def _plan_text(minute: int, trigger: PlanTrigger, blocks: tuple[PlanBlock, ...]) -> str:
    said = ", ".join(f"{b.department} until {b.until}" for b in blocks)
    why = "day start" if trigger == "day_start" else "queues shifted"
    return f"Plan at {time_of(minute)} ({why}): {said}"


def _planned(world: World, agent: str, trigger: PlanTrigger, reply: PlanReply) -> Step:
    if world.ended or all(w.id != agent for w in world.workers):
        return Step(world=world)
    worker = world.worker(agent)
    state = world.plans.get(agent, NO_PLAN)
    reason = validate_plan(reply.blocks, worker.badges, world.local, world.closes)
    blocks = rule_plan(plan_view(world, worker)) if reason else reply.blocks
    planner = reply.planner or "rule"
    memory = make_memory(
        agent,
        "plan",
        _plan_text(world.local, trigger, blocks),
        minute=world.clock,
        importance=PLAN_IMPORTANCE,
    )
    made = PlanState(
        blocks=blocks,
        made=world.clock,
        replans=state.replans + (1 if trigger == "queue_shift" else 0),
        pending=False,
        quiet_since=None,
    )
    next_world = replace(
        world,
        plans={**world.plans, agent: made},
        memories={**world.memories, agent: (*world.memories.get(agent, ()), memory)},
    )
    emitted = (
        Emit(
            PlanMade(
                agent=agent,
                day=world.day,
                minute=world.clock,
                blocks=blocks,
                trigger=trigger,
                planner=planner,
                valid=reason is None,
                reason=reason or "",
                usage=reply.usage,
            )
        ),
        Emit(MemoryRecorded(agent=agent, memory=memory)),
    )
    return Step(world=next_world, emitted=emitted)


def _replans(out: _Out) -> None:
    w = out.world
    plans = dict(w.plans)
    for worker in sorted(w.workers, key=lambda x: x.id):
        state = plans.get(worker.id, NO_PLAN)
        target = planned_department(w, worker)
        quiet = state.quiet_since if state.quiet_since is not None else w.clock
        state = replace(state, quiet_since=None if waiting(w, target) else quiet)
        if w.local < w.closes and replan_due(w, worker, state):
            out.requests.append(
                PlanRequest(agent=worker.id, trigger="queue_shift", view=plan_view(w, worker))
            )
            state = replace(state, pending=True)
        plans[worker.id] = state
    out.world = replace(w, plans=plans)


# --- Visits (design note 034) ----------------------------------------------------------


def visit_problem(world: World, department: str, task_id: str) -> str | None:
    """Why a visit may not join this floor now, or None."""
    if world.ended or world.local >= world.closes:
        return "the floor is closed"
    if department not in world.departments:
        return f"no department {department!r}"
    if task_id not in world.tasks.get(department, ()):
        return f"{task_id!r} is not one of {department}'s train tasks"
    if any(c.visit is not None and c.department == department for c in world.cases):
        return f"{department} already has a visitor"
    return None


def _visit(world: World, visit: str, department: str, task_id: str) -> Step:
    if visit_problem(world, department, task_id) is not None:
        return Step(world=world)
    out = _Out(world=world, emitted=[], requests=[])
    _queue(out, department, task_id, visit)
    return out.done()


def _arrive_case(world: World, department: str, task_id: str) -> Step:
    if world.ended or task_id not in world.tasks.get(department, ()):
        return Step(world=world)
    out = _Out(world=world, emitted=[], requests=[])
    _queue(out, department, task_id, None)
    return out.done()


def _leave(world: World, visit: str) -> Step:
    case = next((c for c in world.cases if c.visit == visit), None)
    if case is None or case.started is not None:
        return Step(world=world)
    workers = world.workers
    if case.agent is not None:
        holder = world.worker(case.agent)
        workers = replace_worker(world, replace(holder, case=None))
    next_world = replace(
        world, workers=workers, cases=tuple(c for c in world.cases if c.id != case.id)
    )
    withdrawn = TaskWithdrawn(
        department=case.department,
        task_id=case.task_id,
        case=case.id,
        visit=visit,
        reason="the visitor left before being seated",
    )
    return Step(world=next_world, emitted=(Emit(withdrawn),))


# --- Outcomes without a live episode ----------------------------------------------------


def synthetic_outcome(
    seed: int, case: str, department: str, pass_rates: Mapping[str, float]
) -> Outcome:
    """Seeded draws for the sample run only (note 031): never presented as a verdict."""
    passed = uniform(seed, "pass", case) < pass_rates.get(department, 0.6)
    handed_off = not passed and uniform(seed, "handoff", case) < 0.25
    minutes = 10 + int(uniform(seed, "minutes", case) * 36)
    return Outcome(
        passed=passed,
        minutes=minutes,
        termination="customer_transfer" if handed_off else "agent_closed",
        handed_off=handed_off,
        failed_checks=() if passed else ("DB",),
    )


def episode_minutes(messages: int, tool_calls: int) -> int:
    """One simulated minute per message, half per tool call, at least three (note 031)."""
    return max(3, math.ceil(messages + tool_calls / 2))


# --- Driving a day in batch -------------------------------------------------------------

Answer = Callable[[World, Request], Input]
Record = Callable[[Emit], None]


def drive(
    opened: Step,
    answer: Answer,
    record: Record | None = None,
    max_minutes: int = 24 * 60,
    stop: Callable[[], bool] = lambda: False,
) -> tuple[World, tuple[Emit, ...]]:
    """Run a day to its end: tick, and answer every request through `answer` (the shell's
    executor or planner) before the next tick. `record` sees each event as it is emitted,
    so a long day is written as it goes. `stop` is asked at every step boundary; when it
    says yes the day is left open, to be resumed from the log (note 036)."""
    world = opened.world
    emitted: list[Emit] = []
    pending: deque[Request] = deque()

    def take(result: Step) -> World:
        for emit in result.emitted:
            emitted.append(emit)
            if record is not None:
                record(emit)
        pending.extend(result.requests)
        return result.world

    world = take(opened)
    for _ in range(max_minutes + 1):
        while pending:
            if stop():
                return world, tuple(emitted)
            world = take(step(world, answer(world, pending.popleft())))
        if world.ended or stop():
            break
        world = take(step(world, Tick()))
    return world, tuple(emitted)


# --- From a workspace -----------------------------------------------------------------------


def workspace_layout(workspace: Workspace) -> TownLayout:
    """The office floor of the departments that play episodes: a process department holds an
    environment's journeys and has no room (note 126, B126.6)."""
    process = process_departments(workspace.org)
    return office_floor(
        tuple((d.id, d.seats) for d in workspace.org.departments if d.id not in process)
    )


def workspace_departments(workspace: Workspace) -> tuple[DepartmentRef, ...]:
    return tuple(
        DepartmentRef(
            id=d.id, name=d.name, domain=d.domain, title=d.title, sign=d.sign, icon=d.icon
        )
        for d in workspace.org.departments
    )


def floor_run_started(
    workspace: Workspace,
    run_id: str,
    profile: str,
    seed: int,
    extra_agents: tuple[AgentRef, ...] = (),
) -> RunStarted:
    """The first event of any run on this workspace's floor (notes 016 and 030)."""
    return RunStarted(
        run_id=run_id,
        workspace=workspace.habitat.name,
        profile=profile,
        seed=seed,
        departments=workspace_departments(workspace),
        agents=(
            *(AgentRef(id=a.id, name=a.name, badges=a.badges) for a in workspace.agents),
            *extra_agents,
        ),
        layout=workspace_layout(workspace),
    )


def floor_tasks(lock: SplitLock, departments: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    """Each department's train tasks: the only tasks the floor ever queues (B031.1)."""
    return {d: open_tasks(lock, d, "train") for d in departments}


def workspace_agents(
    workspace: Workspace, bundles: Mapping[str, AgentBundle] | None = None
) -> tuple[FloorAgent, ...]:
    """The workspace's agents with their bundles; an agent's home is its first badge."""
    found = bundles or {}
    return tuple(
        FloorAgent(
            id=a.id,
            name=a.name,
            badges=a.badges,
            bundle=found.get(a.id) or AgentBundle(agent=a.id, home=a.badges[0], harness=a.harness),
        )
        for a in workspace.agents
        if a.badges
    )


# --- Recorded inputs and resuming (design note 036) ------------------------------------------


def recorded(given: Input, minute: int) -> InputRecorded:
    """The event that records an input before the events it causes. Ticks are not recorded."""
    match given:
        case Resolved(case=case, outcome=outcome):
            entry: RecordedInput = ResolvedInput(case=case, outcome=outcome)
        case Planned(agent=agent, trigger=trigger, reply=reply):
            entry = PlannedInput(agent=agent, trigger=trigger, reply=reply)
        case Visit(visit=visit, department=department, task_id=task_id):
            entry = VisitInput(visit=visit, department=department, task_id=task_id)
        case Leave(visit=visit):
            entry = LeaveInput(visit=visit)
        case Arrive(department=department, task_id=task_id):
            entry = ArriveInput(department=department, task_id=task_id)
        case Tick():
            raise ValueError("ticks are deterministic and never recorded")
    return InputRecorded(minute=minute, input=entry)


def replayed(entry: RecordedInput) -> Input:
    match entry:
        case ResolvedInput(case=case, outcome=outcome):
            return Resolved(case=case, outcome=outcome)
        case PlannedInput(agent=agent, trigger=trigger, reply=reply):
            return Planned(agent=agent, trigger=trigger, reply=reply)
        case VisitInput(visit=visit, department=department, task_id=task_id):
            return Visit(visit=visit, department=department, task_id=task_id)
        case LeaveInput(visit=visit):
            return Leave(visit=visit)
        case ArriveInput(department=department, task_id=task_id):
            return Arrive(department=department, task_id=task_id)


@dataclass(frozen=True, slots=True)
class Resumed:
    """Where a town run stands, rebuilt from its log alone (note 036).

    `world` is the open day's world, or None when every day has ended. `missing` are the
    events the log lacks at its end; `pending` the requests whose input was never recorded."""

    world: World | None
    days: int
    ended: int
    clock: int
    missing: tuple[Emit, ...] = ()
    pending: tuple[Request, ...] = ()


# Requests to people, their answers and judges' scores are recorded by the shell between the
# engine's events, and a person may answer while a day runs (note 061): the replay skips them.
PeopleEvent = (
    PersonRequested | EpisodeReviewed | RequestAcknowledged | RequestWithdrawn | EvaluationScored
)


def _actor_kind(emit: Emit) -> str:
    return "grader" if emit.actor == "grader" else "system"


def _satisfied(pending: list[Request], given: Input) -> None:
    """Drop the request an input answers: the case's run, or the agent's oldest plan."""
    for index, request in enumerate(pending):
        match request, given:
            case Run(case=case), Resolved(case=answered) if case == answered:
                del pending[index]
                return
            case PlanRequest(agent=agent), Planned(agent=answered) if agent == answered:
                del pending[index]
                return
            case _:
                pass


DAY_MINUTES = 24 * 60


def carried_over(
    log: Log,
) -> tuple[tuple[tuple[str, str, bool], ...], dict[str, tuple[Memory, ...]]]:
    """What a new day inherits from earlier ones: every outcome, and each memory stream."""
    record = tuple(
        (e.payload.agent, e.payload.department, e.payload.passed)
        for e in log
        if isinstance(e.payload, EpisodeCompleted)
    )
    memories: dict[str, list[Memory]] = {}
    for envelope in log:
        if isinstance(envelope.payload, MemoryRecorded):
            memories.setdefault(envelope.payload.agent, []).append(envelope.payload.memory)
    return record, {agent: tuple(found) for agent, found in memories.items()}


def next_morning(clock: int) -> int:
    """The clock minute a new day opens at: the start of the next simulated day."""
    return (clock // DAY_MINUTES + 1) * DAY_MINUTES


def resume(log: Log) -> Resumed | Problems:
    """Rebuild a town run's world by replaying its open day's recorded inputs, and check that
    the replay reproduces every logged event of that day, in order (B036.1 to B036.5)."""
    started = next((e.payload for e in log if isinstance(e.payload, RunStarted)), None)
    if started is None:
        return (Problem(code="no_run", message="the log holds no RunStarted"),)
    clocks = [e.payload.minute for e in log if isinstance(e.payload, ClockAdvanced)]
    clock = max(clocks, default=0)
    days = [i for i, e in enumerate(log) if isinstance(e.payload, DayStarted)]
    ended = sum(1 for e in log if isinstance(e.payload, DayEnded))
    if not days or ended == len(days):
        return Resumed(world=None, days=len(days), ended=ended, clock=clock)
    index = days[-1]
    day = log[index].payload
    assert isinstance(day, DayStarted)
    if day.floor is None or day.tasks is None:
        return (
            Problem(
                code="unresumable",
                message="the open day was recorded without its floor settings and tasks",
                seq=log[index].seq,
            ),
        )
    earlier = log[:index]
    names = {a.id: a for a in started.agents}
    agents = tuple(
        FloorAgent(
            id=b.agent,
            name=names[b.agent].name if b.agent in names else b.agent,
            badges=names[b.agent].badges if b.agent in names else (b.home,),
            bundle=b,
        )
        for b in day.agents
    )
    record, memories = carried_over(earlier)
    opened = open_day(
        seed=started.seed,
        regime=day.regime,
        executor=day.executor,
        settings=day.floor,
        layout=day.layout,
        departments=tuple(d.id for d in started.departments),
        tasks=day.tasks,
        agents=agents,
        day=day.day,
        clock=day.minute,
        record=record,
        memories=memories,
        matrix=day.matrix,
        capacity=day.capacity,
    )
    first = index - 1 if index > 0 and isinstance(log[index - 1].payload, ClockAdvanced) else index
    segment = log[first:]
    logged = [e for e in segment if not isinstance(e.payload, InputRecorded | PeopleEvent)]
    inputs = [e.payload for e in segment if isinstance(e.payload, InputRecorded)]
    world = opened.world
    produced: list[Emit] = list(opened.emitted)
    pending: list[Request] = list(opened.requests)

    def take(result: Step) -> World:
        produced.extend(result.emitted)
        pending.extend(result.requests)
        return result.world

    for entry in inputs:
        while world.clock < entry.minute and not world.ended:
            world = take(step(world, Tick()))
        given = replayed(entry.input)
        _satisfied(pending, given)
        world = take(step(world, given))
    while world.clock < clock and not world.ended:
        world = take(step(world, Tick()))
    for position, envelope in enumerate(logged):
        if (
            position >= len(produced)
            or produced[position].payload != envelope.payload
            or _actor_kind(produced[position]) != envelope.actor.kind
        ):
            return (
                Problem(
                    code="replay_diverged",
                    message="the engine's replay of the recorded inputs differs from the log",
                    seq=envelope.seq,
                ),
            )
    return Resumed(
        world=world,
        days=len(days),
        ended=ended,
        clock=max(clock, world.clock),
        missing=tuple(produced[len(logged) :]),
        pending=tuple(pending),
    )


def verify_run(log: Log) -> Problems:
    """Replay every day of a town run, ended or open, and compare it with the log (note 036):
    each ended day is replayed up to its `DayEnded`, which the replay must produce next."""
    ends = [i for i, e in enumerate(log) if isinstance(e.payload, DayEnded)]
    for end in ends:
        found = resume(log[:end])
        if isinstance(found, tuple):
            return found
        if not found.missing or found.missing[0].payload != log[end].payload:
            return (
                Problem(
                    code="replay_diverged",
                    message="the replay does not end the day where the log does",
                    seq=log[end].seq,
                ),
            )
    found = resume(log)
    return found if isinstance(found, tuple) else ()
