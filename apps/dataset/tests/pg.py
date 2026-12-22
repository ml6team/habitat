"""A throwaway Postgres for the `docker` tests (design note 159 §2a): the stack's pinned
image in a container with a random name on a free port, its data in memory, removed when the
session ends. It holds two environments' databases, each with its own four roles and the
schema files of `db/record/` applied with the roles' names as psql variables, as db-init
applies them. Nothing here reaches the running stack's database.
"""

import secrets
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest

from habitat_dataset.shell.db import Database, Limits

REPO = Path(__file__).resolve().parents[3]
PG_IMAGE = "postgres:17@sha256:2d2b8998d31037bf721cfdf764d76ba74171b4fab3431b7f72c27c56ddbdf9e3"
ADMIN = "habitat"
ROLES = ("control", "reader", "measurer", "tracker", "intake")
LAB = "habitat_lab"
EXPORT = "habitat_export"
RECORD = ("events", "experiment_runs", "episodes", "cases", "archives", "spans", "runs")
HARNESS = ("partitions", "interactions", "experiment_runs", "moves", "memory", "records")
INTAKE = ("loads", "reports", "adapters", "records", "sources")


def docker(*args: str, text: str | None = None, check: bool = True) -> str:
    done = subprocess.run(
        ["docker", *args], capture_output=True, text=True, input=text, check=False
    )
    if check and done.returncode != 0:
        pytest.fail(
            f"docker {' '.join(args[:3])} failed: {done.stdout[-800:]}{done.stderr[-1500:]}"
        )
    return done.stdout


@dataclass(frozen=True)
class Environment:
    """One environment's database on the throwaway server, and how each role reaches it."""

    name: str
    port: int
    password: str

    def role(self, role: str) -> str:
        return ADMIN if role == "admin" else f"{self.name}_{role}"

    def url(self, role: str) -> str:
        return f"postgresql://{self.role(role)}@127.0.0.1:{self.port}/{self.name}"

    def connect(self, role: str = "admin") -> psycopg.Connection[tuple[Any, ...]]:
        return psycopg.connect(
            self.url(role), password=self.password, autocommit=True, connect_timeout=5
        )

    def database(self, role: str, limits: Limits | None = None) -> Database:
        return Database(self.url(role), self.password, limits or Limits())

    def empty(self) -> None:
        """Every table a test fills, emptied as the administrator."""
        tables = [
            *(f"record.{t}" for t in RECORD),
            *(f"harness.{t}" for t in HARNESS),
            *(f"intake.{t}" for t in INTAKE),
        ]
        with self.connect() as connection:
            connection.execute("TRUNCATE " + ", ".join(tables) + " CASCADE")  # type: ignore[arg-type]


def _psql(container: str, database: str, sql: str, *more: str) -> None:
    docker(
        "exec", "-i", container, "psql", "--username", ADMIN, "--no-psqlrc", "--quiet",
        "--set", "ON_ERROR_STOP=1", "--dbname", database, *more, "--file", "-",
        text=sql,
    )  # fmt: skip


def _schema_file(file: Path) -> str:
    """A schema file's text. 003_grants.sql names control's role as the psql variable
    `control`; a copy that still names the first database's role outright is read with the
    variable in its place, so every environment gets its own grants."""
    text = file.read_text(encoding="utf-8")
    if file.name.startswith("003_") and ':"control"' not in text:
        return text.replace("habitat_control", ':"control"')
    return text


def _prepare(container: str, environment: Environment) -> None:
    """What db-init does for one environment: its roles, its database closed to every other
    role, and the schema files in order with the roles' names as psql variables."""
    names = {role: environment.role(role) for role in ROLES}
    created = "".join(
        f"CREATE ROLE {name} LOGIN PASSWORD '{environment.password}';\n" for name in names.values()
    )
    _psql(
        container,
        "postgres",
        f"{created}CREATE DATABASE {environment.name};\n"
        f"REVOKE ALL ON DATABASE {environment.name} FROM PUBLIC;\n"
        f"GRANT CONNECT ON DATABASE {environment.name} TO {', '.join(names.values())};\n",
    )
    _psql(
        container,
        environment.name,
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC;\nCREATE SCHEMA record;\n"
        "CREATE TABLE record.schema_versions (version integer PRIMARY KEY CHECK (version > 0), "
        "name text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now());\n",
    )
    variables = [part for role, name in names.items() for part in ("--set", f"{role}={name}")]
    for file in sorted((REPO / "db" / "record").glob("[0-9][0-9][0-9]_*.sql")):
        _psql(container, environment.name, _schema_file(file), "--single-transaction", *variables)


@dataclass(frozen=True)
class Server:
    lab: Environment
    export: Environment


@pytest.fixture(scope="session")
def server() -> Iterator[Server]:
    container = f"habitat-dataset-test-{secrets.token_hex(4)}"
    password = secrets.token_hex(16)
    try:
        docker(
            "run", "-d", "--name", container, "-p", "127.0.0.1::5432",
            "-e", f"POSTGRES_USER={ADMIN}", "-e", "POSTGRES_DB=postgres",
            "-e", f"POSTGRES_PASSWORD={password}", "--tmpfs", "/var/lib/postgresql/data", PG_IMAGE,
        )  # fmt: skip
        port = int(docker("port", container, "5432/tcp").strip().splitlines()[0].rsplit(":", 1)[1])
        found = Server(Environment(LAB, port, password), Environment(EXPORT, port, password))
        deadline = time.monotonic() + 60
        while True:
            try:
                with psycopg.connect(
                    f"postgresql://{ADMIN}@127.0.0.1:{port}/postgres", password=password,
                    connect_timeout=2,
                ) as connection:  # fmt: skip
                    connection.execute("SELECT 1")
                break
            except psycopg.OperationalError:
                if time.monotonic() > deadline:
                    pytest.fail(docker("logs", container, check=False)[-2000:])
                time.sleep(0.5)
        _prepare(container, found.lab)
        _prepare(container, found.export)
        yield found
    finally:
        docker("rm", "-f", "-v", container, check=False)


@pytest.fixture
def lab(server: Server) -> Environment:
    """The lab's environment, emptied for this test."""
    server.lab.empty()
    return server.lab
