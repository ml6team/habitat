"""Allocation regimes and plans: who works which case, and where (notes 032 and 033). Pure.

A regime looks at the world after the minute's arrivals and returns actions for idle
workers only: take a case where you sit, or walk to a free seat for one. Idle workers
with nothing to do stay where they are.
"""

from dataclasses import dataclass
from itertools import pairwise

from .draws import beta_draw
from .floor_types import PlanBlock, PlanView, QueueView, minutes_of, time_of
from .town import Tile, walk_minutes
from .world import Case, PlanState, Worker, World, free_seats, outcomes_of, waiting

WALK_PENALTY = 0.5
MAX_BLOCKS = 6
REPLAN_QUIET_MINUTES = 20
REPLAN_QUEUE = 4
REPLAN_GAP_MINUTES = 30
REPLANS_PER_DAY = 3
RULE_HORIZON_MINUTES = 120


@dataclass(frozen=True, slots=True)
class Take:
    """Start `case` at the seat the agent sits at."""

    agent: str
    case: str


@dataclass(frozen=True, slots=True)
class Go:
    """Walk along `path` to `seat` and start `case` on arrival; both are reserved now."""

    agent: str
    case: str
    seat: Tile
    path: tuple[Tile, ...]


Action = Take | Go


def allocate(world: World) -> tuple[Action, ...]:
    if world.local >= world.closes:
        return ()
    match world.regime:
        case "fixed":
            actions = _fixed(world)
        case "dispatcher":
            actions = _dispatcher(world)
        case "self_organised":
            actions = _self_organised(world)
    if world.capacity is None:
        return actions
    held = sum(1 for c in world.cases if c.agent is not None and c.outcome is None)
    return actions[: max(0, world.capacity - held)]


def _idle(world: World) -> tuple[Worker, ...]:
    return tuple(
        sorted(
            (w for w in world.workers if w.status == "idle" and w.case is None),
            key=lambda w: w.id,
        )
    )


def _first(cases: tuple[Case, ...], used: set[str]) -> Case | None:
    return next((c for c in cases if c.id not in used), None)


def _fixed(world: World) -> tuple[Action, ...]:
    actions: list[Action] = []
    used: set[str] = set()
    for worker in _idle(world):
        if worker.room != worker.home or worker.seat is None:
            continue
        case = _first(waiting(world, worker.home), used)
        if case is not None:
            used.add(case.id)
            actions.append(Take(agent=worker.id, case=case.id))
    return tuple(actions)


def _reach(
    world: World, worker: Worker, department: str, reserved: set[Tile]
) -> tuple[Tile, tuple[Tile, ...]] | None:
    """The nearest free seat in `department` this worker can walk to before closing."""
    if worker.seat is None or department not in worker.badges:
        return None
    options: list[tuple[int, Tile, tuple[Tile, ...]]] = []
    for seat in free_seats(world, department):
        if seat in reserved:
            continue
        path = world.routes.get((worker.id, worker.seat, seat))
        if path is None:
            continue
        minutes = walk_minutes(path, world.settings.walk_tiles_per_minute)
        if world.local + minutes < world.closes:
            options.append((len(path), seat, path))
    if not options:
        return None
    _, seat, path = min(options, key=lambda o: (o[0], o[1].y, o[1].x))
    return seat, path


def _dispatcher(world: World) -> tuple[Action, ...]:
    """Thompson sampling over agents per waiting case, less a walking penalty (note 032)."""
    actions: list[Action] = []
    pool = {w.id: w for w in _idle(world) if w.seat is not None}
    reserved: set[Tile] = set()
    for case in waiting(world):
        best: tuple[tuple[bool, float, int], str, Action] | None = None
        for worker in pool.values():
            if case.department not in worker.badges:
                continue
            if worker.room == case.department:
                action: Action = Take(agent=worker.id, case=case.id)
                walk = 0
            else:
                found = _reach(world, worker, case.department, reserved)
                if found is None:
                    continue
                seat, path = found
                action = Go(agent=worker.id, case=case.id, seat=seat, path=path)
                walk = walk_minutes(path, world.settings.walk_tiles_per_minute)
            passes, fails = outcomes_of(world, worker.id, case.department)
            theta = beta_draw(world.seed, ("theta", case.id, worker.id), 1 + passes, 1 + fails)
            # Agents already in the room come first: a walk is a context switch.
            rank = (walk == 0, theta - WALK_PENALTY * walk / 60, -_order(worker.id))
            if best is None or rank > best[0]:
                best = (rank, worker.id, action)
        if best is None:
            continue
        _, chosen, action = best
        actions.append(action)
        del pool[chosen]
        if isinstance(action, Go):
            reserved.add(action.seat)
    return tuple(actions)


