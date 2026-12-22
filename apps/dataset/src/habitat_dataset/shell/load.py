"""The loader and the index's writer (design note 159 §2, B159.31 and B159.37; note 163 §5 and
§8).

`load_spec` writes a load spec as a run: its staged sources run through their adapters, the
items checked, the report made and the rows derived with ids minted from the load's key. The
load is listed in `intake.loads`: `loading`, then `complete` and superseding the spec's earlier
load, or `failed`, and the analysis views read only complete loads nothing supersedes. Each new
case is drawn into a partition and a case loaded before keeps its own.

`load` is the shortcut of B159.37: an export's directory staged under its name and loaded
through the shipped `langfuse` adapter, with its organisation document as the settings.

The index is the tracker's to write: `write_interactions` appends rows through the
tracker's address, and leaves a row already indexed alone.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import astuple, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import psycopg
from habitat_core import adapter_rules
from habitat_core.adapter_rules import RECORDS
from psycopg.types.json import Jsonb

from habitat_dataset.core.adapters import groups, matches
from habitat_dataset.core.derive import Ids, Loaded, Settings, SpanRow, Verdict, assigned, derive
from habitat_dataset.core.index import Interaction
from habitat_dataset.core.interchange import Checked, checked
from habitat_dataset.core.loads import LoadSpec, SourceRef, load_key, run_of
from habitat_dataset.core.report import Group, Report, report
from habitat_dataset.shell.adapters import Adapter, InProcess, Runner, shipped
from habitat_dataset.shell.db import Database, Refusal
from habitat_dataset.shell.stage import stage, staged

Connection = psycopg.Connection[tuple[Any, ...]]
RESOURCE = {"attributes": [{"key": "service.name", "value": {"stringValue": "export"}}]}
SCOPE = {"name": "habitat.dataset.load"}
INTERNAL = 1  # OpenTelemetry's SpanKind
ERROR = 2  # OpenTelemetry's StatusCode
ORGANISATION = "organisation.json"


@dataclass(frozen=True)
class Written:
    cases: int
    steps: int
    spans: int
    partitions: int
    interactions: int | None  # none when no tracker's address was given
    run: str = ""
    key: str = ""  # the load's key, which the stored ids are minted from (note 163 §8)


@dataclass(frozen=True)
class Adapted:
    """A load's work before anything is written: its run, its rows and its report."""

    run: str
    key: str
    loaded: Loaded
    report: Report
    items: tuple[Mapping[str, Any], ...] = ()


def _span(row: SpanRow) -> tuple[Any, ...]:
    return (
        row.trace_id,
        row.span_id,
        row.parent_span_id,
        row.name,
        INTERNAL,
        row.start_ns,
        row.end_ns,
        ERROR if row.failed else 0,
        row.status_message,
        Jsonb(list(row.attributes)),
        Jsonb(list(row.events)),
        Jsonb(RESOURCE),
        Jsonb(SCOPE),
        row.started_at,
        row.run,
        row.episode,
        row.case_id,
        row.role,
        row.call,
        row.model,
        row.tool,
        row.failed,
        row.input_tokens,
        row.cached_input_tokens,
        row.output_tokens,
        row.reasoning_tokens,
    )


def _many(connection: Connection, statement: str, rows: Sequence[Sequence[Any]]) -> int:
    added = 0
    with connection.cursor() as cursor:
        for row in rows:
            cursor.execute(statement, row)  # pyright: ignore[reportArgumentType]
            added += max(cursor.rowcount, 0)
    return added


def partitioned(connection: Connection, cases: Sequence[str]) -> set[str]:
    """The cases that have a partition already: they keep it (B163.20)."""
    rows = connection.execute(
        "SELECT DISTINCT subject FROM harness.partitions "
        "WHERE subject_kind = 'case' AND subject = ANY(%s)",
        (list(cases),),
    ).fetchall()
    return {str(row[0]) for row in rows}


