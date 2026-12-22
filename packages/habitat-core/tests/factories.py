"""Builders for small, valid town runs used across the tests."""

from datetime import UTC, datetime, timedelta

from habitat_core.events import (
    Actor,
    AgentMoved,
    AgentPlaced,
    AgentRef,
    ClockAdvanced,
    DepartmentRef,
    EpisodeCompleted,
    EpisodeStarted,
    Log,
    Payload,
    RunStarted,
    TaskQueued,
    append,
)
from habitat_core.town import Tile, TownLayout, default_layout, find_path

RUN = "run-test"
T0 = datetime(2026, 10, 7, 9, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="engine")
DEPARTMENTS = (
    DepartmentRef(id="retail", name="Web shop", domain="retail"),
    DepartmentRef(id="telecom", name="Mobile provider", domain="telecom"),
    DepartmentRef(id="airline", name="Airline office", domain="airline"),
    DepartmentRef(id="banking_knowledge", name="Bank", domain="banking_knowledge"),
)
AGENTS = (
    AgentRef(id="ava", name="Ava", badges=("retail", "airline")),
    AgentRef(id="ben", name="Ben", badges=("telecom",)),
    AgentRef(id="cleo", name="Cleo", badges=("banking_knowledge", "retail")),
)


def layout() -> TownLayout:
    return default_layout(tuple(d.id for d in DEPARTMENTS))


def add(log: Log, payload: Payload, actor: Actor = SYSTEM) -> Log:
    return append(log, run=RUN, at=T0 + timedelta(seconds=len(log)), actor=actor, payload=payload)


def walk(log: Log, town: TownLayout, agent: str, start: Tile, department: str) -> tuple[Log, Tile]:
    room = next(r for r in town.rooms if r.department == department)
    path = find_path(town, start, room.seats[0])
    assert path is not None
    return add(log, AgentMoved(agent=agent, path=path, department=department)), path[-1]


def short_run() -> Log:
    """A run with three agents: queues tasks, walks agents to desks, completes two episodes."""
    town = layout()
    log: Log = ()
    log = add(
        log,
        RunStarted(
            run_id=RUN,
            workspace="commerce-demo",
            profile="sample",
            seed=7,
            departments=DEPARTMENTS,
            agents=AGENTS,
            layout=town,
        ),
    )
    starts = {a.id: town.spawn[i] for i, a in enumerate(AGENTS)}
    for agent in AGENTS:
        log = add(log, AgentPlaced(agent=agent.id, tile=starts[agent.id], department=None))
    log = add(log, TaskQueued(department="retail", task_id="r-1"))
    log = add(log, TaskQueued(department="telecom", task_id="t-1"))
    log = add(log, ClockAdvanced(minute=5))
    log, _ = walk(log, town, "ava", starts["ava"], "retail")
    log, _ = walk(log, town, "ben", starts["ben"], "telecom")
    log = add(
        log, EpisodeStarted(agent="ava", department="retail", task_id="r-1", split="train", seed=1)
    )
    log = add(
        log, EpisodeStarted(agent="ben", department="telecom", task_id="t-1", split="train", seed=2)
    )
    log = add(log, ClockAdvanced(minute=12))
    log = add(
        log,
        EpisodeCompleted(
            agent="ava", department="retail", task_id="r-1", passed=True, reward_basis=("DB",)
        ),
    )
    return add(
        log,
        EpisodeCompleted(
            agent="ben", department="telecom", task_id="t-1", passed=False, reward_basis=("DB",)
        ),
    )