def _order(agent: str) -> int:
    """A stable tie-break: the agent id's characters as a number, smaller ids first."""
    return int.from_bytes(agent.encode()[:8].ljust(8, b"\0"), "big")


def _self_organised(world: World) -> tuple[Action, ...]:
    actions: list[Action] = []
    used: set[str] = set()
    reserved: set[Tile] = set()
    for worker in _idle(world):
        if worker.seat is None:
            continue
        target = planned_department(world, worker)
        cases = waiting(world, target)
        case = _first(cases, used)
        if case is None:
            continue
        if worker.room == target:
            used.add(case.id)
            actions.append(Take(agent=worker.id, case=case.id))
            continue
        found = _reach(world, worker, target, reserved)
        if found is None:
            continue
        seat, path = found
        used.add(case.id)
        reserved.add(seat)
        actions.append(Go(agent=worker.id, case=case.id, seat=seat, path=path))
    return tuple(actions)


# --- Plans (design note 033) ---------------------------------------------------------------


def current_block(blocks: tuple[PlanBlock, ...], local: int) -> PlanBlock | None:
    return next((b for b in blocks if minutes_of(b.until) > local), None)


def planned_department(world: World, worker: Worker) -> str:
    state = world.plans.get(worker.id)
    block = current_block(state.blocks, world.local) if state else None
    return block.department if block is not None else worker.home


def validate_plan(
    blocks: tuple[PlanBlock, ...], badges: tuple[str, ...], now: int, closes: int
) -> str | None:
    """Why a plan may not be used, or None when it may."""
    if not blocks:
        return "no blocks"
    if len(blocks) > MAX_BLOCKS:
        return "too many blocks"
    outside = sorted({b.department for b in blocks} - set(badges))
    if outside:
        return f"{', '.join(outside)} is not one of its badges"
    times = [minutes_of(b.until) for b in blocks]
    if times[0] <= now or any(b <= a for a, b in pairwise(times)):
        return "times out of order"
    if times[-1] > closes:
        return "a block ends after closing time"
    return None


def rule_plan(view: PlanView) -> tuple[PlanBlock, ...]:
    """The badge department with the most waiting cases for two hours, then home."""
    now, closes = minutes_of(view.now), minutes_of(view.closes)
    busiest = max(
        view.queues,
        key=lambda q: (q.waiting, q.department == view.home, q.department),
        default=QueueView(department=view.home, waiting=0, oldest_wait=0),
    )
    horizon = min(now + RULE_HORIZON_MINUTES, closes)
    if busiest.department == view.home or busiest.waiting == 0 or horizon >= closes:
        return (PlanBlock(department=view.home, until=view.closes),)
    return (
        PlanBlock(department=busiest.department, until=time_of(horizon)),
        PlanBlock(department=view.home, until=view.closes),
    )


def replan_due(world: World, worker: Worker, state: PlanState) -> bool:
    """A re-plan when the block's queue has been empty a while and another badge's is long."""
    if state.pending or state.made is None or state.quiet_since is None:
        return False
    if state.replans >= REPLANS_PER_DAY or world.clock - state.made < REPLAN_GAP_MINUTES:
        return False
    if world.clock - state.quiet_since < REPLAN_QUIET_MINUTES:
        return False
    target = planned_department(world, worker)
    return any(len(waiting(world, d)) >= REPLAN_QUEUE for d in worker.badges if d != target)
