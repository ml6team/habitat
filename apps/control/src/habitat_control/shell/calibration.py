"""Principle 3 across the runs of a data directory (design note 058).

Reads every run that is not a quarantined experiment arm, takes each graded episode's
counterpart from its archive (or its visit, which the fold reads from the log) and folds
the calibration report. Reading only: nothing is written. The runs are the record's, through
its stores (design note 150 §8), whichever holds them.
"""

from pathlib import Path

from habitat_core.calibration import CalibrationReport, CalibrationSpec, Played, calibration, played
from habitat_core.episodes import CounterpartKind
from habitat_core.events import EpisodeGraded, ExperimentStarted

from habitat_control.ports import Stores
from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import read_log, run_archives, stores_at

QUARANTINED_PREFIX = "exp-"


def runs_to_read(stores: Stores, names: tuple[str, ...] | None) -> tuple[str, ...]:
    """The runs to read: those named that hold a log, else every run but quarantined
    experiment arms, by name."""
    known = stores.runs.names()
    if names is not None:
        return tuple(n for n in names if n in known)
    return tuple(sorted(n for n in known if not n.startswith(QUARANTINED_PREFIX)))


def played_in(stores: Stores, run: str) -> tuple[Played, ...]:
    log = read_log(stores, run)
    if any(isinstance(e.payload, ExperimentStarted) for e in log):
        return ()  # an arm run under another name is still quarantined
    archives = run_archives(stores, run)
    counterparts: dict[str, CounterpartKind] = {}
    for envelope in log:
        if isinstance(envelope.payload, EpisodeGraded):
            try:
                archive = archives.read(envelope.payload.trajectory)
            except StoreError:
                archive = None
            if archive is not None:
                counterparts[envelope.payload.episode_id] = archive.record.counterpart
    return played(log, counterparts)


def report(data_dir: Path, spec: CalibrationSpec) -> tuple[CalibrationReport, tuple[str, ...]]:
    """The report and the runs it read."""
    stores = stores_at(data_dir)
    runs = runs_to_read(stores, spec.runs)
    episodes = tuple(p for run in runs for p in played_in(stores, run))
    found = calibration(
        episodes, spec.departments, confidence=spec.confidence, min_human=spec.min_human
    )
    return found, runs
