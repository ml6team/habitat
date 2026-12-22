"""The office floor's world as values: workers, cases, plans, the executor's outcome
(design notes 031 to 033). The engine in `floor` steps it; regimes in `allocation` read it."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from .demand import FloorSettings
from .events import CaseOutcome
from .floor_types import (
    ExecutorKind,
    Memory,
    PlanBlock,
    Regime,
    minutes_of,
)
from .town import Tile, TownLayout

WorkerStatus = Literal["idle", "walking", "working"]
Route = tuple[Tile, ...]


# An executor's outcome is part of the event vocabulary, so a run can record it (note 036).
Outcome = CaseOutcome


@dataclass(frozen=True, slots=True)
class Worker:
    id: str
    name: str
    badges: tuple[str, ...]
    home: str
    context: str | None
    tile: Tile
    # The workstation it sits at, or walks to, and that room's department.
    seat: Tile | None
    room: str | None
    status: WorkerStatus
    case: str | None
    arrives: int | None
    previous: str | None
    # Design note 066: the harness profile the agent runs today, named on its episodes.
    harness: str | None = None


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    department: str
    task_id: str
    queued: int
    visit: str | None = None
    agent: str | None = None
    started: int | None = None
    outcome: Outcome | None = None


@dataclass(frozen=True, slots=True)
class PlanState:
    blocks: tuple[PlanBlock, ...]
    made: int | None
    replans: int
    pending: bool
    quiet_since: int | None


NO_PLAN = PlanState(blocks=(), made=None, replans=0, pending=False, quiet_since=None)


@dataclass(frozen=True, slots=True)
class World:
    seed: int
    regime: Regime
    executor: ExecutorKind
    settings: FloorSettings
    layout: TownLayout
    departments: tuple[str, ...]
    tasks: Mapping[str, tuple[str, ...]]
    # Paths between the seats each worker may use: (agent, from, to).
    routes: Mapping[tuple[str, Tile, Tile], Route]
    day: int
    day_start: int
    clock: int
    workers: tuple[Worker, ...]
    cases: tuple[Case, ...]
    next_case: int
    record: tuple[tuple[str, str, bool], ...]
    plans: Mapping[str, PlanState]
    memories: Mapping[str, tuple[Memory, ...]]
    ended: bool
    matrix: str | None = None
    # Live floors only (note 034): how many cases may be held at once, bounded by model
    # capacity; the rest wait in their queue. None in batch.
    capacity: int | None = None

    @property
    def local(self) -> int:
        """Minutes since midnight on the floor's clock."""
        return minutes_of(self.settings.opens) + (self.clock - self.day_start)

    @property
    def closes(self) -> int:
        return minutes_of(self.settings.closes)

    def worker(self, agent: str) -> Worker:
        return next(w for w in self.workers if w.id == agent)

    def case(self, case_id: str) -> Case | None:
        return next((c for c in self.cases if c.id == case_id), None)


def waiting(world: World, department: str | None = None) -> tuple[Case, ...]:
    """Cases nobody holds, visitors first, then oldest first (note 032)."""
    found = (
        c
        for c in world.cases
        if c.agent is None and (department is None or c.department == department)
    )
    return tuple(sorted(found, key=lambda c: (c.visit is None, c.queued, c.id)))


def taken_seats(world: World) -> frozenset[Tile]:
    return frozenset(w.seat for w in world.workers if w.seat is not None)


def free_seats(world: World, department: str) -> tuple[Tile, ...]:
    room = next((r for r in world.layout.rooms if r.department == department), None)
    if room is None:
        return ()
    taken = taken_seats(world)
    return tuple(s for s in room.seats if s not in taken)


def outcomes_of(world: World, agent: str, department: str) -> tuple[int, int]:
    """Passes and fails of `agent` in `department` so far in the run."""
    passes = sum(1 for a, d, p in world.record if a == agent and d == department and p)
    fails = sum(1 for a, d, p in world.record if a == agent and d == department and not p)
    return passes, fails


def replace_worker(world: World, worker: Worker) -> tuple[Worker, ...]:
    return tuple(worker if w.id == worker.id else w for w in world.workers)


def replace_case(world: World, case: Case) -> tuple[Case, ...]:
    return tuple(case if c.id == case.id else c for c in world.cases)