def write_loaded(connection: Connection, loaded: Loaded, parts: Mapping[str, str]) -> Written:
    """The derived rows, in the caller's transaction. A row already there is left as it is."""
    ends = [c.closed_at for c in loaded.cases]
    starts = [c.opened_at for c in loaded.cases]
    connection.execute(
        "INSERT INTO record.runs (run, started_at, last_at) VALUES (%s, %s, %s) "
        "ON CONFLICT (run) DO UPDATE SET started_at = EXCLUDED.started_at, "
        "last_at = EXCLUDED.last_at WHERE record.runs.started_at IS NULL",
        (loaded.run, min(starts, default=None), max(ends, default=None)),
    )
    cases = _many(
        connection,
        "INSERT INTO record.cases (run, case_id, process, title, opened_seq, opened_at, "
        "closed_at, outcome) VALUES (%s, %s, %s, %s, 0, %s, %s, %s) ON CONFLICT DO NOTHING",
        [astuple(c) for c in loaded.cases],
    )
    steps = _many(
        connection,
        "INSERT INTO record.episodes (run, episode, case_id, step, agent, department, task, "
        "split, started_seq, started_at, ended_at, outcome) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, 'export', 0, %s, %s, %s) ON CONFLICT DO NOTHING",
        [astuple(s) for s in loaded.steps],
    )
    spans = _many(
        connection,
        "INSERT INTO record.spans (trace_id, span_id, parent_span_id, name, kind, "
        "start_time_unix_nano, end_time_unix_nano, status_code, status_message, attributes, "
        "events, resource, scope, started_at, run, episode, case_id, role, call, model, tool, "
        "failed, input_tokens, cached_input_tokens, output_tokens, reasoning_tokens) VALUES "
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
        "%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        [_span(s) for s in loaded.spans],
    )
    partitions = _many(
        connection,
        "INSERT INTO harness.partitions (subject_kind, subject, department, part, assigned_seq) "
        "VALUES ('case', %s, '', %s, 0) ON CONFLICT DO NOTHING",
        sorted(parts.items()),
    )
    return Written(cases, steps, spans, partitions, None)


def write_interactions(connection: Connection, rows: Sequence[Interaction]) -> int:
    """B159.31: the rows appended to the index; a row already indexed (the same run, case,
    episode and ordinal) is left alone. Returns how many were added."""
    return _many(
        connection,
        "INSERT INTO harness.interactions (trace_id, span_id, run, case_id, episode, step, "
        "turn, ordinal, experiment, experiment_run, loop, department, process, agent, kind, "
        "speaker, tool, failed, at, content) VALUES "
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (run, case_id, episode, ordinal) DO NOTHING",
        [astuple(r) for r in rows],
    )


def adapted(
    spec: LoadSpec,
    sources: Mapping[str, tuple[str, Mapping[str, Sequence[Mapping[str, Any]]]]],
    adapters: Mapping[str, Adapter],
    runner: Runner,
    most: int | None = None,
) -> Adapted:
    """A load's sources run through their adapters, checked, reported and derived, with
    nothing written. `sources` maps each source's name to its digest and its records per
    file, as staging keeps them. `most` takes each source's first groups alone (a try). An
    adapter whose source breaks the import or size rule runs on nothing (B163.1)."""
    source_digests = {name: digest for name, (digest, _) in sources.items()}
    adapter_digests = {a.id: a.digest for a in adapters.values()}
    key = load_key(spec, source_digests, adapter_digests)
    run = run_of(spec, key)
    every_group: list[Group] = []
    answers: list[Mapping[str, Any]] = []
    raw_items: list[tuple[str, Mapping[str, Any]]] = []
    violation: Mapping[str, Any] | None = None
    keys: dict[str, str] = {}
    refused = [
        dict(problem)
        for reference in spec.sources
        for problem in adapter_rules.source_check(adapters[reference.adapter_id].source)
    ]
    for reference in spec.sources if not refused else ():
        adapter = adapters[reference.adapter_id]
        _, files = sources[reference.source]
        found = groups(adapter.manifest, files)[:most]
        keys.update({s.name: s.key for s in adapter.manifest.streams if s.key})
        # A group over the records limit is never sent: it ends the load (B163.13).
        within = [g for g in found if len(g.pointers()) <= RECORDS]
        over = [over_limit(g.key, "records") for g in found if len(g.pointers()) > RECORDS]
        answered: Mapping[str, Any] = (
            runner.run(adapter, within) if within else {"violation": None, "answers": []}
        )
        violation = violation or cast(Mapping[str, Any] | None, answered.get("violation"))
        every_group.extend(found)
        for answer in [*cast(list[Mapping[str, Any]], answered["answers"]), *over]:
            answers.append(answer)
            for item in cast(list[Mapping[str, Any]], answer.get("items") or []):
                raw_items.append((f"{adapter.id} {adapter.digest}", item))
    items = checked_with_adapters(raw_items)
    loaded = derive(
        items.items,
        spec.settings,
        run,
        Ids(key),
        provenance={"habitat.load": f"{spec.load} {key}"},
    )
    found_report = report(
        every_group, answers, items, loaded, source=refused, sandbox=violation, keys=keys
    )
    return Adapted(run, key, loaded, found_report, tuple(item for _, item in raw_items))


