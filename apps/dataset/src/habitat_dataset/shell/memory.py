"""The `memory` server's answers (design note 159 §3 and §4, B159.57, B159.71, B159.86), at
the tracker's address: the banks' current entries read from `harness.memory_current`, an entry
or a new version appended to `harness.memory`, the index filled by `shell.index`, and a
scope's figures taken from the measures `metrics` computes.

Every statement here is the server's own: no tool carries a query of the caller's, and the
tracker's role may update or delete nothing in the banks or the index.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from habitat_dataset.core.measure import NAMES, measure_of
from habitat_dataset.core.memory import (
    BANKS,
    PARTITIONS,
    WRITER,
    edit_of,
    entry_of,
    indexed,
    indexing_of,
    no_tool,
    not_served,
    reading_of,
    report_of,
    scope_of,
)
from habitat_dataset.core.query import Refused
from habitat_dataset.core.tools import Tool
from habitat_dataset.shell.db import Database, Refusal
from habitat_dataset.shell.index import index_episodes
from habitat_dataset.shell.reading import measured

Arguments = Mapping[str, Any]
Clock = Callable[[], datetime]

_ENTRY = "bank, entry, version, about, content, written_by, written_at, from_record"
_INSERT = f"INSERT INTO harness.memory ({_ENTRY}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"


@dataclass(frozen=True)
class Memory:
    """What the server was started with: the tracker's address, its clock, and who the
    writing address is given to."""

    database: Database
    clock: Clock
    writer: str = WRITER


def _ok[T](found: T | Refused) -> T:
    if isinstance(found, Refused):
        raise Refusal(found.reason)
    return found


def _said(error: psycopg.Error) -> str:
    return " ".join((error.diag.message_primary or str(error)).split())


def _append(memory: Memory, connection: psycopg.Connection[Any], values: Sequence[Any]) -> None:
    connection.execute(
        sql.SQL("SET LOCAL statement_timeout = {}").format(
            sql.Literal(memory.database.limits.timeout_ms)
        )
    )
    connection.execute(_INSERT, values)


def read(memory: Memory, arguments: Arguments) -> dict[str, Any]:
    """B159.71: a bank's current entries that match, newest first."""
    asked = _ok(reading_of(arguments))
    parts: list[str] = ["bank = %s"]
    values: list[Any] = [asked.bank]
    if asked.search.strip():
        parts.append("words @@ websearch_to_tsquery('simple', %s)")
        values.append(asked.search)
    if asked.about:
        parts.append("about @> %s")
        values.append(Jsonb(dict(asked.about)))
    limit = min(asked.limit, memory.database.limits.rows)
    found = memory.database.read(
        f"SELECT {_ENTRY} FROM memory_current WHERE {' AND '.join(parts)} "
        "ORDER BY written_at DESC, entry",
        values,
        schema="harness",
        rows=limit,
    )
    note = f"cut at {limit} entries: narrow the search" if found.cut else "complete"
    return {
        "bank": asked.bank,
        "entries": found.dicts(),
        "kept": len(found.rows),
        "cut": found.cut,
        "note": note,
    }


def _written(bank: str, entry: str, version: int, memory: Memory, at: datetime) -> dict[str, Any]:
    return {
        "bank": bank,
        "entry": entry,
        "version": version,
        "written_by": memory.writer,
        "written_at": at,
    }


def remember(memory: Memory, arguments: Arguments) -> dict[str, Any]:
    """B159.71: the entry added at version 1; one that exists is refused."""
    asked = _ok(entry_of(arguments))
    at = memory.clock()
    try:
        with memory.database.connect() as connection, connection.transaction():
            _append(
                memory, connection,
                (asked.bank, asked.entry, 1, Jsonb(dict(asked.about)), asked.content,
                 memory.writer, at, asked.from_record),
            )  # fmt: skip
    except psycopg.errors.UniqueViolation as error:
        raise Refusal(
            f"the bank {asked.bank} holds an entry {asked.entry!r}: use edit to write its "
            "new version"
        ) from error
    except psycopg.errors.ForeignKeyViolation as error:
        raise Refusal(f"the environment holds no record {asked.from_record!r}") from error
    except psycopg.Error as error:
        raise Refusal(f"the entry was not written: {_said(error)}") from error
    return _written(asked.bank, asked.entry, 1, memory, at)


def edit(memory: Memory, arguments: Arguments) -> dict[str, Any]:
    """B159.71: a new version of the entry, the latest plus one; the earlier ones stay."""
    asked = _ok(edit_of(arguments))
    at = memory.clock()
    try:
        with memory.database.connect() as connection, connection.transaction():
            latest = connection.execute(
                "SELECT version, about, from_record FROM harness.memory_current "
                "WHERE bank = %s AND entry = %s",
                (asked.bank, asked.entry),
            ).fetchone()
            if latest is None:
                raise Refusal(
                    f"the bank {asked.bank} holds no entry {asked.entry!r}: use remember to add it"
                )
            version = int(latest[0]) + 1
            about = latest[1] if asked.about is None else dict(asked.about)
            _append(
                memory, connection,
                (asked.bank, asked.entry, version, Jsonb(about), asked.content, memory.writer,
                 at, latest[2]),
            )  # fmt: skip
    except psycopg.errors.UniqueViolation as error:
        raise Refusal(
            f"the entry {asked.entry!r} was edited meanwhile: read it and edit again"
        ) from error
    except psycopg.Error as error:
        raise Refusal(f"the entry was not written: {_said(error)}") from error
    return _written(asked.bank, asked.entry, version, memory, at)


def index(memory: Memory, arguments: Arguments) -> dict[str, Any]:
    """B159.71: the graded episodes not indexed yet added to the index, by the code path of
    `habitat-dataset index`."""
    asked = _ok(indexing_of(arguments))
    return indexed(asked, index_episodes(memory.database, asked.experiment_run))


def report(memory: Memory, arguments: Arguments) -> dict[str, Any]:
    """B159.71: the scope's figures, each the answer of a measure of `metrics`."""
    scope = _ok(scope_of(arguments))
    return report_of(
        scope,
        {
            partition: {
                name: measured(memory.database, _ok(measure_of(name, (), scope, partition)))
                for name in NAMES
            }
            for partition in PARTITIONS
        },
    )


Handler = Callable[[Memory, Arguments], dict[str, Any]]
HANDLERS: Mapping[str, Handler] = {
    "read": read,
    "remember": remember,
    "edit": edit,
    "index": index,
    "report": report,
}


def answer(
    memory: Memory,
    tools: Sequence[Tool],
    address: str,
    tool: str,
    arguments: Arguments,
    banks: Sequence[str] = BANKS,
) -> dict[str, Any]:
    """One tool's answer at one address; `Refusal` when the address does not offer the tool
    (B159.57), does not serve the bank (B159.86: `banks` are the ones it serves), or the
    request is refused."""
    if tool not in [t.name for t in tools]:
        raise Refusal(no_tool(tool, tools, address).reason)
    unserved = not_served(arguments, banks, address)
    if unserved is not None:
        raise Refusal(unserved.reason)
    return HANDLERS[tool](memory, arguments)
