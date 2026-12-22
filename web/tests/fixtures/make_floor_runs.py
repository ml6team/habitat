"""Generate the Workplace view's fixture runs (design note 035): two short floor days.

- `floor-run`: a self-organised day over a small, fictional score matrix (executor `matrix`),
  with plans, memories, walks, handoffs to the review desk and a backlog at close.
- `visit-run`: a fixed-regime day with the live executor's shape and fictional graded
  outcomes, where one visitor is seated and served and another leaves the queue before being
  seated. Its trajectory digests name no archive.

Every task, outcome and token count is fictional. Each run's `expected-state.json` is the
Python fold, which the TypeScript fold must equal (B035.4).

    uv run --project packages/habitat-core python web/tests/fixtures/make_floor_runs.py
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from habitat_core.allocation import rule_plan
from habitat_core.canonical import sha256_hex
from habitat_core.demand import FloorSettings
from habitat_core.domain import Check
from habitat_core.events import (
    Actor,
    AgentRef,
    DepartmentRef,
    EpisodeGraded,
    Log,
    RunStarted,
    append,
)
from habitat_core.floor import (
    Emit,
    FloorAgent,
    Input,
    Leave,
    Planned,
    PlanRequest,
    Request,
    Resolved,
    Run,
    Step,
    Tick,
    Visit,
    open_day,
    step,
)
from habitat_core.floor_types import AgentBundle, PlanReply, UsageTotals
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.matrix import Attempt, Cell, ScoreMatrix, matrix_id, matrix_outcome
from habitat_core.town import office_floor
from habitat_core.world import Outcome, World

HERE = Path(__file__).resolve().parent
T0 = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)
SEED = 3
DEPARTMENTS = (
    DepartmentRef(
        id="retail",
        name="Web shop customer service",
        domain="retail",
        title="Retail",
        sign="RETURNS / ORDERS",
        icon="retail",
    ),
    DepartmentRef(
        id="telecom",
        name="Mobile provider technical support",
        domain="telecom",
        title="Telecom",
        sign="NETWORK SUPPORT",
        icon="support",
    ),
)
AGENTS = (
    ("ava", "Ava", ("retail", "telecom")),
    ("ben", "Ben", ("telecom",)),
    ("cleo", "Cleo", ("retail",)),
    ("dev", "Dev", ("telecom", "retail")),
)
TASKS = {"retail": ("1", "2", "3"), "telecom": ("10", "11")}
CLASS = "cfg:fixture"
ENGINE = Actor(kind="system", id="fixture-engine")
GRADER = Actor(kind="grader", id="fixture-engine")


def layout():
    return office_floor(tuple((d.id, 3) for d in DEPARTMENTS))


def floor_agents() -> tuple[FloorAgent, ...]:
    return tuple(
        FloorAgent(
            id=agent,
            name=name,
            badges=badges,
            bundle=AgentBundle(
                agent=agent,
                home=badges[0],
                context=f"sha256:{agent}-context-fixture",
                harness="habitat.dspy_react",
                models={"triage": "fixture/model", "resolve": "fixture/model"},
            ),
        )
        for agent, name, badges in AGENTS
    )


def run_started(run: str, profile: str) -> RunStarted:
    return RunStarted(
        run_id=run,
        workspace="fixture-floor",
        profile=profile,
        seed=SEED,
        departments=DEPARTMENTS,
        agents=tuple(AgentRef(id=a, name=n, badges=b) for a, n, b in AGENTS),
        layout=layout(),
    )


def matrix() -> ScoreMatrix:
    def attempt(passed: bool, minutes: int, handed: bool, n: int) -> Attempt:
        return Attempt(
            passed=passed,
            minutes=minutes,
            termination="customer_transfer" if handed else "agent_closed",
            handed_off=handed,
            usage=UsageTotals(calls=4, input_tokens=1800 + 10 * n, output_tokens=220 + n),
            episode_id=f"matrix-episode-{n:02d}",
            failed_checks=() if passed else ("DB",),
        )

    cells = (
        Cell(configuration=CLASS, department="retail", task_id="1",
             attempts=(attempt(True, 8, False, 1), attempt(False, 11, True, 2))),
        Cell(configuration=CLASS, department="retail", task_id="2",
             attempts=(attempt(True, 6, False, 3), attempt(True, 9, False, 4))),
        Cell(configuration=CLASS, department="retail", task_id="3",
             attempts=(attempt(False, 14, False, 5), attempt(False, 7, True, 6))),
        Cell(configuration=CLASS, department="telecom", task_id="10",
             attempts=(attempt(True, 12, False, 7), attempt(False, 15, False, 8))),
        Cell(configuration=CLASS, department="telecom", task_id="11",
             attempts=(attempt(True, 10, False, 9), attempt(True, 13, False, 10))),
    )  # fmt: skip
    return ScoreMatrix(
        workspace="fixture-floor",
        profile="fixture",
        built_from="matrix-fixture",
        tasks=dict(TASKS),
        classes={agent: CLASS for agent, _, _ in AGENTS},
        cells=cells,
    )


def record(log: Log, run: str, emitted: tuple[Emit, ...]) -> Log:
    for emit in emitted:
        actor = GRADER if emit.actor == "grader" else ENGINE
        log = append(log, run=run, at=T0 + timedelta(seconds=len(log)), actor=actor,
                     payload=emit.payload)  # fmt: skip
    return log


def play(
    opened: Step,
    answer,
    inputs: dict[int, tuple[Input, ...]],
    log: Log,
    run: str,
) -> Log:
    """Tick the day to its end, answering requests and feeding extra inputs at their minute."""
    world: World = opened.world
    log = record(log, run, opened.emitted)
    pending: list[Request] = list(opened.requests)
    for _ in range(24 * 60):
        while pending:
            result = step(world, answer(world, pending.pop(0)))
            world = result.world
            log = record(log, run, result.emitted)
            pending.extend(result.requests)
        if world.ended:
            break
        for extra in inputs.get(world.clock, ()):
            result = step(world, extra)
            world = result.world
            log = record(log, run, result.emitted)
            pending.extend(result.requests)
        result = step(world, Tick())
        world = result.world
        log = record(log, run, result.emitted)
        pending.extend(result.requests)
    return log


def floor_run() -> Log:
    run = "floor-run"
    scores = matrix()
    settings = FloorSettings(opens="09:00", closes="12:00", rates={"retail": 24, "telecom": 3})
    opened = open_day(
        seed=SEED,
        regime="self_organised",
        executor="matrix",
        settings=settings,
        layout=layout(),
        departments=tuple(d.id for d in DEPARTMENTS),
        tasks=TASKS,
        agents=floor_agents(),
        day=1,
        clock=0,
        matrix=matrix_id(scores),
    )

    def answer(_: World, request: Request) -> Input:
        match request:
            case Run(case=case, agent=agent, department=department, task_id=task):
                found = matrix_outcome(scores, SEED, case, agent, department, task)
                assert found is not None, (department, task)
                return Resolved(case=case, outcome=found)
            case PlanRequest(agent=agent, trigger=trigger, view=view):
                return Planned(
                    agent=agent,
                    trigger=trigger,
                    reply=PlanReply(blocks=rule_plan(view), planner="rule"),
                )

    log = append((), run=run, at=T0, actor=ENGINE, payload=run_started(run, "fixture"))
    return play(opened, answer, {}, log, run)


def visit_run() -> Log:
    run = "visit-run"
    settings = FloorSettings(opens="09:00", closes="10:00", rates={"retail": 5, "telecom": 4})
    opened = open_day(
        seed=SEED,
        regime="fixed",
        executor="live",
        settings=settings,
        layout=layout(),
        departments=tuple(d.id for d in DEPARTMENTS),
        tasks=TASKS,
        agents=floor_agents(),
        day=1,
        clock=0,
    )

    def answer(_: World, request: Request) -> Input:
        match request:
            case Run(case=case, visit=visit, agent=agent, department=department, task_id=task):
                passed = visit is not None or case.endswith("2")
                termination = "customer_stop" if visit else "agent_closed"
                episode = f"episode-{case}"
                graded = EpisodeGraded(
                    episode_id=episode,
                    agent=agent,
                    department=department,
                    task_id=task,
                    outcome="pass" if passed else "fail",
                    basis=("DB",),
                    checks=(Check(name="DB", passed=passed),),
                    reported=(),
                    termination=termination,
                    governed=False,
                    trajectory="sha256:" + sha256_hex(f"fixture trajectory {case}"),
                )
                return Resolved(
                    case=case,
                    outcome=Outcome(
                        passed=passed,
                        minutes=9,
                        termination=termination,
                        usage=UsageTotals(calls=3, input_tokens=1500, output_tokens=180),
                        episode_id=episode,
                        graded=graded,
                        failed_checks=() if passed else ("DB",),
                    ),
                )
            case PlanRequest(agent=agent, trigger=trigger, view=view):
                return Planned(agent=agent, trigger=trigger,
                               reply=PlanReply(blocks=rule_plan(view), planner="rule"))  # fmt: skip

    inputs: dict[int, tuple[Input, ...]] = {
        12: (Visit(visit="visit-one", department="retail", task_id="2"),),
        30: (
            Visit(visit="visit-two", department="telecom", task_id="11"),
            Leave(visit="visit-two"),
        ),
    }
    log = append((), run=run, at=T0, actor=ENGINE, payload=run_started(run, "local"))
    return play(opened, answer, inputs, log, run)


def write(name: str, log: Log) -> None:
    text = export_jsonl(log)
    loaded = load(text)
    assert isinstance(loaded, Loaded), loaded
    out = HERE / name
    out.mkdir(exist_ok=True)
    (out / "events.jsonl").write_text(text, encoding="utf-8")
    state = json.dumps(loaded.state.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
    (out / "expected-state.json").write_text(state, encoding="utf-8")
    kinds = sorted({e.payload.type for e in log})
    print(f"{name}: {len(log)} events, head {loaded.state.head[:12]}; {', '.join(kinds)}")


def main() -> None:
    write("floor-run", floor_run())
    write("visit-run", visit_run())


if __name__ == "__main__":
    main()