def over_limit(key: str, limit: str) -> dict[str, Any]:
    """The answer for a group stopped at a limit: no items."""
    return {
        "key": key, "items": None, "reads": {}, "digests": [], "refused": None,
        "error": None, "limit": limit, "deterministic": None,
    }  # fmt: skip


def checked_with_adapters(raw: Sequence[tuple[str, Mapping[str, Any]]]) -> Checked:
    """The items checked, each carrying the adapter that made it (`habitat.adapter`)."""
    by_adapter: dict[str, list[Mapping[str, Any]]] = {}
    for adapter, item in raw:
        by_adapter.setdefault(adapter, []).append(item)
    parts = [checked(items, adapter) for adapter, items in by_adapter.items()]
    return Checked(
        tuple(i for p in parts for i in p.items), tuple(p for c in parts for p in c.problems)
    )


@dataclass(frozen=True)
class Loading:
    """What became of a load: its run and key, its state, its report, what it wrote, and why
    it failed."""

    run: str
    key: str
    state: str  # complete | failed
    report: Mapping[str, Any]
    written: Written
    reason: str | None = None
    again: bool = False  # the key was loaded before: nothing was done


def failed_checks(found: Report) -> list[str]:
    return [name for name, problems in found.checks.items() if problems]


def _reason(found: Report) -> str:
    """Why a report stops a load: its failed checks, with the groups they name."""
    parts: list[str] = []
    for name in failed_checks(found):
        groups_named = sorted({p.group for p in found.checks[name] if p.group})
        named = f" (groups {', '.join(groups_named[:5])})" if groups_named else ""
        parts.append(f"{name}{named}")
    return "the report did not pass: " + "; ".join(parts)


def load_spec(
    spec: LoadSpec,
    control: Database,
    tracker: Database | None,
    adapters: Mapping[str, Adapter],
    runner: Runner,
    now: datetime,
) -> Loading:
    """A load spec written as a run (§8). Its sources are read from the intake; a key loaded
    before adds nothing (B163.18). The load is `loading` until its rows are written, then
    `complete`, superseding the spec's earlier load in the same transaction (B163.19); its
    new cases are drawn and the others keep their partitions (B163.20). A report that does
    not pass, or a write that fails, ends it `failed`, and the views read none of it."""
    missing = [r.adapter_id for r in spec.sources if r.adapter_id not in adapters]
    if missing:
        raise Refusal(f"no adapter {', '.join(missing)} for the load {spec.load}")
    try:
        with control.connect() as connection, connection.transaction():
            sources = {r.source: staged(connection, r.source) for r in spec.sources}
    except psycopg.Error as error:
        raise Refusal(f"the sources were not read: {' '.join(str(error).split())}") from error
    found = adapted(spec, sources, adapters, runner)
    summary = found.report.as_json()
    nothing = Written(0, 0, 0, 0, 0 if tracker is not None else None, found.run, found.key)
    try:
        with control.connect() as connection, connection.transaction():
            row = connection.execute(
                "SELECT state, reason, report FROM intake.loads WHERE key = %s", (found.key,)
            ).fetchone()
            if row is None:
                # The run's times are the export's, set when its rows are written.
                connection.execute(
                    "INSERT INTO record.runs (run) VALUES (%s) ON CONFLICT DO NOTHING",
                    (found.run,),
                )
                connection.execute(
                    "INSERT INTO intake.loads (run, load, key, state, spec, started_at) "
                    "VALUES (%s, %s, %s, 'loading', %s::jsonb, %s)",
                    (found.run, spec.load, found.key, json.dumps(_spec_json(spec)), now),
                )
    except psycopg.Error as error:
        raise Refusal(f"the load was not started: {' '.join(str(error).split())}") from error
    if row is not None:
        state, reason, report_found = str(row[0]), row[1], row[2]
        return Loading(found.run, found.key, state, report_found or summary, nothing, reason, True)
    if not found.report.passed:
        reason = _reason(found.report)
        _end(control, found, "failed", summary, reason, now)
        return Loading(found.run, found.key, "failed", summary, nothing, reason)
    try:
        with control.connect() as connection, connection.transaction():
            cases = [c.case_id for c in found.loaded.cases]
            known = partitioned(connection, cases)
            parts = assigned([c for c in cases if c not in known], spec.seed, spec.held_out)
            written = write_loaded(connection, found.loaded, parts)
            connection.execute(
                "UPDATE intake.loads SET superseded_by = %s WHERE load = %s AND run <> %s "
                "AND state = 'complete' AND superseded_by IS NULL",
                (found.run, spec.load, found.run),
            )
            connection.execute(
                "UPDATE intake.loads SET state = 'complete', report = %s::jsonb, ended_at = %s "
                "WHERE run = %s",
                (json.dumps(summary), now, found.run),
            )
    except psycopg.Error as error:
        reason = f"the rows were not written: {' '.join(str(error).split())}"
        _end(control, found, "failed", summary, reason, now)
        return Loading(found.run, found.key, "failed", summary, nothing, reason)
    indexed = None
    if tracker is not None:
        try:
            with tracker.connect() as connection, connection.transaction():
                indexed = write_interactions(connection, found.loaded.interactions)
        except psycopg.Error as error:
            raise Refusal(
                f"the load is complete, its index was not written: {' '.join(str(error).split())}"
            ) from error
    return Loading(
        found.run,
        found.key,
        "complete",
        summary,
        Written(
            written.cases, written.steps, written.spans, written.partitions, indexed,
            found.run, found.key,
        ),
    )  # fmt: skip


