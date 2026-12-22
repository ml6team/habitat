"""Step definitions for features/record_database.feature (design note 150 §2 and §3).
`docker`: a throwaway Postgres 17 prepared by db-init (`pg_support`)."""

import json
import shutil
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from habitat_core.events import ClockAdvanced, envelope_json
from habitat_core.record import episode_keys
from habitat_core.trace_record import Span
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.cli import build_stores
from habitat_control.shell.pg import SCHEMA_VERSION, PgEventStore, PgRuns
from habitat_control.shell.store import JsonlEventStore, StoreError

from .pg_support import CONTROL, REPO, Postgres, postgres, record, run_db_init  # noqa: F401
from .port_steps import (
    LOOP,
    RECORD,
    SYSTEM,
    T0,
    queued_start,
    recorded_archive,
    recorded_log,
    recorded_spans,
)
from .transfer_steps import habitat

pytestmark = pytest.mark.docker
scenarios("record_database.feature")

RUN = "run-a"
DERIVED = ("episodes", "cases", "experiment_runs")


@dataclass
class Ctx:
    errors: list[BaseException] = field(default_factory=list[BaseException])
    before: Any = None
    table: str = ""
    environ: dict[str, str] = field(default_factory=dict[str, str])
    data_dir: Path | None = None
    versions: list[tuple[int, str]] = field(default_factory=list[tuple[int, str]])
    output: str = ""
    code: int = 0
    derived: dict[str, list[tuple[Any, ...]]] = field(default_factory=dict[str, Any])
    files: JsonlEventStore | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _fill(found: Postgres, count: int) -> PgEventStore:
    store = PgEventStore(found.database(), RUN)
    first = recorded_log("baseline.events.jsonl")[0]
    store.append(first.payload, SYSTEM, T0)
    for n in range(1, count):
        store.append(ClockAdvanced(minute=n), SYSTEM, T0 + timedelta(minutes=n))
    return store


def _rows(found: Postgres, query: str, *parameters: object) -> list[tuple[Any, ...]]:
    with found.admin() as connection:
        return connection.execute(query, parameters).fetchall()  # type: ignore[arg-type]


# Roles


@when(parsers.parse('control\'s role connects to the database "{database}"'))
def connects(ctx: Ctx, record: Postgres, database: str) -> None:  # noqa: F811
    try:
        record.connect(CONTROL, database).close()
    except psycopg.Error as error:
        ctx.errors.append(error)


@then("the database refuses the connection")
def connection_refused(ctx: Ctx) -> None:
    assert len(ctx.errors) == 1
    assert "permission denied for database" in str(ctx.errors[0])


KEYS = {
    "events": "seq = 1",
    "job_events": "seq = 0",
    "archives": "true",
    "artefacts": "true",
    "spans": "true",
}
COLUMN = {
    "events": "line",
    "job_events": "line",
    "archives": "body",
    "artefacts": "content",
    "spans": "name",
}


@given("a run with its log, an archive, an artefact, a span and a job event in the record")
def filled(record: Postgres) -> None:  # noqa: F811
    stores = record.stores()
    _fill(record, 3)
    stores.archives.write(recorded_archive())
    stores.artefacts.put("context", 0, "be kind")
    assert stores.traces.write(recorded_spans()[:1])[0] == 1
    with record.admin() as connection:
        connection.execute(
            "INSERT INTO record.job_events (seq, at, actor_kind, actor_id, type, job, prev, "
            "hash, line, payload) VALUES (0, now(), 'system', 'control', 'JobSubmitted', 'j1', "
            "'0', 'h', '{}', '{}')"
        )


@when(parsers.parse('control\'s role tries to {change} a row of "{table}"'))
def changes(ctx: Ctx, record: Postgres, change: str, table: str) -> None:  # noqa: F811
    ctx.table = table
    column, key = COLUMN[table], KEYS[table]
    ctx.before = _rows(record, f"SELECT {column} FROM record.{table} WHERE {key}")
    assert ctx.before
    statement = (
        f"UPDATE record.{table} SET {column} = 'changed' WHERE {key}"
        if change == "update"
        else f"DELETE FROM record.{table} WHERE {key}"
    )
    with record.connect() as connection:
        try:
            connection.execute(statement)  # type: ignore[arg-type]
        except psycopg.Error as error:
            ctx.errors.append(error)


