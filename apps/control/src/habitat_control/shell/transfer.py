"""Export and import of the record (design note 150 §8), whatever store holds it.

`export_record` writes an export of format 1 (the layout is `shell/export.py`'s) from the
record's ports; `import_record` reads an export, a run's directory or a whole data volume with
`load_export`, which verifies every log's chain before anything is written, and writes it
through the adapters. A run already stored with the same head is skipped; with another head it
is refused and nothing of it is written (B150.10).
"""

import json
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, cast

from habitat_core.canonical import canonical_json
from habitat_core.episodes import archive_json
from habitat_core.events import Envelope, EpisodeGraded, Log, envelope_json
from habitat_core.trace_record import spans_of

from habitat_control.ports import EventStore, RecordUnavailable, ReportFormat, Stores
from habitat_control.shell.export import (
    ARCHIVES,
    ARTEFACTS,
    BASELINES,
    EVENTS,
    MANIFEST,
    REPORT_FILES,
    REPORTS,
    RUNS,
    SPANS,
    Counts,
    ExportError,
    Manifest,
    load_export,
)
from habitat_control.shell.files import CHAIN_SCOPE
from habitat_control.shell.store import StoreError, complete_lines, run_dirs

_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
TRAJECTORIES = "trajectories"
# A run's directory in the data volume: the meter's old records and a round's ledger.
USAGE_RECORDS = Path("meter") / "records.jsonl"
ROUNDS = "rounds"
ROUND_RECORD = "record.jsonl"
CHAIN_DIR = "chain-"
CHAIN_REPORTS: tuple[tuple[ReportFormat, str], ...] = (("json", "report.json"), ("md", "report.md"))


class Ledgers(Protocol):
    """Where a store keeps what a run's directory holds beside its log (the Postgres store's
    `PgLedgers`); a store without one does not take them."""

    def put_usage(self, run: str, lines: Sequence[str]) -> int: ...
    def put_round(self, run: str, round_id: str, lines: Sequence[str]) -> int: ...


class _Extendable(Protocol):
    def extend(self, envelopes: Sequence[Envelope]) -> None: ...


class _Creating(Protocol):
    def create(self, run: str) -> _Extendable: ...


def _hex(found: str) -> str:
    return found.removeprefix("sha256:")


def log_lines(store: EventStore) -> tuple[str, ...]:
    """A log's canonical lines: the stored ones where the store keeps lines (Postgres), else
    each envelope's canonical JSON, which is what the file store wrote."""
    stored = getattr(store, "lines", None)
    if callable(stored):
        return tuple(cast(Iterable[str], stored()))
    return tuple(envelope_json(envelope) for envelope in store.read())


def graded_archives(log: Log) -> tuple[str, ...]:
    """The archives a log's grades name, each once, in order."""
    found = dict.fromkeys(e.payload.trajectory for e in log if isinstance(e.payload, EpisodeGraded))
    return tuple(d for d in found if _ID.match(d))


def _ids(value: object) -> Iterator[str]:
    if isinstance(value, str):
        if _ID.match(value):
            yield value
    elif isinstance(value, list):
        for item in cast(list[object], value):
            yield from _ids(item)
    elif isinstance(value, dict):
        for item in cast(dict[str, object], value).values():
            yield from _ids(item)


def named_ids(log: Log) -> tuple[str, ...]:
    """Every content id a log's events name, each once, in order: its artefacts, and its
    archives among them."""
    found: dict[str, None] = {}
    for envelope in log:
        for name in _ids(envelope.payload.model_dump(mode="json")):
            found.setdefault(name)
    return tuple(found)


# Export


@dataclass(frozen=True)
class Exported:
    manifest: Manifest
    # Archives the logs name and the store does not hold: an export says what it lacks.
    missing_archives: tuple[str, ...] = ()


def experiment_runs(stores: Stores, experiment: str) -> tuple[str, ...]:
    """An experiment's runs in order: its baseline condition, every loop, then the rest, so a
    loop's start finds the cases it cites."""
    return tuple(row.run for row in stores.runs.experiments() if row.experiment == experiment)


