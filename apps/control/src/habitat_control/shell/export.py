"""An export of the record, and its reader (design note 150 §8).

An export is a directory:

    manifest.json            format 1; the experiment or runs; counts; whether spans are in it
    runs/<run>/events.jsonl  the run's canonical lines
    runs/<run>/spans.jsonl   the run's open spans as OTLP JSON, a line per batch
    runs/<run>/reports/      lab.json, lab.md, verification-map.json where they exist
    baselines/events.jsonl   the baseline log, when a baseline condition's run is exported
    archives/<hex>.json      every archive the runs' grades name
    artefacts/<hex>.json     every artefact the runs' events name

`load_export` reads one, or a single run's directory as the data volume lays it out, into the
in-memory adapters: what `habitat replay` serves and what `habitat import` writes from. Every
log is verified as it is read; a broken chain refuses the whole export (B150.10).
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from habitat_core.episodes import EpisodeArchive
from habitat_core.jsonl import Rejected
from habitat_core.trace_record import spans_of
from pydantic import BaseModel, ConfigDict, ValidationError

from habitat_control.ports import ReportFormat, ReportKind, Stores
from habitat_control.shell.artefacts import StoredArtefact
from habitat_control.shell.memory import (
    MemoryArchives,
    MemoryArtefacts,
    MemoryReports,
    MemoryRuns,
    MemoryTraceRecord,
)
from habitat_control.shell.store import complete_lines, load_log

FORMAT = 1
MANIFEST = "manifest.json"
RUNS = "runs"
EVENTS = "events.jsonl"
SPANS = "spans.jsonl"
REPORTS = "reports"
ARCHIVES = "archives"
ARTEFACTS = "artefacts"
BASELINES = "baselines"
# A report's file in an export, and in a run's directory of the data volume.
REPORT_FILES: tuple[tuple[ReportKind, ReportFormat, str, str], ...] = (
    ("lab", "json", "lab.json", "lab/report.json"),
    ("lab", "md", "lab.md", "lab/report.md"),
    ("verification-map", "json", "verification-map.json", "verification-map.json"),
)


class ExportError(Exception):
    pass


class Counts(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    events: int = 0
    archives: int = 0
    artefacts: int = 0
    spans: int = 0


class Manifest(BaseModel):
    """`manifest.json`: the format, the experiment (when one was exported) and its runs in
    order, counts, and whether the runs' open spans are in the export."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    format: Literal[1] = FORMAT
    experiment: str | None = None
    runs: tuple[str, ...]
    counts: Counts = Counts()
    spans: bool = False


@dataclass(frozen=True)
class Loaded:
    """What `load_export` read: the stores, and the manifest (made up for a run directory)."""

    manifest: Manifest
    stores: Stores


def _hex_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.json")) if directory.is_dir() else []


def _load_archives(directory: Path, into: MemoryArchives) -> int:
    count = 0
    for path in _hex_files(directory):
        try:
            archive = EpisodeArchive.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError as error:
            raise ExportError(f"{path.name}: not an archive") from error
        if into.write(archive) != f"sha256:{path.stem}":
            raise ExportError(f"{path.name}: content does not match its name")
        count += 1
    return count


def _load_artefacts(directory: Path, into: MemoryArtefacts) -> int:
    count = 0
    for path in _hex_files(directory):
        try:
            stored = StoredArtefact.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError as error:
            raise ExportError(f"{path.name}: not an artefact") from error
        if into.put(stored.kind, stored.level, stored.content) != f"sha256:{path.stem}":
            raise ExportError(f"{path.name}: content does not match its name")
        count += 1
    return count


def _load_spans(path: Path, into: MemoryTraceRecord) -> int:
    count = 0
    if not path.is_file():
        return count
    for line in complete_lines(path.read_text(encoding="utf-8")).splitlines():
        try:
            export = json.loads(line)
        except ValueError as error:
            raise ExportError(f"{path}: a line is not JSON") from error
        written, refused = into.write(spans_of(export))
        if refused:
            raise ExportError(f"{path}: holds a sealed span")
        count += written
    return count


