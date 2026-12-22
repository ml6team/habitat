"""Building the score matrix from real episodes, once per configuration class (note 032).

Every class attempts N train tasks per department its agents hold a badge for, K times,
through the ordinary episode path into a matrix run. The matrix is cached by its inputs:
building it again with the same classes, tasks and K runs no episode.
"""

from collections.abc import Callable, Mapping
from pathlib import Path

import httpx
from habitat_core.allocation_experiment import MatrixSpec
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.domain import Message
from habitat_core.draws import uniform
from habitat_core.events import EpisodeGraded, EpisodeStarted
from habitat_core.floor import episode_minutes
from habitat_core.matrix import (
    MATRIX_KIND,
    Attempt,
    Cell,
    ScoreMatrix,
    configuration_class,
    matrix_content,
)
from habitat_core.reward import record_handed_off

from habitat_control.core.episode import EpisodePlan
from habitat_control.shell.runner import (
    Finished,
    Settings,
    artefact_store,
    reward_handoffs,
    run_episode,
    stores_of,
)
from habitat_control.shell.services import Registry
from habitat_control.shell.stores import read_log, run_archives
from habitat_control.shell.town import Floor, usage_totals

Progress = Callable[[str], None]


def classes_of(floor: Floor, by: str) -> dict[str, str]:
    return {
        a.id: configuration_class(
            floor.contexts.get(a.id),
            a.bundle.harness,
            a.bundle.models,
            a.id if by == "agent" else None,
        )
        for a in floor.agents
    }


def matrix_tasks(floor: Floor, spec: MatrixSpec, seed: int) -> dict[str, tuple[str, ...]]:
    """N train tasks per department, drawn by hash so the choice is stable."""
    return {
        department: tuple(
            sorted(tasks, key=lambda t, d=department: uniform(seed, "matrix-task", d, t))[
                : spec.tasks
            ]
        )
        for department, tasks in floor.tasks.items()
        if tasks
    }


def inputs_key(
    settings: Settings,
    classes: Mapping[str, str],
    tasks: Mapping[str, tuple[str, ...]],
    spec: MatrixSpec,
) -> str:
    body = {
        "workspace": settings.workspace.habitat.name,
        "profile": settings.profile,
        "transport": settings.transport,
        "classes": dict(classes),
        "tasks": {d: list(t) for d, t in tasks.items()},
        "k": spec.k,
        "by": spec.by,
    }
    return sha256_hex(canonical_json(body))[:16]


def cache_path(settings: Settings, key: str) -> Path:
    return settings.data_dir / "matrices" / f"{key}.json"


def attempt_of(finished: Finished, settings: Settings) -> Attempt:
    record = finished.record
    messages = sum(1 for t in record.transcript if isinstance(t, Message) and t.role != "system")
    verdict = finished.report.verdict
    return Attempt(
        passed=finished.report.outcome == "pass",
        minutes=episode_minutes(messages, len(record.calls)),
        termination=record.termination,
        handed_off=record_handed_off(record, reward_handoffs(settings)),
        usage=usage_totals(finished.summary),
        episode_id=finished.episode_id,
        trajectory=finished.trajectory,
        failed_checks=tuple(c.name for c in verdict.checks if not c.passed) if verdict else (),
    )


def _finished_attempts(settings: Settings, run_id: str) -> dict[tuple[str, str, int], Attempt]:
    """Attempts the matrix run already holds, keyed by department, task and seed, so a
    build that was interrupted does not run them again (note 037)."""
    stores = stores_of(settings)
    log = read_log(stores, run_id)
    seeds: dict[tuple[str, str, str], int] = {}
    found: dict[tuple[str, str, int], Attempt] = {}
    store = run_archives(stores, run_id)
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted(agent=agent, department=department, task_id=task, seed=seed):
                seeds[(agent, department, task)] = seed
            case EpisodeGraded(agent=agent, department=department, task_id=task) as graded:
                seed = seeds.get((agent, department, task))
                archive = store.read(graded.trajectory)
                if seed is None or archive is None:
                    continue
                finished = Finished(
                    run=run_id,
                    episode_id=archive.episode_id,
                    plan=EpisodePlan(
                        department=department, domain=department, task_id=task, agent=agent,
                        modules=(), role_card="", harness="",
                    ),
                    record=archive.record,
                    report=archive.grade,
                    summary=archive.summary,
                    baselines=(),
                    trajectory=graded.trajectory,
                    governed=archive.governed,
                )  # fmt: skip
                found[(department, task, seed)] = attempt_of(finished, settings)
            case _:
                pass
    return found


def build_matrix(
    settings: Settings,
    services: Registry | None,
    floor: Floor,
    spec: MatrixSpec,
    *,
    seed: int = 0,
    client: Callable[[], httpx.Client] | None = None,
    progress: Progress = lambda _: None,
) -> ScoreMatrix:
    """The matrix for this floor's classes, from the cache or from real episodes."""
    classes = classes_of(floor, spec.by)
    tasks = matrix_tasks(floor, spec, seed)
    key = inputs_key(settings, classes, tasks, spec)
    cached = cache_path(settings, key)
    if cached.is_file():
        return ScoreMatrix.model_validate_json(cached.read_text(encoding="utf-8"))
    if services is None:
        raise RuntimeError("building a score matrix needs `habitat up`")
    run_id = f"matrix-{key[:12]}"
    done = _finished_attempts(settings, run_id)
    by_id = {a.id: a for a in floor.agents}
    cells: list[Cell] = []
    for configuration in sorted(set(classes.values())):
        members = sorted(a for a, c in classes.items() if c == configuration)
        for department, chosen in tasks.items():
            runner = next((a for a in members if department in by_id[a].badges), None)
            if runner is None:
                continue
            attempts: list[Attempt] = []
            for task_id in chosen:
                for attempt in range(spec.k):
                    if (department, task_id, attempt) in done:
                        attempts.append(done[(department, task_id, attempt)])
                        continue
                    progress(f"{configuration} {department} task {task_id} attempt {attempt + 1}")
                    finished = run_episode(
                        settings,
                        services,
                        department=department,
                        task_id=task_id,
                        agent=runner,
                        seed=attempt,
                        run_id=run_id,
                        client=client,
                        context=floor.contexts.get(runner),
                    )
                    attempts.append(attempt_of(finished, settings))
                cells.append(
                    Cell(
                        configuration=configuration,
                        department=department,
                        task_id=task_id,
                        attempts=tuple(attempts),
                    )
                )
                attempts = []
    matrix = ScoreMatrix(
        workspace=settings.workspace.habitat.name,
        profile=settings.profile,
        built_from=run_id,
        by=spec.by,
        tasks=tasks,
        classes=classes,
        cells=tuple(cells),
    )
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(matrix.model_dump_json(indent=2), encoding="utf-8")
    artefact_store(settings).put(MATRIX_KIND, 0, matrix_content(matrix))
    return matrix
