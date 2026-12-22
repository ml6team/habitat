"""The record's stores on the command line (design note 150 §8): `habitat import`,
`habitat export`, `habitat spans replay`, `habitat db verify`, `habitat db rebuild` and
`habitat db retain`.

Every command works on the store `HABITAT_STORE` names (`cli.build_stores`): the data
directory, or the database at `HABITAT_DATABASE_URL`. `register` adds them to the `habitat`
app; `cli` calls it once.
"""

import os
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, cast

import typer
import yaml

from habitat_control.shell.export import ExportError
from habitat_control.shell.store import StoreError

if TYPE_CHECKING:
    from collections.abc import Iterator

    import httpx

    from habitat_control.ports import Stores
    from habitat_control.shell.transfer import Ledgers

TELEMETRY = "telemetry.yaml"

db_app = typer.Typer(help="The record's database: verify, rebuild, retain.", no_args_is_help=True)
spans_app = typer.Typer(help="The trace record's spans.", no_args_is_help=True)


def _stores() -> "Stores":
    from habitat_control.cli import build_stores

    try:
        return build_stores(os.environ)
    except StoreError as error:
        typer.echo(f"refused: {error}", err=True)
        raise typer.Exit(code=1) from error


def _on_postgres(environ: Mapping[str, str]) -> bool:
    from habitat_control.shell.stores import on_postgres

    return on_postgres(environ)


def _ledgers() -> "Ledgers | None":
    """Where the meter's old records and a round's ledger go: the Postgres store's tables."""
    if not _on_postgres(os.environ):
        return None
    from habitat_control.shell.pg import PgLedgers, database_of

    return PgLedgers(database_of(os.environ))


def _data_dir() -> Path | None:
    found = os.environ.get("HABITAT_DATA_DIR")
    return Path(found) if found else None


def import_(
    sources: Annotated[
        list[Path],
        typer.Argument(help="An export, a run's directory, or a data volume of runs."),
    ],
) -> None:
    """Import exports or run directories into the store (design note 150 §8). Every log's
    chain is verified before anything is written; a run already stored with the same head is
    skipped, with another head refused."""
    from habitat_control.shell.transfer import Imported, import_record

    stores, ledgers = _stores(), _ledgers()
    total = Imported()
    failed = False
    for source in sources:
        try:
            total.add(import_record(source, stores, ledgers))
        except (ExportError, StoreError) as error:
            typer.echo(f"refused: {source}: {error}", err=True)
            failed = True
    for run, reason in total.refused.items():
        typer.echo(f"refused: {run}: {reason}", err=True)
    typer.echo(
        f"imported {len(total.imported)} runs ({total.events} events), skipped "
        f"{len(total.skipped)} already stored, refused {len(total.refused)}; "
        f"{total.archives} archives, {total.artefacts} artefacts, {total.reports} reports, "
        f"{total.spans} spans, {total.usage_records} meter records, "
        f"{total.round_records} round records"
    )
    if failed or total.refused:
        raise typer.Exit(code=1)


def export(
    out: Annotated[Path, typer.Option(help="A new or empty directory for the export.")],
    run: Annotated[list[str] | None, typer.Option(help="A run to export; repeatable.")] = None,
    experiment: Annotated[
        str | None,
        typer.Option(help="An experiment: its baseline condition and every loop."),
    ] = None,
    no_spans: Annotated[
        bool, typer.Option("--no-spans", help="Leave the runs' open spans out.")
    ] = False,
) -> None:
    """Export runs or an experiment as a directory of format 1 (design note 150 §8)."""
    from habitat_control.shell.stores import baselines_log
    from habitat_control.shell.transfer import export_record

    if bool(run) == bool(experiment):
        typer.echo("name --run (one or more) or --experiment, not both", err=True)
        raise typer.Exit(code=2)
    data_dir = _data_dir()
    try:
        done = export_record(
            _stores(),
            out,
            runs=tuple(run or ()),
            experiment=experiment,
            spans=not no_spans,
            baselines=baselines_log(data_dir) if data_dir else None,
        )
    except (ExportError, StoreError) as error:
        typer.echo(f"refused: {error}", err=True)
        raise typer.Exit(code=1) from error
    counts = done.manifest.counts
    typer.echo(
        f"exported {len(done.manifest.runs)} runs to {out}: {counts.events} events, "
        f"{counts.archives} archives, {counts.artefacts} artefacts, {counts.spans} spans"
    )
    if done.missing_archives:
        typer.echo(f"{len(done.missing_archives)} archives the logs name are not in the store")


@db_app.command("verify")
def db_verify() -> None:
    """Verify every run's log: every hash, the chain and the head (B150.9)."""
    stores = _stores()
    names = stores.runs.names()
    broken = 0
    for name in names:
        log = stores.runs.log(name)
        if log is None:
            continue
        try:
            log.verify()
        except StoreError as error:
            broken += 1
            typer.echo(f"broken: {error}", err=True)
    typer.echo(f"verified {len(names)} runs: {broken} broken")
    if broken:
        raise typer.Exit(code=1)


