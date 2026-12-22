"""Design note 159 §2a: a database per environment (B159.20 to B159.22, B159.28)."""

import secrets
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.cli import build_stores
from habitat_control.shell.store import StoreError

from .pg_support import (  # noqa: F401
    CONTROL,
    INIT,
    NAME,
    PG_IMAGE,
    REPO,
    WORKSPACE,
    Postgres,
    docker,
    postgres,
    record,
    run_db_init,
)

pytestmark = pytest.mark.docker
scenarios("environment_databases.feature")

KINDS = ("control", "reader", "measurer", "tracker", "grader", "intake")
LEGACY = "habitat-night-pg-legacy"
LEGACY_PORT = 55433


@dataclass
class Ctx:
    errors: list[Exception] = field(default_factory=list[Exception])
    answered: list[str] = field(default_factory=list[str])
    done: subprocess.CompletedProcess[str] | None = None
    environ: dict[str, str] = field(default_factory=dict[str, str])
    before: list[tuple[object, ...]] = field(default_factory=list[tuple[object, ...]])
    legacy: Postgres | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _try(ctx: Ctx, found: Postgres, role: str, database: str, statement: str, label: str) -> None:
    try:
        with found.connect(role, database) as connection:
            connection.execute(statement)  # type: ignore[arg-type]
        ctx.answered.append(label)
    except psycopg.Error as error:
        ctx.errors.append(error)


def _versions(found: Postgres) -> list[tuple[object, ...]]:
    rows: list[tuple[object, ...]] = []
    for database in ("habitat_night", "habitat_other"):
        with found.admin(database) as connection:
            rows += connection.execute(
                "SELECT version, name, applied_at FROM record.schema_versions ORDER BY 1"
            ).fetchall()
            rows += connection.execute("SELECT * FROM harness.scope").fetchall()
    return rows


@given(parsers.parse('db-init has prepared the environments "night" and "other"'))
def two(record: Postgres) -> None:  # noqa: F811
    done = run_db_init(record, environments="night other")
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]


