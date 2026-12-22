"""Staging (design note 163 §4): a one-time export's files read by the five readers into the
environment's `intake`, before any adapter runs. Postgres is the only place they live: once
staged, the files may be deleted. A file in no format of the five refuses the whole source,
naming the format (B163.15), and nothing is staged.

A source is staged once under its name. The same files again add nothing; other files under
the same name are refused, since a load names a source by its digest.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg

from habitat_dataset.core.adapters import files_digest
from habitat_dataset.core.loads import NAME
from habitat_dataset.core.readers import FormatRefused, guess, jsonable
from habitat_dataset.shell.adapters import records
from habitat_dataset.shell.db import Database, Refusal

Connection = psycopg.Connection[tuple[Any, ...]]
SKIPPED = frozenset({".DS_Store"})


@dataclass(frozen=True)
class Read:
    """One file as staging reads it: its name within the source, size, format and records."""

    name: str
    size: int
    format: str
    records: tuple[Any, ...]


@dataclass(frozen=True)
class Staged:
    source: str
    digest: str
    files: tuple[Mapping[str, Any], ...]
    records: int
    added: bool


def files_of(paths: Sequence[Path]) -> dict[str, bytes]:
    """The files named, a directory's every file under it by its path within the directory."""
    found: dict[str, bytes] = {}
    for path in paths:
        if path.is_dir():
            for file in sorted(path.rglob("*")):
                if file.is_file() and file.name not in SKIPPED:
                    found[file.relative_to(path).as_posix()] = file.read_bytes()
        elif path.is_file():
            found[path.name] = path.read_bytes()
        else:
            raise Refusal(f"{path}: no such file or directory")
    if not found:
        raise Refusal("no files to stage")
    return found


def read_files(files: Mapping[str, bytes]) -> list[Read]:
    """Every file read, or the source refused: a format outside the five, or a file its reader
    cannot read, is named."""
    read: list[Read] = []
    for name in sorted(files):
        data = files[name]
        try:
            head = data[:4096]
            if name.lower().endswith(".gz"):
                import gzip

                head = gzip.decompress(data)[:4096]
            format_ = guess(name, head)
            found = records(name, data, format_)
        except FormatRefused as error:
            raise Refusal(str(error)) from error
        except (ValueError, OSError, UnicodeDecodeError) as error:
            raise Refusal(f"{name}: not readable as {_named(name)}: {error}") from error
        read.append(Read(name, len(data), format_, tuple(jsonable(r) for r in found)))
    return read


def _named(name: str) -> str:
    try:
        return guess(name, b"")
    except FormatRefused:
        return "any of the five formats"


def stage(
    source: str, files: Mapping[str, bytes], control: Database, by: str, now: datetime
) -> Staged:
    """The files staged under the source's name, at control's address, in one transaction."""
    if not NAME.fullmatch(source):
        raise Refusal(f"{source!r}: a source's name is lower case, letters, digits, '.', '_', '-'")
    read = read_files(files)
    digest = files_digest(files)
    listed = tuple(
        {"name": r.name, "bytes": r.size, "format": r.format, "records": len(r.records)}
        for r in read
    )
    count = sum(len(r.records) for r in read)
    try:
        with control.connect() as connection, connection.transaction():
            row = connection.execute(
                "SELECT digest FROM intake.sources WHERE source = %s", (source,)
            ).fetchone()
            if row is not None:
                if row[0] != digest:
                    raise Refusal(
                        f"{source} is staged already with other files: stage them under a new "
                        "name, or drop the source first"
                    )
                return Staged(source, digest, listed, count, added=False)
            connection.execute(
                "INSERT INTO intake.sources (source, digest, files, staged_at, staged_by) "
                "VALUES (%s, %s, %s::jsonb, %s, %s)",
                (source, digest, json.dumps(list(listed)), now, by),
            )
            with (
                connection.cursor() as cursor,
                cursor.copy(
                    "COPY intake.records (source, file, ordinal, format, record) FROM STDIN"
                ) as copy,
            ):
                for file in read:
                    for ordinal, record in enumerate(file.records):
                        copy.write_row(
                            (source, file.name, ordinal, file.format,
                             json.dumps(record, ensure_ascii=False, allow_nan=False))
                        )  # fmt: skip
    except psycopg.Error as error:
        raise Refusal(f"{source} was not staged: {' '.join(str(error).split())}") from error
    return Staged(source, digest, listed, count, added=True)


def staged(connection: Connection, source: str) -> tuple[str, dict[str, list[Mapping[str, Any]]]]:
    """A staged source's digest and its records per file, in order."""
    row = connection.execute(
        "SELECT digest FROM intake.sources WHERE source = %s", (source,)
    ).fetchone()
    if row is None:
        raise Refusal(f"no staged source {source!r}: stage it first")
    found: dict[str, list[Mapping[str, Any]]] = {}
    for file, record in connection.execute(
        "SELECT file, record FROM intake.records WHERE source = %s ORDER BY file, ordinal",
        (source,),
    ).fetchall():
        found.setdefault(str(file), []).append(record)
    return str(row[0]), found