@db_app.command("rebuild")
def db_rebuild() -> None:
    """Derive the record's derived tables again from the logs (B150.30). Postgres only: the
    file store keeps none."""
    if not _on_postgres(os.environ):
        typer.echo("the file store keeps no derived tables: nothing to rebuild")
        return
    from habitat_control.shell.pg import PgRuns, database_of

    try:
        names = PgRuns(database_of(os.environ)).rebuild()
    except StoreError as error:
        typer.echo(f"refused: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"rebuilt the derived tables of {len(names)} runs")


def keep_days(workspace: Path) -> int | None:
    """`record.keep_days` of the workspace's `telemetry.yaml`: how long open spans are kept,
    or None when the workspace sets none."""
    path = workspace / TELEMETRY
    if not path.is_file():
        return None
    data: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    record = cast(dict[str, Any], data).get("record") if isinstance(data, dict) else None
    found = cast(dict[str, Any], record).get("keep_days") if isinstance(record, dict) else None
    if found is None:
        return None
    if not isinstance(found, int) or isinstance(found, bool) or found < 1:
        raise ValueError(f"{path}: record.keep_days is a number of days, 1 or more")
    return found


@db_app.command("retain")
def db_retain(
    workspace: Annotated[
        Path, typer.Option(help="The workspace whose telemetry.yaml sets record.keep_days.")
    ] = Path("examples/commerce-demo"),
    days: Annotated[
        int | None, typer.Option("--keep-days", min=1, help="Instead of the workspace's.")
    ] = None,
) -> None:
    """Drop whole months of spans older than `record.keep_days` (B150.26). With no
    `keep_days`, nothing is removed."""
    try:
        found = days if days is not None else keep_days(workspace)
    except ValueError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    if found is None:
        typer.echo("no record.keep_days: nothing is removed")
        return
    if not _on_postgres(os.environ):
        typer.echo("the file store keeps no trace record: nothing to remove")
        return
    from habitat_control.shell.pg import PgTraceRecord, database_of

    try:
        dropped = PgTraceRecord(database_of(os.environ)).retain(
            datetime.now(UTC) - timedelta(days=found)
        )
    except StoreError as error:
        typer.echo(f"refused: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(
        f"keep_days {found}: dropped {len(dropped)} months"
        + (f" ({', '.join(dropped)})" if dropped else "")
    )


def register(app: typer.Typer) -> None:
    """Add the stores' commands to the `habitat` app."""
    app.command("import")(import_)
    app.command("export")(export)
    app.add_typer(db_app, name="db")
    app.add_typer(spans_app, name="spans")


# How a replay waits for a collector that is busy or not up yet.
REPLAY_TRIES = 8
REPLAY_WAIT_S = 2.0
TRACES_PATH = "/v1/traces"


def _replay_lines(sources: list[Path], run: str | None) -> "Iterator[tuple[str, str]]":
    """Each OTLP JSON line to send, with where it came from: the span files' lines in order,
    or the trace record's spans of one run."""
    from habitat_control.shell.store import complete_lines

    for source in sources:
        text = complete_lines(source.read_text(encoding="utf-8"))
        for number, line in enumerate(text.splitlines(), start=1):
            if line.strip():
                yield f"{source}:{number}", line
    if run is not None:
        for number, line in enumerate(_stores().traces.export(run), start=1):
            yield f"{run}:{number}", line


def _post(client: "httpx.Client", url: str, line: str, where: str) -> None:
    import httpx

    problem = "not tried"
    for attempt in range(REPLAY_TRIES):
        try:
            response = client.post(
                url, content=line.encode(), headers={"content-type": "application/json"}
            )
        except httpx.HTTPError as error:
            problem = str(error) or type(error).__name__
        else:
            if response.status_code < 300:
                return
            problem = f"{response.status_code} {response.text[:200]}"
            if response.status_code not in (429, 502, 503, 504):
                raise StoreError(f"{where}: the collector refused the batch: {problem}")
        time.sleep(REPLAY_WAIT_S * (attempt + 1))
    raise StoreError(f"{where}: the collector did not take the batch: {problem}")


@spans_app.command("replay")
def spans_replay(
    sources: Annotated[
        list[Path] | None,
        typer.Argument(help="Span files of the trace store: OTLP JSON, an export a line."),
    ] = None,
    to: Annotated[
        str, typer.Option(help="The OTLP over HTTP address of a collector, as http://host:4318.")
    ] = "http://127.0.0.1:4319",
    run: Annotated[
        str | None,
        typer.Option(help="Replay the trace record's spans of this run, to fill another sink."),
    ] = None,
) -> None:
    """Send recorded spans again through a collector (design note 150 §8 and §10): span files
    into the record (`collector/replay.yaml`, so they pass the same sealed filter as live
    spans), or a run's spans from the record to a sink's pipeline. Never to control's ingest
    directly: the collector's filter is the first wall."""
    import json

    import httpx
    from habitat_core.trace_record import spans_of

    address = to.rstrip("/")
    if "/ingest" in address:
        typer.echo("a replay goes through a collector, never to the ingest directly", err=True)
        raise typer.Exit(code=2)
    if not sources and run is None:
        typer.echo("name span files, or --run for a run of the trace record", err=True)
        raise typer.Exit(code=2)
    missing = [str(source) for source in sources or [] if not source.is_file()]
    if missing:
        typer.echo(f"no such span file: {', '.join(missing)}", err=True)
        raise typer.Exit(code=2)
    url = address if address.endswith(TRACES_PATH) else f"{address}{TRACES_PATH}"
    batches = spans = skipped = 0
    try:
        with httpx.Client(timeout=60) as client:
            for where, line in _replay_lines(list(sources or []), run):
                try:
                    count = len(list(spans_of(json.loads(line))))
                except ValueError:
                    skipped += 1
                    continue
                if not count:
                    continue
                _post(client, url, line, where)
                batches += 1
                spans += count
    except StoreError as error:
        typer.echo(f"stopped after {batches} batches ({spans} spans): {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(
        f"replayed {spans} spans in {batches} batches to {url}"
        + (f"; skipped {skipped} lines that are not JSON" if skipped else "")
    )
