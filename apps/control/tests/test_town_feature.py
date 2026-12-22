"""Step definitions for features/town.feature (design notes 031 and 032). Offline: fakes."""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.allocation_experiment import MatrixSpec, day_measures
from habitat_core.demand import FloorSettings
from habitat_core.events import EpisodeCompleted, EpisodeGraded, ExperimentStarted, Log, RunStarted
from habitat_core.jsonl import Loaded, load
from habitat_core.matrix import ScoreMatrix, matrix_id
from habitat_core.splits import SplitLock
from pytest_bdd import given, scenarios, then, when

from habitat_control.shell.allocation import AllocationReport, load_allocation, run_allocation
from habitat_control.shell.matrix import build_matrix
from habitat_control.shell.runner import Settings
from habitat_control.shell.town import (
    TownRun,
    live_executor,
    prepare_floor,
    rule_planner,
    run_town,
    synthetic_executor,
)
from tests.fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("town.feature")


class Ctx:
    def __init__(self) -> None:
        self.fake = FakeServices(
            behaviour=lambda resolve, d, t: ("pass" if len(t) % 2 else "fail", False)
        )
        self.settings: Settings | None = None
        self.logs: list[Log] = []
        self.matrix: ScoreMatrix | None = None
        self.rollouts_before = 0
        self.again: ScoreMatrix | None = None
        self.report: AllocationReport | None = None
        self.lock: SplitLock | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _log(settings: Settings, run_id: str) -> Log:
    loaded = load((settings.data_dir / run_id / "events.jsonl").read_text(encoding="utf-8"))
    assert isinstance(loaded, Loaded), loaded
    return loaded.log


@given("the reference workspace")
def reference(ctx: Ctx, tmp_path: Path) -> None:
    root = copy_reference(tmp_path)
    ctx.settings = settings_for(root, tmp_path / "runs")
    ctx.lock = SplitLock.model_validate(
        json.loads((root / "constitution" / "splits.lock.json").read_text(encoding="utf-8"))
    )


@given("the reference workspace with fake env, rollout and grader services")
def reference_with_fakes(ctx: Ctx, tmp_path: Path) -> None:
    reference(ctx, tmp_path)


@when("a synthetic town day runs twice into two runs with the same seed")
def synthetic_twice(ctx: Ctx) -> None:
    assert ctx.settings is not None
    floor = prepare_floor(ctx.settings)
    for run_id in ("town-a", "town-b"):
        town = TownRun(
            run_id=run_id,
            regime="dispatcher",
            executor="synthetic",
            floor=ctx.settings.workspace.floor or FloorSettings(),
        )
        run_town(ctx.settings, town, floor, synthetic_executor(0))
        ctx.logs.append(_log(ctx.settings, run_id))


def _payloads(log: Log) -> list[tuple[str, dict[str, Any]]]:
    return [
        (e.actor.kind, e.payload.model_dump(mode="json", exclude={"run_id"}))
        for e in log
        if not isinstance(e.payload, RunStarted)
    ]


@then("the two logs are equal")
def equal_logs(ctx: Ctx) -> None:
    assert _payloads(ctx.logs[0]) == _payloads(ctx.logs[1])


@then("each log loads without problems")
def loads(ctx: Ctx) -> None:
    assert all(len(log) > 100 for log in ctx.logs)


@when("a live town day runs for two simulated hours")
def live_day(ctx: Ctx) -> None:
    assert ctx.settings is not None
    floor = prepare_floor(ctx.settings, http=ctx.fake.client(), services=REGISTRY)
    town = TownRun(
        run_id="town-live",
        regime="fixed",
        executor="live",
        floor=FloorSettings(opens="09:00", closes="11:00", rates={"retail": 4.0, "airline": 2.0}),
    )
    run_dir = ctx.settings.data_dir / "town-live"
    executor = live_executor(ctx.settings, REGISTRY, floor, run_dir, client=ctx.fake.client)
    run_town(ctx.settings, town, floor, executor, rule_planner)
    ctx.logs = [_log(ctx.settings, "town-live")]


@then("every episode the services ran was a train task")
def train_only(ctx: Ctx) -> None:
    assert ctx.lock is not None
    sessions = list(ctx.fake.sessions.values())
    assert sessions
    for session in sessions:
        assert session["task_id"] in ctx.lock.departments[session["department"]].train


