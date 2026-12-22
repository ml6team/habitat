"""Builders for office-floor tests: the reference floor, its agents, scripted executors."""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta

from habitat_core.allocation import rule_plan
from habitat_core.demand import FloorSettings, Shock
from habitat_core.events import Actor, AgentRef, DepartmentRef, Log, RunStarted, append
from habitat_core.floor import (
    Emit,
    FloorAgent,
    Input,
    Planned,
    PlanRequest,
    Request,
    Resolved,
    Run,
    Step,
    drive,
    open_day,
)
from habitat_core.floor_types import AgentBundle, PlanReply, Regime
from habitat_core.town import TownLayout, office_floor
from habitat_core.world import Outcome, World

DEPARTMENTS = ("retail", "telecom", "airline", "banking_knowledge")
BADGES = {
    "ava": ("retail", "airline"),
    "ben": ("telecom",),
    "cleo": ("banking_knowledge", "retail"),
    "dev": ("airline",),
    "emre": ("telecom", "retail"),
    "fatima": ("banking_knowledge",),
    "gus": ("retail",),
    "hana": ("airline", "telecom"),
    "ivo": ("banking_knowledge", "airline"),
    "jun": ("retail", "telecom"),
    "kai": ("telecom", "banking_knowledge"),
    "lena": ("airline", "retail"),
}
TASKS = {d: tuple(str(i) for i in range(1, 21)) for d in DEPARTMENTS}
RATES = {"retail": 6.0, "telecom": 4.0, "airline": 4.0, "banking_knowledge": 4.0}
FLOOD = Shock(department="retail", start="09:30", minutes=240, multiplier=5)
T0 = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)
TOWN = Actor(kind="system", id="town")
GRADER = Actor(kind="grader", id="grader")


def reference_layout() -> TownLayout:
    return office_floor(tuple((d, 4) for d in DEPARTMENTS))


def agents() -> tuple[FloorAgent, ...]:
    return tuple(
        FloorAgent(
            id=a,
            name=a.title(),
            badges=b,
            bundle=AgentBundle(agent=a, home=b[0], harness="habitat.dspy_react"),
        )
        for a, b in BADGES.items()
    )


def settings(*, flooded: bool = False, rates: Mapping[str, float] = RATES) -> FloorSettings:
    return FloorSettings(rates=dict(rates), shocks=(FLOOD,) if flooded else ())


def scripted(
    minutes: int = 12, fail_first: bool = False, hand_off_first: bool = False
) -> Callable[[World, Request], Input]:
    """An executor that passes every case in `minutes`; optionally the first case fails or
    hands off. Plans come from the rule planner."""

    def answer(world: World, request: Request) -> Input:
        match request:
            case Run(case=case):
                first = case.endswith("c0001")
                return Resolved(
                    case=case,
                    outcome=Outcome(
                        passed=not (first and (fail_first or hand_off_first)),
                        minutes=minutes,
                        termination="customer_transfer" if first and hand_off_first else "",
                        handed_off=first and hand_off_first,
                        episode_id=f"ep-{case}",
                    ),
                )
            case PlanRequest(agent=agent, trigger=trigger, view=view):
                return Planned(
                    agent=agent,
                    trigger=trigger,
                    reply=PlanReply(blocks=rule_plan(view), planner="rule"),
                )

    return answer


def opened(regime: Regime, floor: FloorSettings, seed: int = 0) -> Step:
    return open_day(
        seed=seed,
        regime=regime,
        executor="synthetic",
        settings=floor,
        layout=reference_layout(),
        departments=DEPARTMENTS,
        tasks=TASKS,
        agents=agents(),
        day=1,
        clock=0,
    )


def run_day(
    regime: Regime,
    floor: FloorSettings,
    answer: Callable[[World, Request], Input] | None = None,
    seed: int = 0,
) -> tuple[World, tuple[Emit, ...]]:
    return drive(opened(regime, floor, seed), answer or scripted())


def as_log(emitted: tuple[Emit, ...], layout: TownLayout | None = None) -> Log:
    town = layout or reference_layout()
    log: Log = append(
        (),
        run="floor-test",
        at=T0,
        actor=TOWN,
        payload=RunStarted(
            run_id="floor-test",
            workspace="commerce-demo",
            profile="test",
            seed=0,
            departments=tuple(DepartmentRef(id=d, name=d, domain=d) for d in DEPARTMENTS),
            agents=tuple(AgentRef(id=a, name=a.title(), badges=b) for a, b in BADGES.items()),
            layout=town,
        ),
    )
    for index, emit in enumerate(emitted):
        actor = GRADER if emit.actor == "grader" else TOWN
        log = append(
            log,
            run="floor-test",
            at=T0 + timedelta(seconds=index + 1),
            actor=actor,
            payload=emit.payload,
        )
    return log
