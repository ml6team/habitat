"""Step definitions for features/intake_grants.feature (design note 163 §7 and §9, B163.12):
who reaches the intake. Against the throwaway Postgres, in the lab's environment."""

import json
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from psycopg import sql
from pytest_bdd import parsers, scenarios, then, when

from .pg import Environment

scenarios("intake_grants.feature")

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
DIGEST = "sha256:" + "a" * 64


class Ctx:
    def __init__(self) -> None:
        self.environment: Environment | None = None
        self.outcomes: list[tuple[str, BaseException | None]] = []


@pytest.fixture
def ctx(lab: Environment) -> Ctx:
    found = Ctx()
    found.environment = lab
    with lab.connect() as connection:
        connection.execute(
            "INSERT INTO intake.sources (source, digest, files, staged_at, staged_by) "
            "VALUES ('s', 'sha256:x', '[]', %s, 'person')",
            (NOW,),
        )
        connection.execute(
            "INSERT INTO intake.records (source, file, ordinal, format, record) "
            "VALUES ('s', 'f.jsonl', 0, 'jsonl', '{}')"
        )
    return found


def _try(ctx: Ctx, role: str, label: str, statement: Any, values: Any = None) -> None:
    """Run one statement as the role; record whether the database allowed it."""
    assert ctx.environment is not None
    with ctx.environment.connect(role) as connection:
        try:
            connection.execute(statement, values)
            ctx.outcomes.append((label, None))
        except psycopg.Error as error:
            ctx.outcomes.append((label, error))


def _select(name: str) -> sql.Composed:
    schema, table = name.split(".")
    return sql.SQL("SELECT * FROM {}.{} LIMIT 1").format(
        sql.Identifier(schema), sql.Identifier(table)
    )


@when(parsers.parse('the role "{role}" selects from intake.records'))
def _(ctx: Ctx, role: str) -> None:
    _try(ctx, role, "intake.records", _select("intake.records"))


@then("the database refuses it")
@then("the database refuses each")
def _(ctx: Ctx) -> None:
    assert ctx.outcomes
    for label, error in ctx.outcomes:
        assert isinstance(error, psycopg.errors.InsufficientPrivilege), label


@when(
    parsers.parse(
        'the role "{role}" selects from record.spans, harness.partitions and analysis.cases'
    )
)
def _(ctx: Ctx, role: str) -> None:
    for name in ("record.spans", "harness.partitions", "analysis.cases"):
        _try(ctx, role, name, _select(name))


@when(
    parsers.parse(
        'the role "{role}" selects from intake.sources and intake.records and saves an adapter'
    )
)
def _(ctx: Ctx, role: str) -> None:
    _try(ctx, role, "intake.sources", _select("intake.sources"))
    _try(ctx, role, "intake.records", _select("intake.records"))
    _try(
        ctx,
        role,
        "intake.adapters",
        "INSERT INTO intake.adapters (digest, adapter, version, files, saved_at, saved_by) "
        "VALUES (%s, 'a-source', 1, %s::jsonb, %s, 'agent')",
        (DIGEST, json.dumps({"adapter.py": "def adapt(group):\n    return []\n"}), NOW),
    )


@then("each is allowed")
def _(ctx: Ctx) -> None:
    assert [label for label, error in ctx.outcomes if error is not None] == []
    ctx.outcomes = []


@then("it may not insert into intake.records or intake.loads")
def _(ctx: Ctx) -> None:
    _try(
        ctx,
        "intake",
        "intake.records",
        "INSERT INTO intake.records (source, file, ordinal, format, record) "
        "VALUES ('s', 'f.jsonl', 1, 'jsonl', '{}')",
    )
    _try(
        ctx,
        "intake",
        "intake.loads",
        "INSERT INTO intake.loads (run, load, key, state, spec, started_at) "
        "VALUES ('load-x', 'x', 'k', 'loading', '{}', %s)",
        (NOW,),
    )
    for label, error in ctx.outcomes:
        assert isinstance(error, psycopg.errors.InsufficientPrivilege), label