@then("every completed case was graded by the grader and has its trajectory archived")
def graded_archived(ctx: Ctx) -> None:
    assert ctx.settings is not None
    log = ctx.logs[0]
    completed = {e.payload.case for e in log if isinstance(e.payload, EpisodeCompleted)}
    graded = {e.payload.case: e for e in log if isinstance(e.payload, EpisodeGraded)}
    assert completed
    assert completed == set(graded)
    for envelope in graded.values():
        assert envelope.actor.kind == "grader"
        assert isinstance(envelope.payload, EpisodeGraded)
        name = envelope.payload.trajectory.removeprefix("sha256:") + ".json"
        assert (ctx.settings.data_dir / "town-live" / "trajectories" / name).is_file()


def _build(ctx: Ctx) -> ScoreMatrix:
    assert ctx.settings is not None
    floor = prepare_floor(ctx.settings, http=ctx.fake.client(), services=REGISTRY)
    return build_matrix(
        ctx.settings, REGISTRY, floor, MatrixSpec(tasks=2, k=2), client=ctx.fake.client
    )


@when("a score matrix is built with 2 tasks and 2 attempts per department")
def matrix_built(ctx: Ctx) -> None:
    ctx.matrix = _build(ctx)


@then("the services ran 2 attempts of 2 train tasks per department for one configuration class")
def ran_attempts(ctx: Ctx) -> None:
    assert ctx.matrix is not None
    assert ctx.lock is not None
    assert len(set(ctx.matrix.classes.values())) == 1
    departments = {d for d, tasks in ctx.matrix.tasks.items() if tasks}
    assert len(ctx.fake.rollouts) == 2 * 2 * len(departments)
    for cell in ctx.matrix.cells:
        assert len(cell.attempts) == 2
        assert cell.task_id in ctx.lock.departments[cell.department].train


@then("building it again runs no episode and gives the same matrix id")
def cached(ctx: Ctx) -> None:
    assert ctx.matrix is not None
    before = len(ctx.fake.rollouts)
    again = _build(ctx)
    assert len(ctx.fake.rollouts) == before
    assert matrix_id(again) == matrix_id(ctx.matrix)


@given("the reference workspace and a score matrix")
def with_matrix(ctx: Ctx, tmp_path: Path) -> None:
    reference(ctx, tmp_path)
    ctx.matrix = _build(ctx)


SPEC = {
    "version": 0,
    "kind": "allocation",
    "departments": ["retail", "telecom", "airline", "banking_knowledge"],
    "seeds": [0, 1],
    "matrix": {"tasks": 2, "k": 2},
    "floor": {
        "shocks": [{"department": "retail", "start": "10:00", "minutes": 60, "multiplier": 3}]
    },
    "arms": {
        "fixed": {"regime": "fixed"},
        "dispatcher": {"regime": "dispatcher"},
        "self_organised": {"regime": "self_organised"},
    },
}


@when("the allocation experiment runs with the rule planner")
def allocation_runs(ctx: Ctx) -> None:
    assert ctx.settings is not None
    path = ctx.settings.root / "constitution" / "experiments" / "allocation-test.yaml"
    path.write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    loaded = load_allocation(ctx.settings, path, "allocation-test")
    assert not isinstance(loaded, tuple), loaded
    ctx.report = run_allocation(
        ctx.settings,
        REGISTRY,
        name="allocation-test",
        loaded=loaded,
        planner=rule_planner,
        planner_name="rule",
        client=ctx.fake.client,
    )


@then("each arm and seed is a quarantined run that starts with ExperimentStarted")
def quarantined(ctx: Ctx) -> None:
    assert ctx.settings is not None
    for arm in SPEC["arms"]:  # type: ignore[union-attr]
        for seed in (0, 1):
            log = _log(ctx.settings, f"exp-allocation-test-{arm}-s{seed}")
            assert isinstance(log[0].payload, RunStarted)
            assert isinstance(log[1].payload, ExperimentStarted)
            assert log[1].payload.arm == arm
            ctx.logs.append(log)


@then("every measure in the report equals the value recomputed from the runs' logs")
def measures_match(ctx: Ctx) -> None:
    assert ctx.report is not None
    reported = [run for arm in ctx.report.arms for run in arm.runs]
    assert sorted(m.model_dump_json() for m in reported) == sorted(
        day_measures(log).model_dump_json() for log in ctx.logs
    )
    for arm in ctx.report.arms:
        assert arm.summary["verified"] is not None
        assert arm.summary["verified"].n == 2


@then("the report names the matrix and its class assumption")
def names_matrix(ctx: Ctx) -> None:
    assert ctx.report is not None
    assert ctx.matrix is not None
    assert ctx.report.matrix == matrix_id(ctx.matrix)
    assert "role cards" in ctx.report.assumption