def _end(
    control: Database,
    found: Adapted,
    state: str,
    summary: Mapping[str, Any],
    reason: str,
    now: datetime,
) -> None:
    try:
        with control.connect() as connection, connection.transaction():
            connection.execute(
                "UPDATE intake.loads SET state = %s, report = %s::jsonb, reason = %s, "
                "ended_at = %s WHERE run = %s",
                (state, json.dumps(summary), reason, now, found.run),
            )
    except psycopg.Error as error:
        raise Refusal(f"the load could not be ended: {' '.join(str(error).split())}") from error


def _spec_json(spec: LoadSpec) -> dict[str, Any]:
    return {
        "load": spec.load,
        "sources": [{"source": s.source, "adapter": s.adapter_id} for s in spec.sources],
        **spec.settings_json(),
    }


def _settings(directory: Path, verdict: str | None) -> Settings:
    declared: dict[str, Any] = {}
    file = directory / ORGANISATION
    if file.exists():
        declared = cast(dict[str, Any], json.loads(file.read_text(encoding="utf-8")))
    departments = {str(k): str(v) for k, v in dict(declared.get("departments") or {}).items()}
    named = verdict or declared.get("verdict")
    return Settings(departments=departments, verdict=Verdict(str(named)) if named else None)


def load(
    directory: Path,
    control: Database,
    tracker: Database | None = None,
    seed: int = 0,
    held_out: float = 0.5,
    verdict: str | None = None,
    now: datetime | None = None,
) -> Written:
    """B159.37, a shortcut since note 163: an export's directory staged under its name and
    loaded through the shipped `langfuse` adapter, its organisation document as the settings,
    into the database at control's address; its new cases drawn into learning and held out
    by the seed; its interactions indexed when the tracker's address is given."""
    if not 0 <= held_out < 1:
        raise Refusal("the held-out share is at least 0 and below 1")
    adapter = shipped("langfuse")
    name = directory.name.lower()
    files = {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
        and any(
            matches(s, path.relative_to(directory).as_posix()) for s in adapter.manifest.streams
        )
    }
    if not files:
        raise Refusal(f"no observations in {directory.name}: observations*.jsonl was expected")
    at = now or datetime.now(UTC)
    stage(name, files, control, "habitat-dataset load", at)
    spec = LoadSpec(
        name,
        (SourceRef(name, "langfuse", adapter.manifest.version),),
        _settings(directory, verdict),
        held_out,
        seed,
    )
    done = load_spec(spec, control, tracker, {adapter.id: adapter}, InProcess(), at)
    if done.state != "complete":
        raise Refusal(f"{done.run} failed: {done.reason}")
    return done.written
