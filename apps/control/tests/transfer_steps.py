"""Step definitions for features/record_transfer.feature (design note 150 §8): export and
import on whatever store holds the record. A test module names its store by defining the
fixture `target` (a `Target`) and importing these steps: the in-memory stores offline, the
Postgres ones under `docker`."""

import filecmp
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest
from habitat_core.artefacts import artifact_id
from habitat_core.canonical import canonical_json
from habitat_core.episodes import EpisodeArchive, archive_digest, archive_json
from habitat_core.events import EpisodeGraded, EpisodeStarted, Log
from habitat_core.record import episode_keys
from habitat_core.trace_record import Span, root_span
from pytest_bdd import given, then, when
from typer.testing import CliRunner, Result

from habitat_control.cli import app
from habitat_control.ports import Stores
from habitat_control.shell.export import ExportError, Manifest, load_export
from habitat_control.shell.memory import MemoryRuns, memory_stores
from habitat_control.shell.store import StoreError
from habitat_control.shell.transfer import (
    Imported,
    Ledgers,
    export_record,
    import_record,
    named_ids,
)

from .port_steps import BASELINE, LOOP, RECORD, T0, recorded_archive, recorded_log, recorded_spans

FIXTURE = Path(__file__).parents[3] / "web" / "tests" / "fixtures" / "workbench" / "experiment"
USAGE = ('{"n": 0, "usd": 0.01}', '{"n": 1, "usd": 0.02}')
ROUND = ('{"job": "a"}', '{"job": "b"}', '{"job": "c"}')
LAB_JSON = '{"experiment": "layers-commerce-workstation"}\n'
LAB_MD = "# Loop 1\n"


@dataclass
class Target:
    """One store an import writes into: `fresh` gives another empty one of the same kind;
    `tamper` changes a stored envelope outside the store; `ledger` reads back what the store
    keeps of a run's meter records and a round's ledger."""

    name: str
    stores: Stores
    ledgers: Ledgers | None = None
    tamper: Callable[[str, int], None] | None = None
    usage: Callable[[str], tuple[str, ...]] | None = None
    round: Callable[[str, str], tuple[str, ...]] | None = None
    derived: Callable[[], None] | None = None


@dataclass
class Ctx:
    source: Path = Path()
    out: Path = Path()
    again: Path = Path()
    error: Exception | None = None
    done: Imported = field(default_factory=Imported)
    before: tuple[int, str] = (-1, "")
    manifest: Manifest | None = None
    result: Result | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(source=tmp_path / "source", out=tmp_path / "out", again=tmp_path / "again")


def _logs() -> dict[str, Log]:
    return {
        log[0].run: log
        for log in (recorded_log("baseline.events.jsonl"), recorded_log("loop-1.events.jsonl"))
    }


def _graded(log: Log) -> EpisodeGraded:
    return next(e.payload for e in log if isinstance(e.payload, EpisodeGraded))


def _archive_for(log: Log) -> tuple[str, str]:
    """An archive under the digest a grade of the log names is not at hand: the recorded
    archive is another episode's. A run's directory holds it under its own digest."""
    archive = recorded_archive()
    return archive_digest(archive), archive_json(archive)


def _artefacts(directory: Path, log: Log) -> list[str]:
    """Artefact files for two of the ids the log names cannot be made (an id is its
    content's); the directory holds two of its own."""
    directory.mkdir(parents=True, exist_ok=True)
    made: list[str] = []
    for kind, content in (("context", "be kind"), ("harness", "max_steps: 8")):
        found = artifact_id(kind, 0, content)
        (directory / f"{found.removeprefix('sha256:')}.json").write_text(
            canonical_json({"kind": kind, "level": 0, "content": content}), encoding="utf-8"
        )
        made.append(found)
    return made


