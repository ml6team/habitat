"""Grading in worker processes (design note 069).

A replay is CPU work in Python: one process grades about one τ episode a second, fewer for
airline, whatever the threads. With many episodes in flight, grading in one process
becomes the gate's bottleneck. A pool of worker processes, each holding its own copy of the
grader's context, grades with the same code in parallel. Without a pool the grader grades
in its own process, one episode at a time, as before.
"""

import multiprocessing
import os
from collections.abc import Callable, Mapping
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from habitat_core.episodes import EpisodeRecord, GradeReport

from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.logs import quieten_tau
from habitat_grader.shell.replay import grade

WORKERS_ENV = "HABITAT_GRADER_WORKERS"
Grade = Callable[[EpisodeRecord], GradeReport]

_context: GraderContext | None = None


def _start(root: str) -> None:
    global _context
    quieten_tau(os.environ)
    loaded = load_context(Path(root))
    if isinstance(loaded, tuple):
        raise RuntimeError("; ".join(p.render() for p in loaded))
    _context = loaded


def _grade(record: str) -> str:
    assert _context is not None, "the worker has no grader context"
    return grade(_context, EpisodeRecord.model_validate_json(record)).model_dump_json()


def workers_from(environ: Mapping[str, str]) -> int:
    value = environ.get(WORKERS_ENV, "").strip()
    return max(0, int(value)) if value else 0


class GradingPool:
    """Worker processes that grade records with the workspace at `root`."""

    def __init__(self, root: Path, workers: int) -> None:
        self._pool = ProcessPoolExecutor(
            max_workers=workers,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_start,
            initargs=(str(root),),
        )

    def grade(self, record: EpisodeRecord) -> GradeReport:
        found = self._pool.submit(_grade, record.model_dump_json()).result()
        return GradeReport.model_validate_json(found)

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
