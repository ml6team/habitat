"""The library's tables, and the state value's content: canonical JSON of every table.

Content maps each table to its rows keyed by primary key, so the grader's state diff
names a row (`/loans/L0101/renewals`) rather than a list position. Pure: the SQLite side
lives in `habitat_pack_library.store`.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, cast

from habitat_core.canonical import canonical_json, sha256_hex

Scalar = str | int | float | None
Row = Mapping[str, Scalar]
Tables = Mapping[str, Sequence[Row]]


@dataclass(frozen=True, slots=True)
class Table:
    name: str
    key: str
    columns: tuple[str, ...]
    ddl: str


TABLES: Final[tuple[Table, ...]] = (
    Table(
        "library",
        "id",
        ("id", "name", "today"),
        "CREATE TABLE library (id INTEGER PRIMARY KEY CHECK (id = 1), name TEXT NOT NULL, "
        "today TEXT NOT NULL)",
    ),
    Table(
        "members",
        "member_id",
        ("member_id", "name", "email"),
        "CREATE TABLE members (member_id TEXT PRIMARY KEY, name TEXT NOT NULL, "
        "email TEXT NOT NULL UNIQUE)",
    ),
    Table(
        "books",
        "book_id",
        ("book_id", "title", "author", "copies"),
        "CREATE TABLE books (book_id TEXT PRIMARY KEY, title TEXT NOT NULL, "
        "author TEXT NOT NULL, copies INTEGER NOT NULL CHECK (copies > 0))",
    ),
    Table(
        "loans",
        "loan_id",
        ("loan_id", "member_id", "book_id", "borrowed_on", "due_on", "renewals", "returned_on"),
        "CREATE TABLE loans (loan_id TEXT PRIMARY KEY, "
        "member_id TEXT NOT NULL REFERENCES members (member_id), "
        "book_id TEXT NOT NULL REFERENCES books (book_id), borrowed_on TEXT NOT NULL, "
        "due_on TEXT NOT NULL, renewals INTEGER NOT NULL DEFAULT 0 CHECK (renewals >= 0), "
        "returned_on TEXT)",
    ),
    Table(
        "holds",
        "hold_id",
        ("hold_id", "member_id", "book_id", "placed_on", "status"),
        "CREATE TABLE holds (hold_id TEXT PRIMARY KEY, "
        "member_id TEXT NOT NULL REFERENCES members (member_id), "
        "book_id TEXT NOT NULL REFERENCES books (book_id), placed_on TEXT NOT NULL, "
        "status TEXT NOT NULL CHECK (status IN ('active', 'cancelled', 'fulfilled')))",
    ),
    Table(
        "fees",
        "fee_id",
        ("fee_id", "member_id", "amount_cents", "reason", "issued_on", "status", "waived_on"),
        "CREATE TABLE fees (fee_id TEXT PRIMARY KEY, "
        "member_id TEXT NOT NULL REFERENCES members (member_id), "
        "amount_cents INTEGER NOT NULL CHECK (amount_cents > 0), reason TEXT NOT NULL, "
        "issued_on TEXT NOT NULL, "
        "status TEXT NOT NULL CHECK (status IN ('open', 'paid', 'waived')), waived_on TEXT)",
    ),
    Table(
        "transfers",
        "transfer_id",
        ("transfer_id", "member_id", "transferred_on"),
        "CREATE TABLE transfers (transfer_id TEXT PRIMARY KEY, "
        "member_id TEXT REFERENCES members (member_id), transferred_on TEXT NOT NULL)",
    ),
    # The customer's side: the library card they carry, if any.
    Table(
        "customer_card",
        "id",
        ("id", "member_id", "name"),
        "CREATE TABLE customer_card (id INTEGER PRIMARY KEY CHECK (id = 1), "
        "member_id TEXT NOT NULL, name TEXT NOT NULL)",
    ),
)
NAMES: Final = frozenset(t.name for t in TABLES)


def encode(tables: Tables) -> str:
    """Canonical JSON of every table, rows keyed by primary key; absent tables are empty."""
    unknown = set(tables) - NAMES
    if unknown:
        raise ValueError(f"unknown tables: {', '.join(sorted(unknown))}")
    return canonical_json(
        {
            t.name: {
                str(row[t.key]): {c: row.get(c) for c in t.columns}
                for row in tables.get(t.name, ())
            }
            for t in TABLES
        }
    )


def decode(content: str) -> dict[str, tuple[Row, ...]]:
    """Every table's rows in primary-key order, the order they are inserted in."""
    data = cast(dict[str, dict[str, dict[str, Scalar]]], json.loads(content))
    unknown = set(data) - NAMES
    if unknown:
        raise ValueError(f"unknown tables: {', '.join(sorted(unknown))}")
    return {
        t.name: tuple(data.get(t.name, {})[key] for key in sorted(data.get(t.name, {})))
        for t in TABLES
    }


def digest(content: str) -> str:
    return "sha256:" + sha256_hex(content)


def merged(*parts: Tables) -> dict[str, tuple[Row, ...]]:
    """Tables whose rows are the rows of every part, in order."""
    return {t.name: tuple(row for part in parts for row in part.get(t.name, ())) for t in TABLES}