def _volume(root: Path, runs: tuple[str, ...] = (BASELINE, LOOP)) -> None:
    """A data volume as control lays it out: a directory per run with its log, trajectories,
    lab report, meter records and a round's ledger, and the shared artefacts beside them."""
    names = {BASELINE: "baseline.events.jsonl", LOOP: "loop-1.events.jsonl"}
    for run in runs:
        directory = root / run
        (directory / "trajectories").mkdir(parents=True)
        shutil.copy(RECORD / names[run], directory / "events.jsonl")
        digest, body = _archive_for(recorded_log(names[run]))
        (directory / "trajectories" / f"{digest.removeprefix('sha256:')}.json").write_text(body)
        (directory / "lab").mkdir()
        (directory / "lab" / "report.json").write_text(LAB_JSON)
        (directory / "lab" / "report.md").write_text(LAB_MD)
        (directory / "meter").mkdir()
        (directory / "meter" / "records.jsonl").write_text("".join(f"{u}\n" for u in USAGE))
        (directory / "rounds" / "lab-s0-2-prompt").mkdir(parents=True)
        (directory / "rounds" / "lab-s0-2-prompt" / "record.jsonl").write_text(
            "".join(f"{r}\n" for r in ROUND)
        )
    _artefacts(root / "artefacts", recorded_log(names[runs[0]]))


def _span(span: Span, n: int, run: str, episode: str, case: str) -> Span:
    kept = [a for a in span.attributes if isinstance(a, dict) and a.get("key") != "habitat.meter"]
    added = [
        {"key": key, "value": {"stringValue": value}}
        for key, value in (
            ("habitat.run", run),
            ("habitat.episode", episode),
            ("habitat.case", case),
        )
    ]
    return span.model_copy(update={"span_id": f"{n:016x}", "attributes": (*kept, *added)})


def _spans(log: Log) -> list[Span]:
    """Open spans of one episode of the log, as the gateway records them from now on (the
    three attributes), and the episode's root span."""
    key = episode_keys(log)[0]
    run = log[0].run
    calls = [s for s in recorded_spans() if s.name != "habitat.episode"][:6]
    root = root_span(
        run=run, case=key.case, episode=key.episode, agent=key.agent,
        department=key.department, started=T0, ended=T0,
    )  # fmt: skip
    return [*(_span(s, n, run, key.episode, key.case) for n, s in enumerate(calls, 1)), root]


def _filled() -> Stores:
    """In-memory stores holding the two recorded runs, the archives and artefacts made for
    them, a lab report and one episode's spans."""
    stores = memory_stores(_logs())
    assert stores.archives.write(recorded_archive())
    stores.artefacts.put("context", 0, "be kind")
    stores.reports.put(LOOP, "lab", "json", LAB_JSON)
    assert stores.traces.write(_spans(_logs()[LOOP]))[1] == ()
    return stores


def _export(stores: Stores, out: Path, **how: object) -> Manifest:
    return export_record(stores, out, **how).manifest  # type: ignore[arg-type]


def _files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


# B150.10


@given("an export of a run whose second event was changed after it was exported")
def broken_export(ctx: Ctx) -> None:
    _export(_filled(), ctx.source, runs=(LOOP,))
    path = ctx.source / "runs" / LOOP / "events.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    changed = json.loads(lines[1])
    changed["at"] = "2020-01-01T00:00:00Z"
    lines[1] = canonical_json(changed)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@when("it is imported into an empty store")
@when("the run's directory is imported into an empty store")
def imported(ctx: Ctx, target: Target) -> None:
    try:
        ctx.done = import_record(ctx.source, target.stores, target.ledgers)
    except (ExportError, StoreError) as error:
        ctx.error = error


@then("the import refuses it, naming the break")
def break_named(ctx: Ctx) -> None:
    assert isinstance(ctx.error, ExportError)
    assert "events.jsonl" in str(ctx.error)


@then("the store holds no run, no archive and no artefact")
def holds_nothing(target: Target) -> None:
    assert target.stores.runs.names() == ()
    assert target.stores.archives.read(archive_digest(recorded_archive())) is None
    assert target.stores.artefacts.get(artifact_id("context", 0, "be kind")) is None


@given("a store that holds a run with the same name and other events")
def other_events(ctx: Ctx, target: Target) -> None:
    runs = target.stores.runs
    assert hasattr(runs, "create")
    store = cast(Any, runs.create(BASELINE))
    store.extend(recorded_log("baseline.events.jsonl")[:3])
    ctx.before = store.head()


@given("a data volume with that run and a second run")
def volume_two(ctx: Ctx) -> None:
    _volume(ctx.source)


@given("a run's directory in a data volume, with its archive, artefacts, lab report, old meter "
       "records and a round's ledger")  # fmt: skip
def run_directory(ctx: Ctx) -> None:
    _volume(ctx.source.parent / "volume", runs=(LOOP,))
    ctx.source = ctx.source.parent / "volume" / LOOP