def export_record(
    stores: Stores,
    out: Path,
    *,
    runs: Sequence[str] = (),
    experiment: str | None = None,
    spans: bool = True,
    baselines: Path | None = None,
) -> Exported:
    """Write an export of the runs, or of the experiment's runs, into the new or empty
    directory `out`. Every log is verified first: a broken chain refuses the export and
    nothing is written (B150.9). `baselines`: the data volume's baseline log, copied when a
    baseline condition's run is exported and the file exists."""
    names = tuple(runs) or (experiment_runs(stores, experiment) if experiment else ())
    if not names:
        what = f"experiment {experiment!r} has no run" if experiment else "no run was named"
        raise ExportError(f"nothing to export: {what}")
    if out.exists() and any(out.iterdir()):
        raise ExportError(f"{out} is not empty")
    logs: dict[str, tuple[Log, tuple[str, ...]]] = {}
    for run in names:
        store = stores.runs.log(run)
        if store is None:
            raise ExportError(f"no run {run!r} in the store")
        store.verify()
        lines = log_lines(store)
        logs[run] = (store.read(), lines)
        if not lines:
            raise ExportError(f"{run}: an empty log")
    span_lines: dict[str, list[str]] = {}
    if spans:
        try:
            span_lines = {run: list(stores.traces.export(run)) for run in names}
        except RecordUnavailable:
            span_lines = {}
    events = archived = kept = span_count = 0
    missing: list[str] = []
    for run in names:
        lines = logs[run][1]
        directory = out / RUNS / run
        directory.mkdir(parents=True, exist_ok=True)
        (directory / EVENTS).write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        events += len(lines)
        found = [line for line in span_lines.get(run, []) if line]
        if found:
            (directory / SPANS).write_text("".join(f"{line}\n" for line in found), "utf-8")
            span_count += sum(len(list(spans_of(json.loads(line)))) for line in found)
        for kind, format_, exported, _ in REPORT_FILES:
            body = stores.reports.get(run, kind, format_)
            if body is not None:
                (directory / REPORTS).mkdir(exist_ok=True)
                (directory / REPORTS / exported).write_text(body, encoding="utf-8")
    wanted_archives = dict.fromkeys(d for run in names for d in graded_archives(logs[run][0]))
    for digest in wanted_archives:
        archive = stores.archives.read(digest)
        if archive is None:
            missing.append(digest)
            continue
        (out / ARCHIVES).mkdir(exist_ok=True)
        (out / ARCHIVES / f"{_hex(digest)}.json").write_text(archive_json(archive), "utf-8")
        archived += 1
    wanted = dict.fromkeys(i for run in names for i in named_ids(logs[run][0]))
    for artefact in wanted:
        if artefact in wanted_archives:
            continue
        stored = stores.artefacts.get(artefact)
        if stored is None:
            continue
        (out / ARTEFACTS).mkdir(exist_ok=True)
        (out / ARTEFACTS / f"{_hex(artefact)}.json").write_text(
            canonical_json(stored.model_dump(mode="json")), encoding="utf-8"
        )
        kept += 1
    if baselines is not None and baselines.is_file():
        (out / BASELINES).mkdir(exist_ok=True)
        (out / BASELINES / EVENTS).write_text(
            complete_lines(baselines.read_text(encoding="utf-8")), encoding="utf-8"
        )
    manifest = Manifest(
        experiment=experiment if not runs else None,
        runs=names,
        counts=Counts(events=events, archives=archived, artefacts=kept, spans=span_count),
        spans=span_count > 0,
    )
    (out / MANIFEST).write_text(
        json.dumps(manifest.model_dump(mode="json"), indent=2) + "\n", encoding="utf-8"
    )
    return Exported(manifest=manifest, missing_archives=tuple(missing))


# Import


@dataclass
class Imported:
    """What an import did, run by run, and what it wrote."""

    imported: list[str] = field(default_factory=list[str])
    skipped: list[str] = field(default_factory=list[str])
    refused: dict[str, str] = field(default_factory=dict[str, str])
    events: int = 0
    archives: int = 0
    artefacts: int = 0
    reports: int = 0
    spans: int = 0
    usage_records: int = 0
    round_records: int = 0

    def add(self, other: "Imported") -> None:
        self.imported += other.imported
        self.skipped += other.skipped
        self.refused.update(other.refused)
        for name in (
            "events", "archives", "artefacts", "reports", "spans", "usage_records",
            "round_records",
        ):  # fmt: skip
            setattr(self, name, getattr(self, name) + getattr(other, name))


