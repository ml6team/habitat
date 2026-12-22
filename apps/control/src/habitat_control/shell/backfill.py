"""`habitat grade backfill` and `habitat grade repeat` (design note 175, part A, A7, A10).

Re-grades each archived episode whose grade holds no counts and asks the survey of each that
has none, appending `EpisodeRecounted` and `CustomerSurveyed` to a run of the backfill's own;
the episode's run is never written to. The re-grade must reproduce the recorded verdict: the
first that differs stops the backfill, and nothing is appended for that episode (B175.6).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime

import httpx
from habitat_core.events import EpisodeRecounted, Payload
from habitat_core.survey import Survey
from habitat_core.survey_gate import GateReading, gate_inputs, read_gate

from habitat_control.core.backfill import (
    BackfillItem,
    backfill_items,
    backfill_run,
    repeat_items,
    repeat_run,
    repeat_sample,
    verdict_change,
)
from habitat_control.ports import EventStore
from habitat_control.shell.runner import (
    GRADER,
    EpisodeError,
    Settings,
    ensure_run,
    grade,
    resolve,
    stores_of,
)
from habitat_control.shell.services import Registry
from habitat_control.shell.stores import read_log, run_archives
from habitat_control.shell.survey import read_survey, survey_episode


class BackfillError(Exception):
    """The backfill cannot start: no valid survey to ask, or no route to its role."""


@dataclass(frozen=True)
class BackfillReport:
    run: str | None
    recounted: int
    surveyed: int
    skipped: tuple[str, ...]
    stopped: str | None


def _survey(settings: Settings) -> Survey:
    found = read_survey(settings.root, settings.workspace)
    if not isinstance(found, Survey):
        raise BackfillError("no valid constitution/survey.yaml: `habitat validate` names why")
    return found


def backfill(
    settings: Settings,
    registry: Registry,
    connect: Callable[[], httpx.Client],
    *,
    counts: bool,
    survey: bool,
    day: date,
) -> BackfillReport:
    stores = stores_of(settings)
    names = stores.runs.names()
    logs = {name: read_log(stores, name) for name in names}
    items = backfill_items(logs, counts=counts, survey=survey)
    asked = _survey(settings) if survey and any(i.survey for i in items) else None
    try:
        endpoint = resolve(settings, asked.role) if asked is not None else None
    except EpisodeError as error:
        raise BackfillError(f"no route to the survey's role: {error}") from error
    run: str | None = None
    store: EventStore | None = None
    recounted = surveyed = 0
    skipped: list[str] = []

    def append(payload: Payload) -> None:
        nonlocal run, store
        if store is None:
            run = backfill_run(names, day)
            store = ensure_run(settings, run)
        store.append(payload, GRADER, datetime.now(UTC))

    def stop(item: BackfillItem, change: str) -> BackfillReport:
        why = f"{item.run} {item.episode_id}: {change}; nothing was appended for it"
        return BackfillReport(run, recounted, surveyed, tuple(skipped), why)

    with connect() as http:
        for item in items:
            archive = run_archives(stores, item.run).read(item.archive)
            if archive is None:
                skipped.append(f"{item.run} {item.episode_id}: no archive")
                continue
            if item.counts:
                report = grade(http, registry, archive.record)
                change = verdict_change(item, report)
                if change is not None:
                    return stop(item, change)
                append(
                    EpisodeRecounted(
                        episode_run=item.run,
                        episode_id=item.episode_id,
                        department=item.department,
                        task_id=item.task_id,
                        checks=report.verdict.checks if report.verdict else (),
                        reported=report.reported,
                    )
                )
                recounted += 1
            if item.survey and asked is not None and endpoint is not None:
                event = survey_episode(
                    http, registry, asked, endpoint, item.episode_id, archive.record,
                    episode_run=item.run,
                )  # fmt: skip
                if event is not None:
                    append(event)
                    surveyed += 1
    return BackfillReport(run, recounted, surveyed, tuple(skipped), None)


@dataclass(frozen=True)
class RepeatReport:
    run: str | None
    drawn: tuple[tuple[str, str], ...]
    available: int
    size: int
    answered: int
    failed: int


def repeat(
    settings: Settings,
    registry: Registry,
    connect: Callable[[], httpx.Client],
    *,
    size: int,
    times: int,
    temperature: float,
    seed: int,
    day: date,
) -> RepeatReport:
    """`habitat grade repeat` (A10, B175.11 to B175.13): `size` visits whose survey at
    temperature 0 was answered, drawn by `seed`, each asked `times` more times at
    `temperature`, every answer or why none appended to a run of the sample's own."""
    stores = stores_of(settings)
    names = stores.runs.names()
    logs = {name: read_log(stores, name) for name in names}
    items = repeat_items(logs)
    drawn = repeat_sample(items, size, seed)
    asked = _survey(settings) if drawn else None
    try:
        endpoint = resolve(settings, asked.role) if asked is not None else None
    except EpisodeError as error:
        raise BackfillError(f"no route to the survey's role: {error}") from error
    run = repeat_run(names, day)
    store: EventStore | None = None
    answered = failed = 0
    with connect() as http:
        for item in drawn:
            archive = run_archives(stores, item.run).read(item.archive)
            if archive is None or asked is None or endpoint is None:
                continue
            for _ in range(times):
                event = survey_episode(
                    http, registry, asked, endpoint, item.episode_id, archive.record,
                    episode_run=item.run, temperature=temperature,
                )  # fmt: skip
                if event is None:
                    continue
                if store is None:
                    store = ensure_run(settings, run)
                store.append(event, GRADER, datetime.now(UTC))
                answered += event.csat is not None
                failed += event.csat is None
    return RepeatReport(
        run=run if store is not None else None,
        drawn=tuple((i.run, i.episode_id) for i in drawn),
        available=len(items),
        size=size,
        answered=answered,
        failed=failed,
    )


def gate(settings: Settings) -> tuple[GateReading, dict[str, GateReading]]:
    """The survey's validity gate on the record (A11): over every department, which decides,
    and over each department apart, for information."""
    stores = stores_of(settings)
    logs = {
        name: tuple(envelope.payload for envelope in read_log(stores, name))
        for name in stores.runs.names()
    }
    visits, answers = gate_inputs(logs)
    departments = sorted({visit.department for visit in visits})
    apart = {
        department: read_gate(tuple(v for v in visits if v.department == department), answers)
        for department in departments
    }
    return read_gate(visits, answers), apart