@when("the data volume is imported")
@when("the data volume is imported again")
def volume_imported(ctx: Ctx, target: Target) -> None:
    ctx.done = import_record(ctx.source, target.stores, target.ledgers)


@then("the import refuses the first run, saying it is stored with another head")
def refused_head(ctx: Ctx) -> None:
    assert list(ctx.done.refused) == [BASELINE]
    assert "another head" in ctx.done.refused[BASELINE]


@then("the stored run is as it was, with none of the refused run's archives or reports")
def as_it_was(ctx: Ctx, target: Target) -> None:
    held = target.stores.runs.log(BASELINE)
    assert held is not None
    assert held.head() == ctx.before
    assert len(held.read()) == 3
    assert target.stores.reports.get(BASELINE, "lab", "json") is None
    if target.usage is not None:
        assert target.usage(BASELINE) == ()


@then("the second run is imported")
def second_imported(ctx: Ctx, target: Target) -> None:
    assert ctx.done.imported == [LOOP]
    held = target.stores.runs.log(LOOP)
    assert held is not None
    assert held.read() == recorded_log("loop-1.events.jsonl")
    assert target.stores.reports.get(LOOP, "lab", "json") == LAB_JSON


@given("a data volume with a run, imported once")
def imported_once(ctx: Ctx, target: Target) -> None:
    _volume(ctx.source, runs=(LOOP,))
    first = import_record(ctx.source, target.stores, target.ledgers)
    assert first.imported == [LOOP]
    assert not first.refused
    held = target.stores.runs.log(LOOP)
    assert held is not None
    ctx.before = held.head()


@then("the run is skipped and the store is as it was")
def skipped(ctx: Ctx, target: Target) -> None:
    assert (ctx.done.imported, ctx.done.skipped, ctx.done.refused) == ([], [LOOP], {})
    held = target.stores.runs.log(LOOP)
    assert held is not None
    assert held.head() == ctx.before
    held.verify()
    if target.usage is not None:
        assert target.usage(LOOP) == USAGE


# B150.9


@given("a store whose run had its second event changed outside it")
def tampered(target: Target) -> None:
    if target.tamper is None:
        pytest.skip(f"the {target.name} store cannot be changed from outside in a test")
    runs = target.stores.runs
    runs.create(LOOP).extend(recorded_log("loop-1.events.jsonl"))  # type: ignore[attr-defined]
    target.tamper(LOOP, 1)


@when("the run is exported")
def run_exported(ctx: Ctx, target: Target) -> None:
    try:
        _export(target.stores, ctx.out, runs=(LOOP,))
    except (ExportError, StoreError) as error:
        ctx.error = error


@then("the export refuses it, naming the break, and writes no export")
def export_refused(ctx: Ctx) -> None:
    assert isinstance(ctx.error, StoreError)
    assert "seq 1" in str(ctx.error)
    assert not ctx.out.exists() or not any(ctx.out.iterdir())


# B150.31


@then("its log, archive, artefacts and reports are stored and every hash checks")
def stored(ctx: Ctx, target: Target) -> None:
    assert ctx.error is None, ctx.error
    assert (ctx.done.imported, ctx.done.refused) == ([LOOP], {})
    held = target.stores.runs.log(LOOP)
    assert held is not None
    held.verify()
    assert held.read() == recorded_log("loop-1.events.jsonl")
    assert target.stores.reports.get(LOOP, "lab", "json") == LAB_JSON
    assert target.stores.reports.get(LOOP, "lab", "md") == LAB_MD
    if target.usage is not None and target.round is not None:
        assert target.usage(LOOP) == USAGE
        assert target.round(LOOP, "lab-s0-2-prompt") == ROUND
        assert (ctx.done.usage_records, ctx.done.round_records) == (2, 3)


