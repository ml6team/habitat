"""One database address, read with limits (design note 159 §2 and §2a).

A server is started for one environment with one address and holds no other. Every read is
one read-only transaction with a statement timeout and a search path, on a connection of its
own, and returns at most the row limit.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, LiteralString, cast

import psycopg
from psycopg import sql

URL_ENV = "HABITAT_DATABASE_URL"
PASSWORD_FILE_ENV = "HABITAT_DATABASE_PASSWORD_FILE"
TIMEOUT_ENV = "HABITAT_DATASET_TIMEOUT_MS"
ROWS_ENV = "HABITAT_DATASET_ROW_LIMIT"
CONNECT_TIMEOUT = 5


class Refusal(Exception):  # noqa: N818
    """A request that is not answered, with the reason the caller is given."""


@dataclass(frozen=True)
class Limits:
    timeout_ms: int = 5000
    rows: int = 200


@dataclass(frozen=True)
class Rows:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    cut: bool

    def dicts(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row, strict=True)) for row in self.rows]


def plain(value: Any) -> Any:
    """A database value as JSON holds it."""
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in cast(Mapping[Any, Any], value).items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in cast(Sequence[Any], value)]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


def _reason(error: BaseException) -> str:
    """The server's own message, without the statement it quotes back."""
    primary = error.diag.message_primary if isinstance(error, psycopg.Error) else None
    return " ".join((primary or str(error)).split()) or type(error).__name__


@dataclass(frozen=True)
class Database:
    """The one address a server reads, the role's password and the limits of a read."""

    url: str
    password: str | None = None
    limits: Limits = Limits()

    def connect(self) -> psycopg.Connection[tuple[Any, ...]]:
        try:
            return psycopg.connect(
                self.url,
                password=self.password,
                connect_timeout=CONNECT_TIMEOUT,
                application_name="habitat-dataset",
            )
        except psycopg.OperationalError as error:
            raise Refusal(f"the database cannot be reached: {_reason(error)}") from error

    def read(
        self,
        statement: str,
        values: Sequence[Any] | None = None,
        schema: str = "analysis",
        rows: int | None = None,
    ) -> Rows:
        """The statement's rows, at most the row limit, read in the schema named: read-only,
        timed out, and cut (B159.25)."""
        limit = self.limits.rows if rows is None else rows
        try:
            with self.connect() as connection:
                connection.read_only = True
                with connection.transaction():
                    connection.execute(
                        sql.SQL("SET LOCAL statement_timeout = {}").format(
                            sql.Literal(self.limits.timeout_ms)
                        )
                    )
                    connection.execute(
                        sql.SQL("SET LOCAL search_path = {}").format(sql.Identifier(schema))
                    )
                    with connection.cursor(name="habitat_dataset_read") as cursor:
                        cursor.execute(cast(LiteralString, statement), values)
                        found = cursor.fetchmany(limit + 1)
                        columns = tuple(c.name for c in cursor.description or ())
        except psycopg.errors.QueryCanceled as error:
            raise Refusal(
                f"the statement passed the time limit of {self.limits.timeout_ms} ms "
                "and was cancelled"
            ) from error
        except psycopg.errors.InsufficientPrivilege as error:
            raise Refusal(f"permission denied: {_reason(error)}") from error
        except psycopg.errors.ReadOnlySqlTransaction as error:
            raise Refusal(f"a read may not write: {_reason(error)}") from error
        except psycopg.Error as error:
            raise Refusal(f"the statement failed: {_reason(error)}") from error
        return Rows(columns, tuple(found[:limit]), len(found) > limit)


def text(value: Any) -> str:
    """An answer as the JSON a tool returns."""
    return json.dumps(plain(value), ensure_ascii=False)


def database_from(environ: Mapping[str, str]) -> Database:
    """The server's one address, from its environment."""
    url = environ.get(URL_ENV, "").strip()
    if not url:
        raise Refusal(f"{URL_ENV} is not set: a server is started with one database address")
    file = environ.get(PASSWORD_FILE_ENV, "").strip()
    password = Path(file).read_text(encoding="utf-8").strip() if file else None
    limits = Limits(
        timeout_ms=int(environ.get(TIMEOUT_ENV, "") or Limits.timeout_ms),
        rows=int(environ.get(ROWS_ENV, "") or Limits.rows),
    )
    if limits.timeout_ms < 1 or limits.rows < 1:
        raise Refusal(f"{TIMEOUT_ENV} and {ROWS_ENV} are at least 1")
    return Database(url, password, limits)
