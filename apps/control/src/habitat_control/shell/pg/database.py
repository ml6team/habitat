"""The connection to the experiment record's database (design note 150 §2).

A service is given an address, not a server: `HABITAT_DATABASE_URL`, with its password in a
secret file. `Database` keeps one connection per thread, since episodes run in parallel
threads, and opens a transaction per unit of work. A database that cannot be reached raises
`Unavailable`, which is both a `StoreError` (what a log's caller catches) and a
`RecordUnavailable` (what an endpoint answers with, B150.25).
"""

import select
import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg

from habitat_control.ports import RecordUnavailable
from habitat_control.shell.store import StoreError

# The newest file of `db/record/`: the version control expects (B150.7). A test holds the two
# together.
# 4 to 6: design note 159 §2a, the harness tables, the analysis views and their grants.
# 7: design note 159 step 3, what the `memory` server's report reads as the tracker.
# 8: design note 163, the intake: staged sources, adapter versions, loads, the views' filter.
SCHEMA_VERSION = 8
CONNECT_TIMEOUT = 5
Connection = psycopg.Connection[tuple[Any, ...]]


class Unavailable(StoreError, RecordUnavailable):  # noqa: N818
    """The database cannot be reached now."""


def _reason(error: BaseException) -> str:
    return " ".join(str(error).split()) or type(error).__name__


def _has_news(connection: Connection) -> bool:
    """Whether an idle connection's socket has something to read: a notice, or its end."""
    try:
        readable, _, _ = select.select([connection.pgconn.socket], [], [], 0)
    except (OSError, ValueError, psycopg.Error):
        return True
    return bool(readable)


class Database:
    """One database address and the role's password. Connections are made on first use, one
    per thread, and made again after one breaks."""

    def __init__(self, url: str, password: str | None = None) -> None:
        self.url = url
        self._password = password
        self._local = threading.local()

    def _connection(self) -> Connection:
        found: Connection | None = getattr(self._local, "connection", None)
        if found is not None and not found.closed and not found.broken:
            # The server may have ended an idle connection (a restart, a failover): it then
            # has something to read. Ask before a transaction is built on it, and connect
            # again when it does not answer.
            if not _has_news(found):
                return found
            try:
                found.execute("SELECT 1")
                return found
            except psycopg.OperationalError:
                self.close()
        try:
            made = psycopg.connect(
                self.url,
                password=self._password,
                connect_timeout=CONNECT_TIMEOUT,
                autocommit=True,
                application_name="habitat-control",
            )
        except psycopg.OperationalError as error:
            raise Unavailable(f"the database cannot be reached: {_reason(error)}") from error
        self._local.connection = made
        return made

    def close(self) -> None:
        """Close this thread's connection."""
        found: Connection | None = getattr(self._local, "connection", None)
        if found is not None and not found.closed:
            found.close()
        self._local.connection = None

    @contextmanager
    def transaction(self) -> Generator[Connection]:
        """One transaction on this thread's connection: committed when the block ends,
        rolled back when it raises. A lost connection raises `Unavailable`; anything else the
        database refuses raises `StoreError` with its reason."""
        connection = self._connection()
        try:
            with connection.transaction():
                yield connection
        except psycopg.OperationalError as error:
            self.close()
            raise Unavailable(f"the database cannot be reached: {_reason(error)}") from error
        except psycopg.Error as error:
            raise StoreError(f"the database refused: {_reason(error)}") from error

    def schema_version(self) -> int:
        """The newest applied version of the record's schema; 0 for a database db-init has not
        prepared."""
        try:
            with self.transaction() as connection:
                row = connection.execute(
                    "SELECT coalesce(max(version), 0) FROM record.schema_versions"
                ).fetchone()
        except Unavailable:
            raise
        except StoreError:
            return 0
        return int(row[0]) if row else 0

    def scope(self) -> tuple[str, str] | None:
        """Design note 159 §2a: the workspace and environment the database belongs to, as
        db-init wrote them; none for a database with no scope."""
        try:
            with self.transaction() as connection:
                row = connection.execute(
                    "SELECT workspace, environment FROM harness.scope"
                ).fetchone()
        except Unavailable:
            raise
        except StoreError:
            return None
        return (str(row[0]), str(row[1])) if row else None

    def check(self, scope: tuple[str, str] | None = None) -> None:
        """B150.7: refuse, with the reason, a database that cannot be reached or whose schema
        version is not the one this control expects. B159.22: and, given the workspace and
        environment this control serves (`scope`), a database whose scope names another."""
        found = self.schema_version()
        if found != SCHEMA_VERSION:
            raise StoreError(
                f"the record's schema is at version {found} and this control expects "
                f"{SCHEMA_VERSION}: run db-init from the same release (design note 150 §2)"
            )
        if scope is None:
            return
        held = self.scope()
        if held != scope:
            words = "no scope" if held is None else f"the scope {held[0]}, {held[1]}"
            raise StoreError(
                f"the database holds {words}, and this control serves {scope[0]}, "
                f"{scope[1]}: an environment's record is its own (design note 159 §2a)"
            )


def read_password(path: str | None) -> str | None:
    """A secret file's first line, or None without a file."""
    if not path:
        return None
    file = Path(path)
    if not file.is_file():
        return None
    lines = file.read_text(encoding="utf-8").splitlines()
    return lines[0].strip() if lines else ""