@then("an export of it holds the source's log, archive and artefacts byte for byte")
def export_equals_source(ctx: Ctx, target: Target) -> None:
    # The run's directory names its archive and artefacts by digests of their own (an id is
    # its content's), which the recorded log does not name: they are stored under the ids
    # the import was given, and an export carries what the log names of them.
    log = recorded_log("loop-1.events.jsonl")
    named = set(named_ids(log))
    exported = export_record(target.stores, ctx.out, runs=(LOOP,))
    assert (ctx.out / "runs" / LOOP / "events.jsonl").read_bytes() == (
        ctx.source / "events.jsonl"
    ).read_bytes()
    assert (ctx.out / "runs" / LOOP / "reports" / "lab.json").read_text() == LAB_JSON
    for directory, kept in (("trajectories", "archives"), ("../artefacts", "artefacts")):
        for path in sorted((ctx.source / directory).glob("*.json")):
            if f"sha256:{path.stem}" in named:
                assert (ctx.out / kept / path.name).read_bytes() == path.read_bytes()
    assert exported.manifest.counts.events == len(log)
    assert set(exported.missing_archives) <= named


@given("an export of a baseline condition and a learning loop with their spans")
def full_export(ctx: Ctx) -> None:
    source = _filled()
    _plant(source, _logs())
    manifest = _export(source, ctx.source, experiment=_experiment(source))
    assert manifest.spans
    assert manifest.counts.spans == 7
    assert manifest.counts.archives > 10
    assert manifest.counts.artefacts > 10


def _experiment(stores: Stores) -> str:
    return stores.runs.experiments()[0].experiment


def _plant(stores: Stores, logs: dict[str, Log]) -> None:
    """The archives and artefacts the recorded logs name, from the recorded export of the
    same runs (the workbench fixture, which the repository checkout holds)."""
    assert FIXTURE.is_dir(), "the workbench fixture is in the repository checkout"
    names = {name for log in logs.values() for name in named_ids(log)}
    for path in sorted((FIXTURE / "archives").glob("*.json")):
        if f"sha256:{path.stem}" in names:
            stores.archives.write(EpisodeArchive.model_validate_json(path.read_text("utf-8")))
    for path in sorted((FIXTURE / "artefacts").glob("*.json")):
        if f"sha256:{path.stem}" in names:
            held = json.loads(path.read_text("utf-8"))
            stores.artefacts.put(held["kind"], held["level"], held["content"])


@when("it is imported into an empty store and the experiment is exported from it")
def round_trip(ctx: Ctx, target: Target) -> None:
    ctx.done = import_record(ctx.source, target.stores, target.ledgers)
    ctx.manifest = _export(target.stores, ctx.out, experiment=_experiment(target.stores))


@then("the second export's manifest names the experiment, its runs in order and the same counts")
def same_manifest(ctx: Ctx) -> None:
    first = Manifest.model_validate_json((ctx.source / "manifest.json").read_text())
    assert ctx.manifest is not None
    assert ctx.manifest.runs == (BASELINE, LOOP)
    assert ctx.manifest.experiment == first.experiment
    assert ctx.manifest.counts.events == first.counts.events
    assert ctx.manifest.counts.spans == first.counts.spans == ctx.done.spans


@then("every file of the second export equals the first's, byte for byte")
def same_files(ctx: Ctx) -> None:
    names = _files(ctx.out)
    assert names == _files(ctx.source)
    match, mismatch, errors = filecmp.cmpfiles(
        ctx.source, ctx.out, [n for n in names if n != "manifest.json"], shallow=False
    )
    assert (mismatch, errors) == ([], [])
    assert match


@given("a store with a baseline condition, a learning loop and a run of no experiment")
def three_runs(target: Target) -> None:
    runs = target.stores.runs
    for log in _logs().values():
        runs.create(log[0].run).extend(log)  # type: ignore[attr-defined]
    other = recorded_log("baseline.events.jsonl")[:1]
    renamed = MemoryRuns().create("another-run")
    renamed.append(other[0].payload, other[0].actor, other[0].at)
    runs.create("another-run").extend(renamed.read())  # type: ignore[attr-defined]


@when("the experiment is exported")
def experiment_exported(ctx: Ctx, target: Target) -> None:
    ctx.manifest = _export(target.stores, ctx.out, experiment=_experiment(target.stores))


@then("the export holds the baseline condition's and the loop's runs and not the other")
def experiment_only(ctx: Ctx) -> None:
    assert ctx.manifest is not None
    assert ctx.manifest.runs == (BASELINE, LOOP)
    assert sorted(p.name for p in (ctx.out / "runs").iterdir()) == sorted((BASELINE, LOOP))
    assert load_export(ctx.out).stores.runs.names()


