"""The allocation experiment: regimes over one score matrix, one quarantined run per arm and
seed, and the report folded from those runs (design note 032)."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
import yaml
from habitat_core.allocation_experiment import (
    AllocationArmReport,
    AllocationSpec,
    allocation_report,
    load_allocation_spec,
)
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.events import ExperimentStarted, Log
from habitat_core.experiments import run_name
from habitat_core.matrix import ScoreMatrix, matrix_id
from habitat_core.problems import Problems

from habitat_control.shell.experiments import logged
from habitat_control.shell.matrix import build_matrix
from habitat_control.shell.runner import Settings
from habitat_control.shell.services import Registry
from habitat_control.shell.town import (
    Floor,
    Planner,
    TownRun,
    floor_override,
    floor_settings,
    matrix_executor,
    prepare_floor,
    run_town,
)

Progress = Callable[[str], None]


@dataclass(frozen=True, slots=True)
class LoadedAllocation:
    spec: AllocationSpec
    digest: str


def load_allocation(settings: Settings, path: Path, name: str) -> LoadedAllocation | Problems:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    departments = tuple(d.id for d in settings.workspace.org.departments)
    found = load_allocation_spec(data, f"experiments/{name}.yaml", departments)
    if isinstance(found, tuple):
        return found
    digest = "sha256:" + sha256_hex(canonical_json(found.model_dump(mode="json")))
    return LoadedAllocation(spec=found, digest=digest)


@dataclass(frozen=True, slots=True)
class AllocationReport:
    experiment: str
    matrix: str
    built_from: str
    assumption: str
    planner: str
    arms: tuple[AllocationArmReport, ...]


def _floor(spec: AllocationSpec, matrix: ScoreMatrix, base: Floor) -> Floor:
    """The floor's demand draws only the matrix's tasks, in the spec's departments."""
    tasks = {d: t for d, t in matrix.tasks.items() if d in spec.departments}
    return Floor(agents=base.agents, contexts=base.contexts, tasks=tasks, profiles=base.profiles)


def run_allocation(
    settings: Settings,
    services: Registry | None,
    *,
    name: str,
    loaded: LoadedAllocation,
    planner: Planner,
    planner_name: str,
    arm: str | None = None,
    seed: int | None = None,
    client: Callable[[], httpx.Client] | None = None,
    progress: Progress = lambda _: None,
    stop: Callable[[], bool] = lambda: False,
) -> AllocationReport:
    """Build or reuse the matrix, run every arm and seed not yet run, and fold the report."""
    spec = loaded.spec
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(600, connect=10)))
    with connect() as http:
        base = prepare_floor(settings, http=http if services else None, services=services)
    matrix = build_matrix(settings, services, base, spec.matrix, client=client, progress=progress)
    floor = _floor(spec, matrix, base)
    demand = floor_override(floor_settings(settings), spec.floor)
    for arm_name in [arm] if arm else list(spec.arms):
        for chosen in [seed] if seed is not None else list(spec.seeds):
            run_id = run_name(name, arm_name, chosen)
            if _has_days(settings, run_id, spec.days):
                progress(f"{run_id} already ran")
                continue
            started = ExperimentStarted(
                experiment=name,
                arm=arm_name,
                seed=chosen,
                spec=loaded.digest,
                overrides=spec.arms[arm_name].model_dump(mode="json"),
            )
            town = TownRun(
                run_id=run_id,
                regime=spec.arms[arm_name].regime,
                executor="matrix",
                floor=demand,
                seed=chosen,
                days=spec.days,
                matrix=matrix,
                experiment=started,
            )
            run_town(settings, town, floor, matrix_executor(matrix), planner, stop=stop)
            progress(f"finished {run_id}")
    return report(settings, name, loaded, matrix, planner_name)


def _log(settings: Settings, run_id: str) -> Log | None:
    """The run's log from the store (design note 150 §8); None for no such run."""
    return logged(settings, run_id)


def _has_days(settings: Settings, run_id: str, days: int) -> bool:
    """Whether the arm's run already ended its days; an interrupted arm resumes instead."""
    log = _log(settings, run_id)
    return log is not None and sum(e.payload.type == "DayEnded" for e in log) >= days


def report(
    settings: Settings,
    name: str,
    loaded: LoadedAllocation,
    matrix: ScoreMatrix,
    planner_name: str,
) -> AllocationReport:
    spec = loaded.spec
    logs = [
        log
        for arm in spec.arms
        for seed in spec.seeds
        if (log := _log(settings, run_name(name, arm, seed))) is not None
    ]
    return AllocationReport(
        experiment=name,
        matrix=matrix_id(matrix),
        built_from=matrix.built_from,
        assumption=matrix.assumption,
        planner=planner_name,
        arms=tuple(allocation_report(a, spec.arms[a].regime, logs) for a in spec.arms),
    )