def _load_reports(
    directory: Path, run: str, into: MemoryReports, names: Literal["export", "volume"]
) -> None:
    for kind, format_, exported, in_volume in REPORT_FILES:
        path = directory / (exported if names == "export" else in_volume)
        if path.is_file():
            into.put(run, kind, format_, path.read_text(encoding="utf-8"))


def _load_run(directory: Path, runs: MemoryRuns, name: str | None = None) -> tuple[str, int]:
    path = directory / EVENTS
    if not path.is_file():
        raise ExportError(f"{directory}: no {EVENTS}")
    loaded = load_log(path)
    if isinstance(loaded, Rejected):
        raise ExportError(f"{path}: {loaded.problems[0].render()}")
    if not loaded.log:
        raise ExportError(f"{path}: an empty log")
    run = loaded.log[0].run
    if name is not None and run != name:
        raise ExportError(f"{path}: the log is run {run!r}, not {name!r}")
    runs.create(run).extend(loaded.log)
    return run, len(loaded.log)


def _load_format_1(directory: Path) -> Loaded:
    try:
        manifest = Manifest.model_validate_json((directory / MANIFEST).read_text(encoding="utf-8"))
    except ValidationError as error:
        raise ExportError(f"{MANIFEST}: not a manifest of format {FORMAT}") from error
    runs, reports = MemoryRuns(), MemoryReports()
    archives, artefacts = MemoryArchives(), MemoryArtefacts()
    traces = MemoryTraceRecord(runs.session)
    for run in manifest.runs:
        _load_run(directory / RUNS / run, runs, run)
        _load_reports(directory / RUNS / run / REPORTS, run, reports, "export")
    baselines = directory / BASELINES / EVENTS
    if baselines.is_file():
        # The baseline log is no run: it is verified here and stays a file until the
        # scheduler's step moves it (note 150 §8, step 2).
        checked = load_log(baselines)
        if isinstance(checked, Rejected):
            raise ExportError(f"{baselines}: {checked.problems[0].render()}")
    _load_archives(directory / ARCHIVES, archives)
    _load_artefacts(directory / ARTEFACTS, artefacts)
    spans = sum(_load_spans(directory / RUNS / run / SPANS, traces) for run in manifest.runs)
    return Loaded(
        manifest=manifest,
        stores=Stores(
            runs=runs,
            archives=archives,
            artefacts=artefacts,
            traces=traces,
            reports=reports,
            recorded=manifest.spans and spans > 0,
        ),
    )


def _load_run_directory(directory: Path) -> Loaded:
    """A single run's directory as the data volume lays it out: its log, its `trajectories/`,
    the artefacts beside it or beside its parent (note 057), and its reports. No spans."""
    runs, reports = MemoryRuns(), MemoryReports()
    archives, artefacts = MemoryArchives(), MemoryArtefacts()
    run, events = _load_run(directory, runs)
    _load_reports(directory, run, reports, "volume")
    archived = _load_archives(directory / "trajectories", archives)
    shared = next(
        (d for d in (directory / ARTEFACTS, directory.parent / ARTEFACTS) if d.is_dir()), None
    )
    kept = _load_artefacts(shared, artefacts) if shared is not None else 0
    return Loaded(
        manifest=Manifest(
            runs=(run,), counts=Counts(events=events, archives=archived, artefacts=kept)
        ),
        stores=Stores(
            runs=runs,
            archives=archives,
            artefacts=artefacts,
            traces=MemoryTraceRecord(runs.session),
            reports=reports,
            recorded=False,
        ),
    )


def load_export(directory: Path) -> Loaded:
    """An export of format 1, or a single run's directory, as in-memory stores. Raises
    `ExportError` for anything that does not read, hash or chain."""
    if (directory / MANIFEST).is_file():
        return _load_format_1(directory)
    if (directory / EVENTS).is_file():
        return _load_run_directory(directory)
    raise ExportError(f"{directory}: neither an export ({MANIFEST}) nor a run's directory")