@given("a store with a run that has spans in the trace record")
def run_with_spans(target: Target) -> None:
    log = _logs()[LOOP]
    target.stores.runs.create(LOOP).extend(log)  # type: ignore[attr-defined]
    assert target.stores.traces.write(_spans(log)) == (7, ())


@when("the run is exported without its spans")
def no_spans(ctx: Ctx, target: Target) -> None:
    ctx.manifest = _export(target.stores, ctx.out, runs=(LOOP,), spans=False)


@then("the export holds no span file and its manifest says spans are not in it")
def no_span_file(ctx: Ctx) -> None:
    assert ctx.manifest is not None
    assert not ctx.manifest.spans
    assert ctx.manifest.counts.spans == 0
    assert not list(ctx.out.rglob("spans.jsonl"))


@then("loaded again its trace record is not recorded")
def not_recorded(ctx: Ctx) -> None:
    assert not load_export(ctx.out).stores.recorded


# B150.16


@given("a recorded log whose episodes name no case")
def no_case_fields(ctx: Ctx) -> None:
    log = recorded_log("loop-1.events.jsonl")
    starts = [e.payload for e in log if isinstance(e.payload, EpisodeStarted)]
    assert starts
    assert all(s.case is None for s in starts)
    _volume(ctx.source.parent / "volume", runs=(LOOP,))
    ctx.source = ctx.source.parent / "volume" / LOOP


@then("every episode has a case by the log's rule and a journey's visits share one")
def cases_given(target: Target) -> None:
    held = target.stores.runs.log(LOOP)
    assert held is not None
    keys = episode_keys(held.read())
    journeys = [k for k in keys if k.journey is not None]
    assert journeys
    assert all(k.case.startswith(f"{k.journey}#") for k in journeys)
    assert len({k.case for k in journeys}) < len(journeys)
    assert all(k.case == k.episode for k in keys if k.journey is None)


@then("the derived tables give every episode that case and each journey played one case")
def derived_cases(target: Target) -> None:
    """Only a store that keeps derived tables has them: the Postgres suite gives `derived`."""
    if target.derived is not None:
        target.derived()


# The commands


def habitat(environ: dict[str, str], *arguments: str) -> Result:
    return CliRunner().invoke(app, list(arguments), env=environ)


def _files_environ(ctx: Ctx) -> dict[str, str]:
    return {"HABITAT_STORE": "files", "HABITAT_DATA_DIR": str(ctx.source)}


@given("a data volume with two runs as the file store")
def file_store(ctx: Ctx) -> None:
    _volume(ctx.source)


@when('"habitat export" is run for one of them')
def cli_export(ctx: Ctx) -> None:
    ctx.result = habitat(_files_environ(ctx), "export", "--run", LOOP, "--out", str(ctx.out))


@then("the export loads again with that run's log, byte for byte")
def cli_exported(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == 0, ctx.result.output
    assert load_export(ctx.out).manifest.runs == (LOOP,)
    assert (ctx.out / "runs" / LOOP / "events.jsonl").read_bytes() == (
        RECORD / "loop-1.events.jsonl"
    ).read_bytes()
    assert not load_export(ctx.out).manifest.spans


@when('"habitat db verify" is run')
def cli_verify(ctx: Ctx) -> None:
    ctx.result = habitat(_files_environ(ctx), "db", "verify")


@then("it says 2 runs were verified and none is broken")
def cli_verified(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == 0, ctx.result.output
    assert "verified 2 runs: 0 broken" in ctx.result.output


@when('a line of one log is changed and "habitat db verify" is run again')
def cli_verify_broken(ctx: Ctx) -> None:
    path = ctx.source / LOOP / "events.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].replace('"seed":0', '"seed":7')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ctx.result = habitat(_files_environ(ctx), "db", "verify")


@then("it exits 1, naming the broken run")
def cli_broken(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == 1
    assert LOOP in ctx.result.output
    assert "1 broken" in ctx.result.output


@when('"habitat import" is run with the export')
def cli_import(ctx: Ctx) -> None:
    empty = {"HABITAT_STORE": "files", "HABITAT_DATA_DIR": str(ctx.again)}
    ctx.result = habitat(empty, "import", str(ctx.out))


@then("it exits 1, saying the file store takes no import")
def cli_no_import(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == 1
    assert "takes no import" in ctx.result.output
    assert not ctx.again.exists() or not any(ctx.again.rglob("*.jsonl"))
