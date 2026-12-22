"""The Postgres adapters of the record's ports (design note 150 §3 and §7).

`psycopg` is imported only under this package (an import contract says so).
`postgres_stores` is what `cli.build_stores` calls for `HABITAT_STORE=postgres`.
"""

import threading
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

from habitat_control.ports import Stores
from habitat_control.shell.pg.content import (
    PgArchives,
    PgArtefacts,
    PgLeases,
    PgLedgers,
    PgReports,
)
from habitat_control.shell.pg.database import SCHEMA_VERSION, Database, Unavailable, read_password
from habitat_control.shell.pg.events import PgEventStore, PgRuns
from habitat_control.shell.pg.spans import PgTraceRecord
from habitat_control.shell.store import StoreError

__all__ = [
    "DATABASE_PASSWORD_FILE",
    "DATABASE_URL",
    "SCHEMA_VERSION",
    "Database",
    "PgArchives",
    "PgArtefacts",
    "PgEventStore",
    "PgLeases",
    "PgLedgers",
    "PgReports",
    "PgRuns",
    "PgTraceRecord",
    "Unavailable",
    "database_of",
    "postgres_stores",
    "stores_on",
]

DATABASE_URL = "HABITAT_DATABASE_URL"
# The role's password, in a secret file: never in the address.
DATABASE_PASSWORD_FILE = "HABITAT_DATABASE_PASSWORD_FILE"
DEFAULT_PASSWORD_FILE = "/run/secrets/control-db-password"
# Design note 159 §2a (B159.22): the workspace and the environment this control serves.
WORKSPACE_NAME = "HABITAT_WORKSPACE_NAME"
ENVIRONMENT = "HABITAT_ENVIRONMENT"

# One `Database` per address in a process: the schema is checked when it is first asked for,
# and every later caller shares its connections.
_checked: dict[tuple[str, str | None], Database] = {}
_checking = threading.Lock()


def database_of(environ: Mapping[str, str]) -> Database:
    """The database at `HABITAT_DATABASE_URL`, reached and at the expected schema version.
    Raises `StoreError` with the reason otherwise (B150.7)."""
    url = environ.get(DATABASE_URL, "").strip()
    if not url:
        raise StoreError(f"the Postgres store needs {DATABASE_URL}, the record's address")
    password_file = environ.get(DATABASE_PASSWORD_FILE) or (
        DEFAULT_PASSWORD_FILE if Path(DEFAULT_PASSWORD_FILE).is_file() else None
    )
    workspace = environ.get(WORKSPACE_NAME, "").strip()
    environment = environ.get(ENVIRONMENT, "").strip()
    if not workspace or not environment:
        raise StoreError(
            f"the Postgres store needs {WORKSPACE_NAME} and {ENVIRONMENT}: the workspace and "
            "the environment whose record this is (design note 159 §2a)"
        )
    key = (url, password_file)
    with _checking:
        found = _checked.get(key)
        if found is None:
            found = Database(url, read_password(password_file))
            found.check((workspace, environment))
            _checked[key] = found
        return found


def stores_on(database: Database, clock: Callable[[], datetime] | None = None) -> Stores:
    """The record's stores on a checked database. A run is running while its lease has not
    lapsed (note 150 §3); `clock` is the leases' (a test moves it)."""
    leases = PgLeases(database, clock)
    runs = PgRuns(database, held=leases.held)
    return Stores(
        runs=runs,
        archives=PgArchives(database),
        artefacts=PgArtefacts(database),
        traces=PgTraceRecord(database, runs.session),
        reports=PgReports(database),
        leases=leases,
    )


# One set of stores per database in a process, so the leases it holds are renewed by one.
_stores: dict[int, Stores] = {}


def postgres_stores(environ: Mapping[str, str]) -> Stores:
    """The record's stores on the database at `HABITAT_DATABASE_URL`. Raises `StoreError` with
    the reason when it cannot be reached or its schema version is not the one expected, and
    writes nothing to disk in its place (B150.7)."""
    database = database_of(environ)
    with _checking:
        found = _stores.get(id(database))
        if found is None:
            found = stores_on(database)
            _stores[id(database)] = found
        return found
