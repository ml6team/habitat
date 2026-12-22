"""Step definitions for features/grants.feature (design note 159 §2a, B159.20: the grants).
That a role of one environment cannot connect to another's database is db-init's, and is
tested with it."""

from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from psycopg import sql
from pytest_bdd import given, parsers, scenarios, then

from habitat_dataset.shell.load import write_interactions

from .pg import Environment
from .seeds import rows_of, seed_episode, seed_run

scenarios("grants.feature")

VIEWS = ("cases", "steps", "spans", "outcomes", "organisation", "changes", "interactions")
INSERTS = {
    "harness.memory": (
        "INSERT INTO harness.memory (bank, entry, version, about, content, written_by, "
        "written_at) VALUES ('agent', 'e1', %s, '{}', 'note', 'test', %s)"
    ),
    "harness.partitions": (
        "INSERT INTO harness.partitions (subject_kind, subject, department, part, assigned_seq) "
        "VALUES ('task', %s, 'desk', 'learning', 0)"
    ),
}


def _relation(name: str) -> sql.Composed:
    schema, table = name.split(".")
    return sql.SQL("{}.{}").format(sql.Identifier(schema), sql.Identifier(table))


def _refused(environment: Environment, role: str, statement: Any, values: Any = None) -> None:
    """The statement is refused for want of a grant, not only by a read-only default."""
    with environment.connect(role) as connection:
        connection.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(statement, values)


@given("an environment's database with the schema files applied", target_fixture="environment")
def _(lab: Environment) -> Environment:
    return lab


@given("an interaction and a memory entry written by the tracker")
def _(environment: Environment) -> None:
    seed_run(environment)
    with environment.connect() as connection:
        seed_episode(connection, "t-learn", "pass")
    with environment.connect("tracker") as connection:
        assert write_interactions(connection, rows_of("t-learn")) == 3
        connection.execute(INSERTS["harness.memory"], (1, datetime(2026, 11, 3, tzinfo=UTC)))  # type: ignore[arg-type]
        connection.execute(INSERTS["harness.memory"], (2, datetime(2026, 11, 4, tzinfo=UTC)))  # type: ignore[arg-type]


@then(parsers.parse('the "{role}" can select from every view of "{schema}"'))
def _(environment: Environment, role: str, schema: str) -> None:
    with environment.connect(role) as connection:
        for view in VIEWS:
            connection.execute(sql.SQL("SELECT * FROM {}").format(_relation(f"{schema}.{view}")))


@then(parsers.parse('the "{role}" can select from "{relation}"'))
def _(environment: Environment, role: str, relation: str) -> None:
    with environment.connect(role) as connection:
        connection.execute(sql.SQL("SELECT * FROM {}").format(_relation(relation)))


@then(parsers.parse('the "{role}" is refused a select from "{relation}"'))
def _(environment: Environment, role: str, relation: str) -> None:
    _refused(environment, role, sql.SQL("SELECT * FROM {}").format(_relation(relation)))


@then(parsers.parse('the "{role}" is refused an insert into "{relation}"'))
def _(environment: Environment, role: str, relation: str) -> None:
    values = (9, datetime(2026, 11, 5, tzinfo=UTC)) if relation == "harness.memory" else ("t-x",)
    _refused(environment, role, INSERTS[relation], values)


@then(parsers.parse('the "{role}" is refused a delete from "{relation}"'))
def _(environment: Environment, role: str, relation: str) -> None:
    _refused(environment, role, sql.SQL("DELETE FROM {}").format(_relation(relation)))


@then(parsers.parse('the "{role}" is refused an update and a delete in "{relation}"'))
def _(environment: Environment, role: str, relation: str) -> None:
    found = _relation(relation)
    _refused(environment, role, sql.SQL("UPDATE {} SET content = 'changed'").format(found))
    _refused(environment, role, sql.SQL("DELETE FROM {}").format(found))
    _refused(environment, role, sql.SQL("TRUNCATE {}").format(found))
    with environment.connect() as connection:
        (count,) = connection.execute(
            sql.SQL("SELECT count(*) FROM {}").format(found)
        ).fetchone() or (0,)
        (changed,) = connection.execute(
            sql.SQL("SELECT count(*) FROM {} WHERE content = 'changed'").format(found)
        ).fetchone() or (0,)
    assert count > 0
    assert changed == 0


@then(parsers.parse('the "{role}" is refused moving a partition'))
def _(environment: Environment, role: str) -> None:
    with environment.connect(role) as connection:
        # Its count of uses may change; its partition may not, and it cannot be removed.
        connection.execute("UPDATE harness.partitions SET uses = uses + 1 WHERE subject = 't-held'")
    _refused(
        environment,
        role,
        "UPDATE harness.partitions SET part = 'learning' WHERE subject = 't-held'",
    )
    _refused(environment, role, "DELETE FROM harness.partitions")
    with environment.connect() as connection:
        found = connection.execute(
            "SELECT part, uses FROM harness.partitions WHERE subject = 't-held'"
        ).fetchone()
    assert found == ("held_out", 1)
