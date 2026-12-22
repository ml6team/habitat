"""A throwaway Postgres for the `docker` tests (design note 150): the stack's pinned image in
a container named `habitat-night-pg` on port 55432, its data in memory, prepared by db-init
exactly as compose runs it (`db/init.sh` in the same image, as the administrator). It is
removed when the session ends. Nothing here reaches the running stack's database.
"""

import secrets
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest

from habitat_control.ports import Stores
from habitat_control.shell.pg import Database, stores_on

REPO = Path(__file__).resolve().parents[3]
PG_IMAGE = "postgres:17@sha256:2d2b8998d31037bf721cfdf764d76ba74171b4fab3431b7f72c27c56ddbdf9e3"
NAME = "habitat-night-pg"
INIT = "habitat-night-db-init"
PORT = 55432
# Design note 159 §2a: the throwaway server holds one environment, `night`, of the workspace
# `night-ws`; a test may ask db-init for more.
WORKSPACE = "night-ws"
ENVIRONMENT = "night"
RECORD = "habitat_night"
CONTROL = f"{RECORD}_control"
ROLES = {
    CONTROL: "control-db-password",
    f"{RECORD}_reader": "reader-db-password",
    f"{RECORD}_measurer": "measurer-db-password",
    f"{RECORD}_tracker": "tracker-db-password",
    f"{RECORD}_grader": "grader-db-password",
    f"{RECORD}_intake": "intake-db-password",
    "habitat_gateway": "gateway-db-password",
}
TABLES = (
    "events", "experiment_runs", "episodes", "cases", "archives", "artefacts", "spans",
    "meter_works", "usage_records", "job_events", "jobs", "job_output", "leases", "reports",
    "round_records", "runs",
)  # fmt: skip


# Design note 159 §2a: the harness tables a test empties; `harness.scope` is db-init's.
HARNESS_TABLES = ("partitions", "interactions", "experiment_runs", "moves", "memory", "records")
# Design note 163: the intake's tables; `intake.loads` names runs of `record.runs`.
INTAKE_TABLES = ("loads", "reports", "adapters", "records", "sources")


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


@dataclass(frozen=True)
class Postgres:
    """The throwaway server: its secrets directory and how each role reaches it."""

    secrets: Path
    port: int = PORT

    def password(self, name: str) -> str:
        return (self.secrets / name).read_text(encoding="utf-8").strip()

    def url(self, role: str = CONTROL, database: str = RECORD) -> str:
        return f"postgresql://{role}@127.0.0.1:{self.port}/{database}"

    def connect(
        self, role: str = CONTROL, database: str = RECORD
    ) -> psycopg.Connection[tuple[Any, ...]]:
        # A second environment's roles share the first's secret files (db-init's fallback).
        kind = role.rsplit("_", 1)[-1]
        secret = (
            "postgres-password" if role == "habitat" else ROLES.get(role, f"{kind}-db-password")
        )
        return psycopg.connect(
            self.url(role, database),
            password=self.password(secret),
            autocommit=True,
            connect_timeout=5,
        )

    def admin(self, database: str = RECORD) -> psycopg.Connection[tuple[Any, ...]]:
        return self.connect("habitat", database)

    def environ(self) -> dict[str, str]:
        """What a control on this database is given."""
        return {
            "HABITAT_STORE": "postgres",
            "HABITAT_DATABASE_URL": self.url(),
            "HABITAT_DATABASE_PASSWORD_FILE": str(self.secrets / "control-db-password"),
            "HABITAT_WORKSPACE_NAME": WORKSPACE,
            "HABITAT_ENVIRONMENT": ENVIRONMENT,
        }

    def database(self) -> Database:
        return Database(self.url(), self.password("control-db-password"))

    def scope(self) -> tuple[str, str]:
        return (WORKSPACE, ENVIRONMENT)

    def stores(self) -> Stores:
        return stores_on(self.database())

    def empty(self) -> None:
        """Every table of the record emptied, as the administrator."""
        with self.admin() as connection:
            connection.execute(
                "TRUNCATE "
                + ", ".join(f"record.{t}" for t in TABLES)  # type: ignore[arg-type]
                + ", record.job_head, "
                + ", ".join(f"harness.{t}" for t in HARNESS_TABLES)
                + ", "
                + ", ".join(f"intake.{t}" for t in INTAKE_TABLES)
            )


def run_db_init(
    found: Postgres,
    db_dir: Path | None = None,
    environments: str = ENVIRONMENT,
    workspace: str = WORKSPACE,
) -> subprocess.CompletedProcess[str]:
    """db-init as compose runs it: the pinned image, `db/init.sh`, the secrets directory. It
    shares the server's network namespace, so nothing but the server's own port is open."""
    docker("rm", "-f", INIT, check=False)
    docker(
        "create", "--name", INIT, "--network", f"container:{NAME}", "-e", "PGHOST=127.0.0.1",
        "-e", f"HABITAT_ENVIRONMENTS={environments}", "-e", f"HABITAT_WORKSPACE_NAME={workspace}",
        "--entrypoint", "/db/init.sh", PG_IMAGE,
    )  # fmt: skip
    try:
        docker("cp", str(db_dir or REPO / "db"), f"{INIT}:/db")
        docker("cp", str(found.secrets), f"{INIT}:/run/secrets")
        return docker("start", "-a", INIT, check=False)
    finally:
        docker("rm", "-f", INIT, check=False)


def _wait(found: Postgres) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            with found.admin("postgres") as connection:
                connection.execute("SELECT 1")
            return
        except psycopg.OperationalError:
            time.sleep(0.5)
    pytest.fail(docker("logs", NAME, check=False).stderr[-2000:])


@pytest.fixture(scope="session")
def postgres() -> Iterator[Postgres]:
    workdir = Path(tempfile.mkdtemp(prefix="habitat-night-"))
    directory = workdir / "secrets"
    directory.mkdir()
    for name in ("postgres-password", *sorted(set(ROLES.values()))):
        (directory / name).write_text(secrets.token_hex(24) + "\n", encoding="utf-8")
    found = Postgres(directory)
    docker("rm", "-f", "-v", NAME, check=False)
    try:
        docker(
            "run", "-d", "--name", NAME, "-p", f"127.0.0.1:{PORT}:5432",
            "-e", "POSTGRES_USER=habitat", "-e", "POSTGRES_DB=habitat",
            "-e", f"POSTGRES_PASSWORD={found.password('postgres-password')}",
            "--tmpfs", "/var/lib/postgresql/data", PG_IMAGE,
        )  # fmt: skip
        _wait(found)
        done = run_db_init(found)
        if done.returncode != 0:
            pytest.fail(f"db-init failed: {done.stdout[-1500:]}{done.stderr[-1500:]}")
        yield found
    finally:
        docker("rm", "-f", "-v", NAME, INIT, check=False)
        shutil.rmtree(workdir, ignore_errors=True)


@pytest.fixture
def record(postgres: Postgres) -> Postgres:
    """The throwaway record, emptied for this test."""
    postgres.empty()
    return postgres