@then("the database refuses it for lack of privilege")
def no_privilege(ctx: Ctx) -> None:
    assert len(ctx.errors) == 1
    assert isinstance(ctx.errors[0], psycopg.errors.InsufficientPrivilege)


@then("the row is as it was")
def unchanged(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    column, key = COLUMN[ctx.table], KEYS[ctx.table]
    assert _rows(record, f"SELECT {column} FROM record.{ctx.table} WHERE {key}") == ctx.before


DEFINITIONS = (
    "ALTER TABLE record.events ADD COLUMN extra text",
    "DROP TABLE record.spans",
    "CREATE TABLE record.mine (n integer)",
    "CREATE TABLE public.mine (n integer)",
    "ALTER TABLE record.spans DROP CONSTRAINT no_sealed_span",
    "TRUNCATE record.events",
    "DROP TABLE record.spans_2026_11",
    "CREATE SCHEMA mine",
)


@when(
    parsers.parse(
        'control\'s role tries to add a column to "events", drop "spans", create a table and '
        "drop the sealed constraint"
    )
)
def redefines(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    with record.connect() as connection:
        for statement in DEFINITIONS:
            try:
                connection.execute(statement)  # type: ignore[arg-type]
            except psycopg.Error as error:
                ctx.errors.append(error)


@then("the database refuses each for lack of privilege")
def each_refused(ctx: Ctx) -> None:
    assert len(ctx.errors) == len(DEFINITIONS)
    assert all(isinstance(e, psycopg.errors.InsufficientPrivilege) for e in ctx.errors), ctx.errors


# The sealed constraint

INSERT_SPAN = (
    "INSERT INTO record.spans (trace_id, span_id, name, kind, start_time_unix_nano, "
    "end_time_unix_nano, attributes, resource, scope, started_at, call) VALUES "
    "(%s, %s, 'x', 1, 1, 2, %s::jsonb, '{}', '{}', %s, 'other')"
)


@when(
    "a span that carries the sealed mark is inserted into the table directly, as control and "
    "as the administrator"
)
def sealed_direct(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    for value in ('{"stringValue": "true"}', '{"boolValue": false}'):
        attributes = json.dumps([{"key": "habitat.sealed", "value": json.loads(value)}])
        for role in (CONTROL, "habitat"):
            with record.connect(role) as connection:
                try:
                    connection.execute(INSERT_SPAN, ("a" * 32, "b" * 16, attributes, T0))
                except psycopg.Error as error:
                    ctx.errors.append(error)


@then(parsers.parse('the table refuses both by its constraint "{name}"'))
def by_constraint(ctx: Ctx, name: str) -> None:
    assert len(ctx.errors) == 4
    assert all(isinstance(e, psycopg.errors.CheckViolation) for e in ctx.errors)
    assert all(name in str(e) for e in ctx.errors)


@then("the table holds no span")
def no_span(record: Postgres) -> None:  # noqa: F811
    assert _rows(record, "SELECT count(*) FROM record.spans") == [(0,)]


# B150.7


def _versions(found: Postgres) -> list[tuple[int, str]]:
    return _rows(found, "SELECT version, name FROM record.schema_versions ORDER BY version")


@given("a database whose schema is one version ahead of this control")
def ahead(ctx: Ctx, record: Postgres, tmp_path: Path) -> Any:  # noqa: F811
    ctx.environ = {**record.environ(), "HABITAT_DATA_DIR": str(tmp_path / "data")}
    ctx.data_dir = tmp_path / "data"
    with record.admin() as connection:
        connection.execute(
            "INSERT INTO record.schema_versions (version, name) VALUES (%s, 'later.sql')",
            (SCHEMA_VERSION + 1,),
        )
    yield
    with record.admin() as connection:
        connection.execute(
            "DELETE FROM record.schema_versions WHERE version > %s", (SCHEMA_VERSION,)
        )


@given("a database address nothing listens on")
def nothing_listens(ctx: Ctx, record: Postgres, tmp_path: Path) -> None:  # noqa: F811
    ctx.environ = {
        **record.environ(),
        "HABITAT_DATABASE_URL": f"postgresql://{CONTROL}@127.0.0.1:55439/habitat_night",
        "HABITAT_DATA_DIR": str(tmp_path / "data"),
    }
    ctx.data_dir = tmp_path / "data"


@given("a database with no schema applied")
def no_schema(ctx: Ctx, record: Postgres, tmp_path: Path) -> None:  # noqa: F811
    with record.admin("postgres") as connection:
        connection.execute("DROP DATABASE IF EXISTS habitat_bare")
        connection.execute("CREATE DATABASE habitat_bare")
        connection.execute(f"GRANT CONNECT ON DATABASE habitat_bare TO {CONTROL}")  # type: ignore[arg-type]
    ctx.environ = {**record.environ(), "HABITAT_DATABASE_URL": record.url(database="habitat_bare")}


@when("control builds its stores on the Postgres store")
def builds(ctx: Ctx) -> None:
    try:
        build_stores(ctx.environ)
    except StoreError as error:
        ctx.errors.append(error)


@then("it refuses, naming the version it found and the one it expects")
def names_versions(ctx: Ctx) -> None:
    assert len(ctx.errors) == 1
    text = str(ctx.errors[0])
    found = SCHEMA_VERSION + 1 if "habitat_bare" not in ctx.environ["HABITAT_DATABASE_URL"] else 0
    assert f"version {found}" in text
    assert f"expects {SCHEMA_VERSION}" in text


@then("it refuses, saying the database cannot be reached")
def unreachable(ctx: Ctx) -> None:
    assert len(ctx.errors) == 1
    assert "cannot be reached" in str(ctx.errors[0])


@then("nothing is written to the data directory")
def nothing_on_disk(ctx: Ctx) -> None:
    assert ctx.data_dir is not None
    assert not ctx.data_dir.exists()


# db-init


@then("the schema versions recorded are the files of db/record, in order")
def versions_recorded(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    files = sorted(p.name for p in (REPO / "db" / "record").glob("[0-9][0-9][0-9]_*.sql"))
    ctx.versions = _versions(record)
    assert ctx.versions == [(n, name) for n, name in enumerate(files, start=1)]


@then("the version control expects is the newest file")
def expected_version(ctx: Ctx) -> None:
    assert ctx.versions[-1][0] == SCHEMA_VERSION


@when("db-init runs again")
def init_again(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    done = run_db_init(record)
    ctx.code, ctx.output = done.returncode, done.stdout + done.stderr


@then("it applies nothing and the versions are as they were")
def applied_nothing(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    assert ctx.code == 0, ctx.output
    assert "applied" not in ctx.output
    assert _versions(record) == ctx.versions
    # The roles' passwords still open the record: db-init set them again from the same files.
    record.connect().close()


@when("db-init runs with a file numbered 005 after 003")
def init_out_of_order(ctx: Ctx, record: Postgres, tmp_path: Path) -> None:  # noqa: F811
    ctx.versions = _versions(record)
    copied = tmp_path / "db"
    shutil.copytree(REPO / "db", copied)
    (copied / "record" / "005_later.sql").write_text("CREATE TABLE record.later (n integer);\n")
    done = run_db_init(record, copied)
    ctx.code, ctx.output = done.returncode, done.stdout + done.stderr


@then("it fails, naming the file, and the versions are as they were")
def init_failed(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    assert ctx.code != 0
    assert "005_later.sql is out of order" in ctx.output
    assert _versions(record) == ctx.versions
    assert _rows(record, "SELECT to_regclass('record.later')") == [(None,)]


# Partitions


@then(
    parsers.parse(
        '"spans" has a partition for each month from 2026-01 through 2028-12 and a default one'
    )
)
def partitions(record: Postgres) -> None:  # noqa: F811
    found = {
        str(name): str(bound)
        for name, bound in _rows(
            record,
            "SELECT c.relname, pg_get_expr(c.relpartbound, c.oid) FROM pg_inherits i "
            "JOIN pg_class c ON c.oid = i.inhrelid WHERE i.inhparent = 'record.spans'::regclass",
        )
    }
    months = [f"spans_{year}_{month:02d}" for year in (2026, 2027, 2028) for month in range(1, 13)]
    assert sorted(found) == sorted([*months, "spans_default"])
    assert found["spans_default"] == "DEFAULT"
    assert "2028-12-01" in found["spans_2028_12"]
    assert "2029-01-01" in found["spans_2028_12"]


def _span_at(nanos: int, span_id: str) -> Span:
    return recorded_spans()[0].model_copy(
        update={"span_id": span_id, "start_time_unix_nano": nanos, "end_time_unix_nano": nanos + 5}
    )


def _partition_of(found: Postgres, span_id: str) -> str:
    rows = _rows(
        found, "SELECT tableoid::regclass::text FROM record.spans WHERE span_id = %s", span_id
    )
    return str(rows[0][0])


@then("a span of November 2026 is stored in its month's partition")
def in_month(record: Postgres) -> None:  # noqa: F811
    # 30 Nov 2026 23:59:59 UTC and 1 Dec 2026 00:00:00 UTC: the month's edge is UTC's.
    last, first = 1796083199 * 10**9, 1796083200 * 10**9
    written = record.stores().traces.write(
        [_span_at(last, "00000000000000a1"), _span_at(first, "00000000000000a2")]
    )
    assert written == (2, ())
    assert _partition_of(record, "00000000000000a1") == "record.spans_2026_11"
    assert _partition_of(record, "00000000000000a2") == "record.spans_2026_12"


@then("a span of 2031 is stored in the default partition")
def in_default(record: Postgres) -> None:  # noqa: F811
    assert record.stores().traces.write([_span_at(1930000000 * 10**9, "00000000000000a3")])[0] == 1
    assert _partition_of(record, "00000000000000a3") == "record.spans_default"


# Appends


@given(parsers.parse("a run with {count:d} event in the record"))
@given(parsers.parse("a run with {count:d} events in the record"))
def run_in_record(record: Postgres, count: int) -> None:  # noqa: F811
    _fill(record, count)


@when(
    parsers.parse(
        "{writers:d} writers on connections of their own each append {count:d} events at once"
    )
)
def writers_at_once(ctx: Ctx, record: Postgres, writers: int, count: int) -> None:  # noqa: F811
    def work(writer: int) -> None:
        # Its own `Database`, so its own connection: another process, as far as Postgres knows.
        store = PgEventStore(record.database(), RUN)
        try:
            for n in range(count):
                store.append(ClockAdvanced(minute=writer * 1000 + n), SYSTEM, T0)
        except Exception as error:
            ctx.errors.append(error)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(writers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not ctx.errors, ctx.errors


@then(
    parsers.parse("the log holds {count:d} envelopes in one order, each chained to the one before")
)
def one_order(record: Postgres, count: int) -> None:  # noqa: F811
    store = PgEventStore(record.database(), RUN)
    log = store.read()
    assert len(log) == count
    assert all(e.seq == n and (n == 0 or e.prev == log[n - 1].hash) for n, e in enumerate(log))
    store.verify()


@then("the run's head is its last envelope")
def head_is_last(record: Postgres) -> None:  # noqa: F811
    store = PgEventStore(record.database(), RUN)
    last = store.read()[-1]
    assert store.head() == (last.seq, last.hash)
    assert _rows(record, "SELECT head_seq, head_hash FROM record.runs WHERE run = %s", RUN) == [
        (last.seq, last.hash)
    ]


@when("the administrator changes the hash column of its second row")
def change_hash(record: Postgres) -> None:  # noqa: F811
    with record.admin() as connection:
        connection.execute(
            "UPDATE record.events SET hash = repeat('f', 64) WHERE run = %s AND seq = 1", (RUN,)
        )


@then(parsers.parse("verifying the run names seq {seq:d}"))
def names_seq(record: Postgres, seq: int) -> None:  # noqa: F811
    with pytest.raises(StoreError, match=f"seq {seq} "):
        PgEventStore(record.database(), RUN).verify()


@when("the administrator restores it and moves the head back by one")
def move_head(record: Postgres) -> None:  # noqa: F811
    with record.admin() as connection:
        connection.execute(
            "UPDATE record.events SET hash = (line::jsonb)->>'hash' WHERE run = %s", (RUN,)
        )
        connection.execute(
            "UPDATE record.runs SET head_seq = 1, head_hash = "
            "(SELECT hash FROM record.events WHERE run = %s AND seq = 1) WHERE run = %s",
            (RUN, RUN),
        )


@then("verifying the run says the head is not the log's last row")
def head_named(record: Postgres) -> None:  # noqa: F811
    with pytest.raises(StoreError, match="head is not the log's last row"):
        PgEventStore(record.database(), RUN).verify()


# Derived tables


@given("the recorded logs of a baseline condition and a learning loop appended to the record")
def recorded_in(record: Postgres) -> None:  # noqa: F811
    runs = record.stores().runs
    assert isinstance(runs, PgRuns)
    for name in ("baseline.events.jsonl", "loop-1.events.jsonl"):
        log = recorded_log(name)
        runs.create(log[0].run).extend(log)


def _derived(found: Postgres) -> dict[str, list[tuple[Any, ...]]]:
    return {table: _rows(found, f"SELECT * FROM record.{table} ORDER BY 1, 2") for table in DERIVED}


@then("every episode's case and step are those the log's rule gives")
def cases_by_rule(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    ctx.derived = _derived(record)
    for name in ("baseline.events.jsonl", "loop-1.events.jsonl"):
        log = recorded_log(name)
        keys = episode_keys(log)
        assert keys
        rows = _rows(
            record,
            "SELECT episode, case_id, step, started_seq, session_id, journey FROM record.episodes "
            "WHERE run = %s ORDER BY started_seq",
            log[0].run,
        )
        assert rows == [(k.episode, k.case, k.step, k.seq, k.session, k.journey) for k in keys]


@then("a journey's visits share one case and each case has its steps from 0")
def journeys_share(record: Postgres) -> None:  # noqa: F811
    rows = _rows(
        record,
        "SELECT c.run, c.case_id, c.journey, c.process, c.outcome, "
        "array_agg(e.step ORDER BY e.step) FROM record.cases c JOIN record.episodes e "
        "USING (run, case_id) GROUP BY 1, 2, 3, 4, 5",
    )
    assert rows
    assert any(len(steps) > 1 for *_, steps in rows)
    for _, case, journey, process, outcome, steps in rows:
        assert steps == list(range(len(steps)))
        if journey is not None and process is not None:
            assert case.startswith(f"{journey}#")
            assert outcome in ("right", "wrong", "not_verified")
    # No case is left without an episode, and no episode without its case.
    assert _rows(
        record,
        "SELECT count(*) FROM record.episodes e LEFT JOIN record.cases c USING (run, case_id) "
        "WHERE c.case_id IS NULL",
    ) == [(0,)]


@when("the derived tables are emptied and rebuilt")
def rebuilt(record: Postgres) -> None:  # noqa: F811
    with record.connect() as connection:
        for table in DERIVED:
            connection.execute(f"DELETE FROM record.{table}")  # type: ignore[arg-type]
    assert all(not rows for rows in _derived(record).values())
    runs = record.stores().runs
    assert isinstance(runs, PgRuns)
    assert len(runs.rebuild()) == 2


@then("they equal what the appends wrote")
def equal_derived(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    assert all(ctx.derived[table] for table in DERIVED)
    assert _derived(record) == ctx.derived


# B150.27


@given(
    "a recorded log replayed event by event, with its actors and times, into the file store "
    "and into the Postgres store"
)
def replayed(ctx: Ctx, record: Postgres, tmp_path: Path) -> None:  # noqa: F811
    log = recorded_log("loop-1.events.jsonl")
    run = log[0].run
    ctx.files = JsonlEventStore(tmp_path / run / "events.jsonl", run)
    store = PgEventStore(record.database(), run)
    for envelope in log:
        ctx.files.append(envelope.payload, envelope.actor, envelope.at)
        store.append(envelope.payload, envelope.actor, envelope.at)


@then("the two logs are equal byte for byte, and equal to the recorded lines")
def byte_equal(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    assert ctx.files is not None
    recorded = (RECORD / "loop-1.events.jsonl").read_text(encoding="utf-8")
    on_files = ctx.files.path.read_text(encoding="utf-8")
    store = PgEventStore(record.database(), ctx.files.run)
    on_postgres = "".join(line + "\n" for line in store.lines())
    assert on_files == recorded
    assert on_postgres == on_files
    assert "".join(envelope_json(e) + "\n" for e in store.read()) == on_files
    store.verify()


@then(
    "the Postgres store applies the log's checks: an episode whose task was never queued is refused"
)
def checks_apply(ctx: Ctx, record: Postgres, tmp_path: Path) -> None:  # noqa: F811
    _, start = queued_start()
    odd = start.model_copy(update={"task_id": "never-queued", "episode_id": "odd"})
    store = _fill(record, 2)
    files = JsonlEventStore(tmp_path / RUN / "events.jsonl", RUN)
    for envelope in store.read():
        files.append(envelope.payload, envelope.actor, envelope.at)
    with pytest.raises(StoreError) as on_files:
        files.append(odd, SYSTEM, T0)
    with pytest.raises(StoreError) as on_postgres:
        store.append(odd, SYSTEM, T0)
    assert str(on_postgres.value) == str(on_files.value)
    assert len(store.read()) == 2
    assert store.head()[0] == 1


# B150.26


def _month_start(year: int, month: int) -> datetime:
    return datetime(year, month, 1, tzinfo=UTC)


def _months_to(now: datetime) -> list[tuple[int, int]]:
    """Every month with a partition, up to the one before `now`'s."""
    return [
        (y, m) for y in (2026, 2027, 2028) for m in range(1, 13) if (y, m) < (now.year, now.month)
    ]


def _previous(now: datetime) -> datetime:
    return (now.replace(day=1) - timedelta(days=1)).replace(day=1)


def _partitions(found: Postgres) -> set[str]:
    return {
        str(row[0])
        for row in _rows(
            found,
            "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
            "WHERE i.inhparent = 'record.spans'::regclass",
        )
    }


@pytest.fixture
def whole(record: Postgres) -> Any:  # noqa: F811
    """Puts back, as the administrator, the partitions a retention test dropped."""
    before = _partitions(record)
    yield record
    record.empty()
    with record.admin() as connection:
        for name in sorted(before - _partitions(record)):
            year, month = int(name[6:10]), int(name[11:13])
            upper = _month_start(year + month // 12, month % 12 + 1)
            connection.execute(
                f"CREATE TABLE record.{name} PARTITION OF record.spans "  # type: ignore[arg-type]
                f"FOR VALUES FROM ('{_month_start(year, month).isoformat()}') "
                f"TO ('{upper.isoformat()}')"
            )
    assert _partitions(record) == before


def _nanos(at: datetime) -> int:
    return int(at.timestamp()) * 10**9


@given("spans of January 2026, of last month and of this month in the record")
def three_months(ctx: Ctx, whole: Postgres) -> None:
    now = datetime.now(UTC)
    spans = [
        _span_at(_nanos(_month_start(2026, 1) + timedelta(days=3)), "00000000000000b1"),
        _span_at(_nanos(_previous(now) + timedelta(days=3)), "00000000000000b2"),
        _span_at(_nanos(now.replace(day=1) + timedelta(hours=1)), "00000000000000b3"),
    ]
    assert whole.stores().traces.write(spans) == (3, ())
    ctx.before = _partitions(whole)
    ctx.environ = whole.environ()


@given(parsers.parse("a workspace whose telemetry sets record.keep_days to {days:d}"))
def keeps(ctx: Ctx, tmp_path: Path, days: int) -> None:
    (tmp_path / "telemetry.yaml").write_text(
        f"version: 0\npipelines: {{trace_store: true}}\nrecord: {{keep_days: {days}}}\n"
    )
    ctx.data_dir = tmp_path


@given("a workspace whose telemetry sets no keep_days")
def keeps_all(ctx: Ctx, tmp_path: Path) -> None:
    (tmp_path / "telemetry.yaml").write_text("version: 0\npipelines: {trace_store: true}\n")
    ctx.data_dir = tmp_path


@when('"habitat db retain" is run for the workspace')
def retain(ctx: Ctx) -> None:
    done = habitat(ctx.environ, "db", "retain", "--workspace", str(ctx.data_dir))
    ctx.code, ctx.output = done.exit_code, done.output
    assert ctx.code == 0, ctx.output


def _span_ids(found: Postgres) -> set[str]:
    return {str(row[0]) for row in _rows(found, "SELECT span_id FROM record.spans")}


@then(
    parsers.parse(
        "every month that ended more than {days:d} days ago is dropped, January 2026's spans "
        "with it"
    )
)
def months_dropped(ctx: Ctx, record: Postgres, days: int) -> None:  # noqa: F811
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=days)
    expected = {
        f"spans_{y}_{m:02d}"
        for y, m in _months_to(now)
        if _month_start(y + m // 12, m % 12 + 1) <= cutoff
    }
    assert "spans_2026_01" in expected
    assert ctx.before - _partitions(record) == expected
    assert "00000000000000b1" not in _span_ids(record)
    assert f"dropped {len(expected)} months" in ctx.output


@then("the spans of last month and of this month are still in the record")
def recent_kept(record: Postgres) -> None:  # noqa: F811
    assert _span_ids(record) == {"00000000000000b2", "00000000000000b3"}


@then("a span of a dropped month that arrives later is still stored, in the default partition")
def late_span(record: Postgres) -> None:  # noqa: F811
    late = _span_at(_nanos(_month_start(2026, 1) + timedelta(days=9)), "00000000000000b4")
    assert record.stores().traces.write([late]) == (1, ())
    assert _partition_of(record, "00000000000000b4") == "record.spans_default"


@then("no partition is dropped and every span is still in the record")
def nothing_dropped(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    assert _partitions(record) == ctx.before
    assert len(_span_ids(record)) == 3
    assert "nothing is removed" in ctx.output


# The commands on the Postgres store


@given("a data volume with two runs")
def data_volume(ctx: Ctx, record: Postgres, tmp_path: Path) -> None:  # noqa: F811
    for name in ("baseline.events.jsonl", "loop-1.events.jsonl"):
        log = recorded_log(name)
        (tmp_path / "volume" / log[0].run).mkdir(parents=True)
        shutil.copy(RECORD / name, tmp_path / "volume" / log[0].run / "events.jsonl")
    ctx.data_dir = tmp_path / "volume"
    ctx.environ = record.environ()


@when('"habitat import" is run with the data volume on the Postgres store')
def cli_import(ctx: Ctx) -> None:
    done = habitat(ctx.environ, "import", str(ctx.data_dir))
    ctx.code, ctx.output = done.exit_code, done.output


@then('both runs are in the record and "habitat db verify" finds nothing')
def cli_both(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    assert ctx.code == 0, ctx.output
    assert "imported 2 runs" in ctx.output
    assert len(record.stores().runs.names()) == 2
    done = habitat(ctx.environ, "db", "verify")
    assert done.exit_code == 0, done.output
    assert "verified 2 runs: 0 broken" in done.output


@when('the administrator changes a row and "habitat db verify" is run again')
def cli_tamper(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    with record.admin() as connection:
        connection.execute(
            "UPDATE record.events SET line = replace(line, %s, %s) WHERE run = %s AND seq = 1",
            ('"seed":0', '"seed":7', LOOP),
        )
    done = habitat(ctx.environ, "db", "verify")
    ctx.code, ctx.output = done.exit_code, done.output


@then("it exits 1, naming the broken run")
def cli_names_broken(ctx: Ctx) -> None:
    assert ctx.code == 1
    assert f"{LOOP}: seq 1" in ctx.output
    assert "1 broken" in ctx.output


@when('the derived tables are emptied and "habitat db rebuild" is run')
def cli_rebuild(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    ctx.derived = _derived(record)
    with record.connect() as connection:
        for table in DERIVED:
            connection.execute(f"DELETE FROM record.{table}")  # type: ignore[arg-type]
    done = habitat(ctx.environ, "db", "rebuild")
    ctx.code, ctx.output = done.exit_code, done.output


@then("the derived tables hold the runs' episodes again")
def cli_rebuilt(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    assert ctx.code == 0, ctx.output
    assert "rebuilt the derived tables of 2 runs" in ctx.output
    assert _derived(record) == ctx.derived
    assert ctx.derived["episodes"]
