"""The SQLite side of state: build a database from content, dump one back to content.

A database built from content and dumped again gives the same content, byte for byte, so
a read never changes a digest. Files serve the standalone server; memory serves `step`.
"""

import sqlite3
from collections.abc import Sequence
from pathlib import Path

from habitat_pack_library.core.grading import QueryFailed
from habitat_pack_library.core.schema import TABLES, Row, Scalar, Tables, decode, encode


def connect(target: str | Path = ":memory:") -> sqlite3.Connection:
    connection = sqlite3.connect(target)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def create(connection: sqlite3.Connection, tables: Tables) -> sqlite3.Connection:
    """Creates every table and inserts its rows, in one transaction."""
    with connection:
        for table in TABLES:
            connection.execute(table.ddl)
            columns = ", ".join(table.columns)
            marks = ", ".join("?" for _ in table.columns)
            connection.executemany(
                f"INSERT INTO {table.name} ({columns}) VALUES ({marks})",
                [tuple(row.get(c) for c in table.columns) for row in tables.get(table.name, ())],
            )
    return connection


def rows(
    connection: sqlite3.Connection, query: str, parameters: Sequence[Scalar] = ()
) -> tuple[Row, ...]:
    cursor = connection.execute(query, tuple(parameters))
    names = [d[0] for d in cursor.description]
    return tuple(dict(zip(names, values, strict=True)) for values in cursor.fetchall())


def dump(connection: sqlite3.Connection) -> str:
    return encode(
        {
            t.name: rows(
                connection, f"SELECT {', '.join(t.columns)} FROM {t.name} ORDER BY {t.key}"
            )
            for t in TABLES
        }
    )


def memory(content: str) -> sqlite3.Connection:
    """A private in-memory database holding `content`. The caller closes it."""
    return create(connect(), decode(content))


def save_file(path: Path, content: str) -> None:
    """Writes `content` into a new database file; an existing file is never overwritten."""
    if path.exists():
        raise FileExistsError(f"{path} exists; the library writes only new database files")
    connection = create(connect(path), decode(content))
    connection.close()


def dump_file(path: Path) -> str:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return dump(connection)
    finally:
        connection.close()


def scalars(content: str, queries: Sequence[str]) -> tuple[Scalar | QueryFailed, ...]:
    """Each query's first value on a read-only copy of `content`; `None` when it has no row."""
    connection = memory(content)
    connection.execute("PRAGMA query_only = ON")
    try:
        return tuple(_first(connection, q) for q in queries)
    finally:
        connection.close()


def _first(connection: sqlite3.Connection, query: str) -> Scalar | QueryFailed:
    try:
        found: tuple[Scalar, ...] | None = connection.execute(query).fetchone()
    except sqlite3.Error as error:
        return QueryFailed(str(error))
    return None if found is None else found[0]