@when('each role of "night" connects to the record and the sealed database of "other"')
def crosses(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    for kind in KINDS:
        for database in ("habitat_other", "habitat_other_sealed"):
            _try(ctx, record, f"habitat_night_{kind}", database, "SELECT 1", f"{kind} {database}")


@then("the database refuses every connection")
def all_refused(ctx: Ctx) -> None:
    assert ctx.answered == []
    assert len(ctx.errors) == len(KINDS) * 2  # every role, at each of the two databases
    assert all("permission denied for database" in str(e) for e in ctx.errors)


@when(
    'the reader of "night" selects from an analysis view, from a record table and from a '
    "harness table, and inserts an interaction"
)
def reader(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    role = "habitat_night_reader"
    _try(ctx, record, role, "habitat_night", "SELECT count(*) FROM analysis.cases", "analysis")
    _try(ctx, record, role, "habitat_night", "SELECT count(*) FROM record.events", "record")
    _try(ctx, record, role, "habitat_night", "SELECT count(*) FROM harness.partitions", "harness")
    _try(
        ctx, record, role, "habitat_night",
        "SELECT count(*) FROM analysis_held_out.cases", "held out",
    )  # fmt: skip
    _try(
        ctx, record, role, "habitat_night",
        "INSERT INTO harness.memory (bank, entry, version, about, content, written_by, written_at)"
        " VALUES ('agent', 'e', 1, '{}', 'c', 'reader', now())", "insert",
    )  # fmt: skip


@then("only the analysis view answers")
def only_analysis(ctx: Ctx) -> None:
    assert ctx.answered == ["analysis"]
    assert len(ctx.errors) == 4
    assert all("permission denied" in str(e) for e in ctx.errors)


@when('the measurer of "night" inserts a partition')
def measurer_writes(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    _try(
        ctx, record, "habitat_night_measurer", "habitat_night",
        "INSERT INTO harness.partitions (subject_kind, subject, department, part, assigned_seq)"
        " VALUES ('task', 't', 'd', 'learning', 0)", "measurer insert",
    )  # fmt: skip


@when(
    "control, the tracker and the measurer each try to update and delete in "
    '"harness.interactions" and "harness.memory"'
)
def immutable(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    for kind in ("control", "tracker", "measurer"):
        for table, column in (("harness.interactions", "content"), ("harness.memory", "content")):
            role = f"habitat_night_{kind}"
            _try(ctx, record, role, "habitat_night", f"UPDATE {table} SET {column} = 'x'", "u")
            _try(ctx, record, role, "habitat_night", f"DELETE FROM {table}", "d")


@then("the database refuses each for lack of privilege")
def each_refused(ctx: Ctx) -> None:
    assert ctx.answered == []
    assert len(ctx.errors) == 13
    assert all("permission denied" in str(e) for e in ctx.errors)


@when(parsers.parse('db-init is run for the environments "{environments}"'))
def runs(ctx: Ctx, record: Postgres, environments: str) -> None:  # noqa: F811
    ctx.before = _versions(record) if "Bad" not in environments else []
    ctx.done = run_db_init(record, environments=environments)


@then(parsers.parse('it stops, naming "{name}"'))
def stops(ctx: Ctx, name: str) -> None:
    assert ctx.done is not None
    assert ctx.done.returncode != 0
    assert name in ctx.done.stderr
    assert "no valid database name" in ctx.done.stderr


@then("no database of that environment exists")
def none_made(record: Postgres) -> None:  # noqa: F811
    with record.admin("postgres") as connection:
        found = connection.execute(
            "SELECT datname FROM pg_database WHERE datname ILIKE 'habitat_bad%'"
        ).fetchall()
    assert found == []


@when(parsers.parse('db-init is run for the environment "night" of the workspace "{workspace}"'))
def other_workspace(ctx: Ctx, record: Postgres, workspace: str) -> None:  # noqa: F811
    ctx.done = run_db_init(record, workspace=workspace)


@then("it stops, naming the scope the database holds")
def names_scope(ctx: Ctx) -> None:
    assert ctx.done is not None
    assert ctx.done.returncode != 0
    assert f"habitat_night holds the scope '{WORKSPACE} night'" in ctx.done.stderr


@given(parsers.parse('control is told it serves the environment "{environment}"'))
def serves(ctx: Ctx, record: Postgres, tmp_path: Path, environment: str) -> None:  # noqa: F811
    ctx.environ = {
        **record.environ(),
        "HABITAT_ENVIRONMENT": environment,
        "HABITAT_DATA_DIR": str(tmp_path / "data"),
        # A password file of its own, so this address is checked afresh.
        "HABITAT_DATABASE_PASSWORD_FILE": str(_copy(record, tmp_path)),
    }


def _copy(found: Postgres, tmp_path: Path) -> Path:
    target = tmp_path / "control-db-password"
    target.write_text(found.password("control-db-password") + "\n", encoding="utf-8")
    return target


@given("control is told no environment")
def serves_none(ctx: Ctx, record: Postgres, tmp_path: Path) -> None:  # noqa: F811
    ctx.environ = {k: v for k, v in record.environ().items() if k != "HABITAT_ENVIRONMENT"} | {
        "HABITAT_DATABASE_PASSWORD_FILE": str(_copy(record, tmp_path))
    }


@when("control builds its stores on the Postgres store")
def builds(ctx: Ctx) -> None:
    try:
        build_stores(ctx.environ)
    except StoreError as error:
        ctx.errors.append(error)


@then("it refuses, naming the scope the database holds and the one it serves")
def refuses_scope(ctx: Ctx) -> None:
    assert len(ctx.errors) == 1
    said = str(ctx.errors[0])
    assert f"the scope {WORKSPACE}, night" in said
    assert f"serves {WORKSPACE}, other-one" in said


@then("it refuses, naming the two settings it needs")
def refuses_unset(ctx: Ctx) -> None:
    assert len(ctx.errors) == 1
    said = str(ctx.errors[0])
    assert "HABITAT_WORKSPACE_NAME" in said
    assert "HABITAT_ENVIRONMENT" in said


@then('"other" has a record database and a sealed database, six roles and its scope row')
def other_made(record: Postgres) -> None:  # noqa: F811
    with record.admin("postgres") as connection:
        databases = {
            r[0]
            for r in connection.execute(
                "SELECT datname FROM pg_database WHERE datname LIKE 'habitat_other%'"
            ).fetchall()
        }
        roles = {
            r[0]
            for r in connection.execute(
                "SELECT rolname FROM pg_roles WHERE rolname LIKE 'habitat_other_%' AND rolcanlogin"
            ).fetchall()
        }
    assert databases == {"habitat_other", "habitat_other_sealed"}
    assert roles == {f"habitat_other_{kind}" for kind in KINDS}
    with record.admin("habitat_other") as connection:
        assert connection.execute(
            "SELECT workspace, environment FROM harness.scope"
        ).fetchall() == [(WORKSPACE, "other")]
    with record.connect("habitat_other_control", "habitat_other") as connection:
        assert connection.execute("SELECT count(*) FROM record.runs").fetchone() == (0,)


@then("it applies nothing and changes nothing")
def unchanged(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    assert ctx.done is not None
    assert ctx.done.returncode == 0, ctx.done.stderr[-1500:]
    assert "applied" not in ctx.done.stdout
    assert _versions(record) == ctx.before


@pytest.fixture
def legacy_server() -> Iterator[Postgres]:
    """A second throwaway server, as a stack of before note 159 left it: one database
    `habitat` with the record's first three schema files and the login role `habitat_control`."""
    workdir = Path(tempfile.mkdtemp(prefix="habitat-night-legacy-"))
    directory = workdir / "secrets"
    directory.mkdir()
    names = (
        "postgres", "control-db", "reader-db", "measurer-db", "tracker-db", "grader-db",
        "gateway-db", "intake-db",
    )  # fmt: skip
    for name in names:
        (directory / f"{name}-password").write_text(secrets.token_hex(24) + "\n", encoding="utf-8")
    found = Postgres(directory, LEGACY_PORT)
    docker("rm", "-f", "-v", LEGACY, check=False)
    try:
        docker(
            "run", "-d", "--name", LEGACY, "-p", f"127.0.0.1:{LEGACY_PORT}:5432",
            "-e", "POSTGRES_USER=habitat", "-e", "POSTGRES_DB=habitat",
            "-e", f"POSTGRES_PASSWORD={found.password('postgres-password')}",
            "--tmpfs", "/var/lib/postgresql/data", PG_IMAGE,
        )  # fmt: skip
        yield found
    finally:
        docker("rm", "-f", "-v", LEGACY, INIT, check=False)
        shutil.rmtree(workdir, ignore_errors=True)


def _legacy_init(found: Postgres) -> subprocess.CompletedProcess[str]:
    docker("rm", "-f", INIT, check=False)
    docker(
        "create", "--name", INIT, "--network", f"container:{LEGACY}", "-e", "PGHOST=127.0.0.1",
        "-e", "HABITAT_ENVIRONMENTS=first", "-e", f"HABITAT_WORKSPACE_NAME={WORKSPACE}",
        "--entrypoint", "/db/init.sh", PG_IMAGE,
    )  # fmt: skip
    try:
        docker("cp", str(REPO / "db"), f"{INIT}:/db")
        docker("cp", str(found.secrets), f"{INIT}:/run/secrets")
        return docker("start", "-a", INIT, check=False)
    finally:
        docker("rm", "-f", INIT, check=False)


@given('a server with a database "habitat" that holds a run, and its role "habitat_control"')
def legacy(ctx: Ctx, legacy_server: Postgres) -> None:
    import time

    deadline = time.monotonic() + 60
    while True:
        try:
            with legacy_server.admin("habitat") as connection:
                connection.execute("SELECT 1")
            break
        except psycopg.OperationalError:
            assert time.monotonic() < deadline
            time.sleep(0.5)
    password = legacy_server.password("control-db-password")
    with legacy_server.admin("habitat") as connection:
        connection.execute(f"CREATE ROLE habitat_control LOGIN PASSWORD '{password}'")  # type: ignore[arg-type]
        connection.execute("CREATE SCHEMA record")
        connection.execute(
            "CREATE TABLE record.schema_versions (version integer PRIMARY KEY, name text NOT NULL,"
            " applied_at timestamptz NOT NULL DEFAULT now())"
        )
        for number, name in enumerate(sorted((REPO / "db" / "record").glob("00[123]_*.sql")), 1):
            connection.execute(name.read_text(encoding="utf-8"))  # type: ignore[arg-type]
            connection.execute(
                "INSERT INTO record.schema_versions (version, name) VALUES (%s, %s)",
                (number, name.name),
            )
        connection.execute("INSERT INTO record.runs (run) VALUES ('a-run')")
    ctx.legacy = legacy_server


@when('db-init is run on it for the environment "first"')
def legacy_init(ctx: Ctx) -> None:
    assert ctx.legacy is not None
    ctx.done = _legacy_init(ctx.legacy)
    assert ctx.done.returncode == 0, ctx.done.stdout[-1500:] + ctx.done.stderr[-1500:]


@then('the database is "habitat_first", it holds the run and the scope of "first"')
def legacy_renamed(ctx: Ctx) -> None:
    assert ctx.legacy is not None
    with ctx.legacy.admin("postgres") as connection:
        names = {r[0] for r in connection.execute("SELECT datname FROM pg_database").fetchall()}
    assert "habitat_first" in names
    assert "habitat" not in names
    with ctx.legacy.admin("habitat_first") as connection:
        assert connection.execute("SELECT run FROM record.runs").fetchall() == [("a-run",)]
        assert connection.execute("SELECT environment FROM harness.scope").fetchall() == [
            ("first",)
        ]


@then('the role "habitat_control" can no longer log in and "habitat_first_control" reads the run')
def legacy_roles(ctx: Ctx) -> None:
    assert ctx.legacy is not None
    url = f"postgresql://habitat_control@127.0.0.1:{LEGACY_PORT}/habitat_first"
    with pytest.raises(psycopg.OperationalError):
        psycopg.connect(url, password=ctx.legacy.password("control-db-password"), connect_timeout=5)
    with ctx.legacy.connect("habitat_first_control", "habitat_first") as connection:
        assert connection.execute("SELECT run FROM record.runs").fetchall() == [("a-run",)]
