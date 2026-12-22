"""What `habitat grade backfill` does (design note 175, part A, A7). Pure.

An episode is recounted when its grade holds no counts and no backfill recounted it; it is
surveyed when no survey of it at temperature 0 was recorded, in its own run or a backfill's (a
repeat is not its survey, B175.10). A backfill's own runs are never backfilled. Its run is
`backfill-<date>-<n>`, numbered after the day's others.

The repeatability sample (A10) draws, by a seed, visits whose survey at temperature 0 was
answered, into `survey-repeat-<date>-<n>`.
"""

import random
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date

from habitat_core.episodes import GradeReport, Outcome
from habitat_core.events import CustomerSurveyed, EpisodeGraded, EpisodeRecounted, Log
from habitat_core.survey import measured

PREFIX = "backfill-"
REPEAT_PREFIX = "survey-repeat-"

Key = tuple[str, str]


@dataclass(frozen=True)
class BackfillItem:
    run: str
    episode_id: str
    department: str
    task_id: str
    archive: str
    outcome: Outcome
    basis: tuple[str, ...]
    passes: tuple[tuple[str, bool], ...]
    counts: bool
    survey: bool


def is_backfill(run: str) -> bool:
    return run.startswith(PREFIX)


def done(logs: Mapping[str, Log]) -> tuple[frozenset[Key], frozenset[Key]]:
    """The episodes already recounted and already surveyed, as (run, episode)."""
    recounted: set[Key] = set()
    surveyed: set[Key] = set()
    for run, log in logs.items():
        for envelope in log:
            payload = envelope.payload
            if isinstance(payload, EpisodeRecounted):
                recounted.add((payload.episode_run, payload.episode_id))
            elif isinstance(payload, CustomerSurveyed) and measured(payload):
                surveyed.add((payload.episode_run or run, payload.episode_id))
    return frozenset(recounted), frozenset(surveyed)


def _counted(graded: EpisodeGraded) -> bool:
    return any(c.total is not None for c in (*graded.checks, *graded.reported))


def backfill_items(
    logs: Mapping[str, Log], *, counts: bool, survey: bool
) -> tuple[BackfillItem, ...]:
    """Each graded episode of a run that is not a backfill's, in the record's order, with
    what it still needs; none that needs nothing."""
    recounted, surveyed = done(logs)
    found: list[BackfillItem] = []
    for run in sorted(r for r in logs if not is_backfill(r)):
        for envelope in logs[run]:
            graded = envelope.payload
            if not isinstance(graded, EpisodeGraded):
                continue
            key = (run, graded.episode_id)
            recount = counts and key not in recounted and not _counted(graded)
            ask = survey and key not in surveyed
            if recount or ask:
                found.append(
                    BackfillItem(
                        run=run,
                        episode_id=graded.episode_id,
                        department=graded.department,
                        task_id=graded.task_id,
                        archive=graded.trajectory,
                        outcome=graded.outcome,
                        basis=graded.basis,
                        passes=tuple((c.name, c.passed) for c in graded.checks),
                        counts=recount,
                        survey=ask,
                    )
                )
    return tuple(found)


def numbered_run(prefix: str, names: Iterable[str], day: date) -> str:
    """`<prefix><day>-<n>`, numbered after the day's others of the same prefix."""
    stamp = day.isoformat()
    pattern = re.compile(rf"^{re.escape(prefix)}{stamp}-(?P<n>\d+)$")
    taken = [
        int(found.group("n"))
        for found in (pattern.match(name) for name in names)
        if found is not None
    ]
    return f"{prefix}{stamp}-{max(taken, default=0) + 1}"


def backfill_run(names: Iterable[str], day: date) -> str:
    """The backfill's run: `backfill-<day>-<n>`, numbered after the day's others."""
    return numbered_run(PREFIX, names, day)


@dataclass(frozen=True)
class RepeatItem:
    """A visit the repeatability sample may draw: its run, id, task and archive."""

    run: str
    episode_id: str
    department: str
    task_id: str
    archive: str


def repeat_items(logs: Mapping[str, Log]) -> tuple[RepeatItem, ...]:
    """B175.11: each graded visit whose survey at temperature 0 was answered, once, in the
    record's order; never one whose only survey failed or is a repeat."""
    answered: set[Key] = set()
    for run, log in logs.items():
        for envelope in log:
            payload = envelope.payload
            if (
                isinstance(payload, CustomerSurveyed)
                and measured(payload)
                and payload.csat is not None
            ):
                answered.add((payload.episode_run or run, payload.episode_id))
    found: list[RepeatItem] = []
    seen: set[Key] = set()
    for run in sorted(r for r in logs if not is_backfill(r)):
        for envelope in logs[run]:
            graded = envelope.payload
            if not isinstance(graded, EpisodeGraded):
                continue
            key = (run, graded.episode_id)
            if key in answered and key not in seen:
                seen.add(key)
                found.append(
                    RepeatItem(
                        run=run,
                        episode_id=graded.episode_id,
                        department=graded.department,
                        task_id=graded.task_id,
                        archive=graded.trajectory,
                    )
                )
    return tuple(found)


def repeat_sample(items: tuple[RepeatItem, ...], size: int, seed: int) -> tuple[RepeatItem, ...]:
    """B175.12: `size` of `items` drawn by `seed`, in the record's order; all when fewer."""
    if size >= len(items):
        return items
    chosen = sorted(random.Random(seed).sample(range(len(items)), size))
    return tuple(items[i] for i in chosen)


def repeat_run(names: Iterable[str], day: date) -> str:
    """The sample's run: `survey-repeat-<day>-<n>`, numbered after the day's others."""
    return numbered_run(REPEAT_PREFIX, names, day)


def verdict_change(item: BackfillItem, report: GradeReport) -> str | None:
    """How a re-grade's verdict differs from the recorded one (B175.6): its outcome, its
    basis or a gated check's pass; none when it reproduces it."""
    if report.outcome != item.outcome:
        return f"the run recorded {item.outcome!r}, the re-grade gave {report.outcome!r}"
    basis = report.verdict.basis if report.verdict else report.basis
    if tuple(basis) != item.basis:
        return f"the run recorded basis {item.basis}, the re-grade {tuple(basis)}"
    passes = tuple((c.name, c.passed) for c in (report.verdict.checks if report.verdict else ()))
    for (name, recorded), (_, regraded) in zip(item.passes, passes, strict=False):
        if recorded != regraded:
            return (
                f"the run recorded check {name} passed={recorded}, the re-grade passed={regraded}"
            )
    if [n for n, _ in passes] != [n for n, _ in item.passes]:
        return f"the run recorded checks {item.passes}, the re-grade {passes}"
    return None
