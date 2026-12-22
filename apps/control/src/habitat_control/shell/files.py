"""The file adapters of the record's ports that `shell/store.py` and `shell/artefacts.py` do
not already hold (design note 150 §7): the runs of a data volume and its written-once reports.
They read and write what control wrote before the ports: nothing on disk changes."""

from pathlib import Path

from habitat_core.episodes import EpisodeArchive
from habitat_core.events import Log
from habitat_core.jsonl import Rejected
from habitat_core.record import ExperimentRun, experiment_runs, followed, run_facts

from habitat_control.ports import ReportFormat, ReportKind, Stores
from habitat_control.shell.artefacts import FileArtefactStore
from habitat_control.shell.memory import NoTraceRecord
from habitat_control.shell.store import (
    JsonlEventStore,
    TrajectoryStore,
    load_log,
    run_dirs,
    run_running,
)

EVENTS = "events.jsonl"
# Where a run's written-once outputs are files: the lab's report (`shell/lab.py`) and the
# verification map (`shell/verification.py`). A chain's report is in its own directory.
_REPORT_FILES: dict[tuple[str, str], str] = {
    ("lab", "json"): "lab/report.json",
    ("lab", "md"): "lab/report.md",
    ("verification-map", "json"): "verification-map.json",
    ("verification-map", "md"): "verification-map.md",
    ("chain", "json"): "report.json",
    ("chain", "md"): "report.md",
}
CHAIN_SCOPE = "chain:"


def _logs(data_dir: Path) -> dict[str, Log]:
    found: dict[str, Log] = {}
    for directory in run_dirs(data_dir):
        loaded = load_log(directory / EVENTS)
        if not isinstance(loaded, Rejected):
            found[directory.name] = loaded.log
    return found


class FileRuns:
    """The runs of a data volume: a directory with a log each (`run_dirs`)."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir

    def names(self) -> tuple[str, ...]:
        return tuple(d.name for d in run_dirs(self.data_dir))

    def log(self, run: str) -> JsonlEventStore | None:
        """The run's log, only for a run directory of the data volume: the name is looked up
        among them, never joined to a path."""
        if run not in self.names():
            return None
        return JsonlEventStore(self.data_dir / run / EVENTS, run)

    def create(self, run: str) -> JsonlEventStore:
        return JsonlEventStore(self.data_dir / run / EVENTS, run)

    def followed(self) -> str | None:
        logs = _logs(self.data_dir)
        return followed(
            [run_facts(run, logs.get(run, ()), self.running(run)) for run in self.names()]
        )

    def running(self, run: str) -> bool:
        return run_running(self.data_dir / run)

    def experiments(self) -> tuple[ExperimentRun, ...]:
        return experiment_runs(_logs(self.data_dir))


class FileReports:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir

    def _path(self, scope: str, kind: ReportKind, format: ReportFormat) -> Path:
        directory = (
            f"chain-{scope.removeprefix(CHAIN_SCOPE)}" if scope.startswith(CHAIN_SCOPE) else scope
        )
        return self.data_dir / directory / _REPORT_FILES[(kind, format)]

    def put(self, scope: str, kind: ReportKind, format: ReportFormat, body: str) -> None:
        path = self._path(scope, kind, format)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")

    def get(self, scope: str, kind: ReportKind, format: ReportFormat) -> str | None:
        path = self._path(scope, kind, format)
        return path.read_text(encoding="utf-8") if path.is_file() else None


class FileArchives:
    """Archives by digest across the data volume: a read looks in `archives/` and then in
    every run's `trajectories/`, where a run's own `TrajectoryStore` writes them as before; a
    write through this port goes to `archives/`, since an archive names no run."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self._shared = TrajectoryStore(data_dir / "archives")

    def write(self, archive: EpisodeArchive) -> str:
        return self._shared.write(archive)

    def read(self, digest: str) -> EpisodeArchive | None:
        found = self._shared.read(digest)
        if found is not None:
            return found
        for directory in run_dirs(self.data_dir):
            found = TrajectoryStore(directory / "trajectories").read(digest)
            if found is not None:
                return found
        return None


def file_stores(data_dir: Path) -> Stores:
    """The data volume as the record's stores. The trace record is none: on this store the
    gateway's spans are files only the grader reads."""
    runs = FileRuns(data_dir)
    return Stores(
        runs=runs,
        archives=FileArchives(data_dir),
        artefacts=FileArtefactStore(data_dir / "artefacts"),
        traces=NoTraceRecord(),
        reports=FileReports(data_dir),
        recorded=False,
    )