def is_data_volume(directory: Path) -> bool:
    """A directory of runs, as control's data volume lays them out: neither an export nor a
    run's own directory."""
    return (
        directory.is_dir()
        and not (directory / MANIFEST).is_file()
        and not (directory / EVENTS).is_file()
        and bool(run_dirs(directory))
    )


def _lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    text = complete_lines(path.read_text(encoding="utf-8"))
    return [line for line in text.splitlines() if line.strip()]


def _import_one(source: Path, stores: Stores, ledgers: Ledgers | None) -> Imported:
    """One export or one run's directory."""
    loaded = load_export(source)
    is_export = (source / MANIFEST).is_file()
    done = Imported()
    creating = cast(_Creating | None, stores.runs if hasattr(stores.runs, "create") else None)
    if creating is None:
        raise StoreError("this store takes no import: its runs cannot be created from outside")
    logs: dict[str, Log] = {}
    for run in loaded.manifest.runs:
        found = loaded.stores.runs.log(run)
        assert found is not None
        log = found.read()
        held = stores.runs.log(run)
        head = held.head() if held is not None else None
        if head is not None and head[0] >= 0:
            if head == (log[-1].seq, log[-1].hash):
                done.skipped.append(run)
                logs[run] = log
            else:
                done.refused[run] = (
                    f"{run} is already stored with another head (seq {head[0]}): "
                    "nothing of it was written"
                )
            continue
        made = creating.create(run)
        if not hasattr(made, "extend"):
            raise StoreError(
                "this store takes no import: it has no way to add envelopes made elsewhere "
                "(the file store is its own data directory; import into the Postgres store)"
            )
        made.extend(log)
        done.imported.append(run)
        done.events += len(log)
        logs[run] = log
    for run, log in logs.items():
        for digest in graded_archives(log):
            archive = loaded.stores.archives.read(digest)
            if archive is not None and stores.archives.write(archive) == digest:
                done.archives += 1
        for artefact in named_ids(log):
            stored = loaded.stores.artefacts.get(artefact)
            if stored is not None:
                stores.artefacts.put(stored.kind, stored.level, stored.content)
                done.artefacts += 1
        if run in done.skipped:
            continue
        for kind, format_, _, _ in REPORT_FILES:
            body = loaded.stores.reports.get(run, kind, format_)
            # A report is written once: one the store already holds is left as it is.
            if body is not None and stores.reports.get(run, kind, format_) is None:
                stores.reports.put(run, kind, format_, body)
                done.reports += 1
        directory = source / RUNS / run if is_export else source
        if is_export and loaded.manifest.spans:
            for line in _lines(directory / SPANS):
                written, refused = stores.traces.write(spans_of(json.loads(line)))
                if refused:
                    raise ExportError(f"{directory / SPANS}: holds a span the record refuses")
                done.spans += written
        if ledgers is not None and not is_export:
            done.usage_records += ledgers.put_usage(run, _lines(directory / USAGE_RECORDS))
            rounds = directory / ROUNDS
            for record in sorted(rounds.glob(f"*/{ROUND_RECORD}")) if rounds.is_dir() else []:
                done.round_records += ledgers.put_round(run, record.parent.name, _lines(record))
    return done


def _import_chains(volume: Path, stores: Stores) -> int:
    """A data volume's chain reports (`chain-<experiment>/report.json`)."""
    count = 0
    for directory in sorted(volume.glob(f"{CHAIN_DIR}*")):
        scope = f"{CHAIN_SCOPE}{directory.name.removeprefix(CHAIN_DIR)}"
        for format_, name in CHAIN_REPORTS:
            path = directory / name
            if path.is_file() and stores.reports.get(scope, "chain", format_) is None:
                stores.reports.put(scope, "chain", format_, path.read_text(encoding="utf-8"))
                count += 1
    return count


def import_record(source: Path, stores: Stores, ledgers: Ledgers | None = None) -> Imported:
    """Import an export, a run's directory, or every run of a data volume. Raises
    `ExportError` for a source that does not read, hash or chain: nothing of that export or
    run is written. A run stored with another head is named in `refused`; the others are
    imported."""
    if not is_data_volume(source):
        return _import_one(source, stores, ledgers)
    done = Imported()
    for directory in reversed(run_dirs(source)):
        try:
            done.add(_import_one(directory, stores, ledgers))
        except ExportError as error:
            done.refused[directory.name] = str(error)
    done.reports += _import_chains(source, stores)
    return done
