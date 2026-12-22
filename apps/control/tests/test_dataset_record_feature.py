"""Design note 159 §2 and §3: partitions and diagnoses in Postgres (B159.27, .30, .36)."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from habitat_core.dataset import Diagnosis, QueryRefused
from habitat_core.events import DiagnosisRecorded, PartitionsAssigned, RunStarted
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.pg import PgEventStore
from habitat_control.shell.pg.dataset import (
    HARNESS_RUN,
    assign_partitions,
    class_counts,
    partitions,
    record_diagnosis,
)

from .pg_support import Postgres, postgres, record  # noqa: F401

pytestmark = pytest.mark.docker
scenarios("dataset_record.feature")

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
RUN = "a-run"
FAILED = "SELECT case_id FROM steps WHERE department = 'desk' AND outcome = 'fail'"


@dataclass
class Ctx:
    subjects: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    before: dict[str, str] = field(default_factory=dict[str, str])
    found: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _parts(found: Postgres) -> dict[str, str]:
    return {p.subject: p.part for p in partitions(found.database())}


def _diagnosis(query: str) -> Diagnosis:
    return Diagnosis(
        scope="the desk's failed steps",
        department="desk",
        failure_class="the odd tasks fail",
        class_query=query,
        cases=("c-1",),
        cause="a test's",
        lever="context",
        reason="a test's",
        covers=6,
        refuted_by="an odd task that passes",
    )


@given(parsers.parse('the department "desk" with {count:d} train tasks, assigned with seed 1'))
def assigned(ctx: Ctx, record: Postgres, count: int) -> None:  # noqa: F811
    ctx.subjects = {"desk": tuple(f"t{n}" for n in range(count))}
    assign_partitions(record.stores(), record.database(), ctx.subjects, 1, lambda: T0)
    ctx.before = _parts(record)


@given("a graded step for every task, the odd ones failed")
def graded(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    with record.admin() as connection:
        connection.execute("INSERT INTO record.runs (run) VALUES (%s)", (RUN,))
        for n, task in enumerate(ctx.subjects["desk"]):
            connection.execute(
                "INSERT INTO record.episodes (run, episode, case_id, step, agent, department, "
                "task, split, started_seq, started_at, outcome) "
                "VALUES (%s, %s, %s, 0, 'kai', 'desk', %s, 'train', %s, %s, %s)",
                (RUN, f"e-{task}", f"c-{task}", task, n, T0, "fail" if n % 2 else "pass"),
            )


@when("a diagnosis whose class query selects a column the views do not have is recorded")
def bad_column(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    ctx.found = record_diagnosis(
        record.stores(), record.database(),
        _diagnosis("SELECT case_id FROM steps WHERE no_such_column = 1"), "an-experiment",
    )  # fmt: skip


@then("it is refused, the reason naming the column")
def refused(ctx: Ctx) -> None:
    assert isinstance(ctx.found, QueryRefused)
    assert "no_such_column" in ctx.found.reason


@then("the record holds no diagnosis")
def none_recorded(record: Postgres) -> None:  # noqa: F811
    with record.admin() as connection:
        assert connection.execute("SELECT count(*) FROM harness.records").fetchone() == (0,)


@then(
    parsers.parse(
        'the record holds {a:d} learning and {b:d} held-out tasks and one "PartitionsAssigned" '
        "event"
    )
)
def holds(ctx: Ctx, record: Postgres, a: int, b: int) -> None:  # noqa: F811
    parts = list(ctx.before.values())
    assert (parts.count("learning"), parts.count("held_out")) == (a, b)
    log = PgEventStore(record.database(), HARNESS_RUN).read()
    assert [type(e.payload) for e in log] == [RunStarted, PartitionsAssigned]


@when("they are assigned again with seed 2 and one more task")
def again(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    subjects = {"desk": (*ctx.subjects["desk"], "t-new")}
    ctx.found = assign_partitions(record.stores(), record.database(), subjects, 2, lambda: T0)


@then("only that task is added and every other task is where it was")
def only_one(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    assert [p.subject for p in ctx.found] == ["t-new"]
    now = _parts(record)
    assert {k: v for k, v in now.items() if k != "t-new"} == ctx.before


@then("the derived rows rebuilt from the log are the same")
def rebuilt(record: Postgres) -> None:  # noqa: F811
    before = _parts(record)
    with record.admin() as connection:
        connection.execute("TRUNCATE harness.partitions")
    PgEventStore(record.database(), HARNESS_RUN).rebuild()
    assert _parts(record) == before


@when("a diagnosis whose class query selects the failed steps' cases is recorded")
def recorded(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    ctx.found = record_diagnosis(
        record.stores(), record.database(), _diagnosis(FAILED), "an-experiment", iterations=4
    )


def _failed(ctx: Ctx) -> tuple[int, int]:
    """The failed (odd) tasks in the learning and in the held-out partition."""
    odd = [t for n, t in enumerate(ctx.subjects["desk"]) if n % 2]
    learning = sum(1 for t in odd if ctx.before[t] == "learning")
    return learning, len(odd) - learning


@then("its counts are the failed tasks of each partition, none passed, and it cannot be tried")
def counts(ctx: Ctx) -> None:
    a, b = _failed(ctx)
    assert a + b == 6
    assert b < 5
    assert isinstance(ctx.found, DiagnosisRecorded)
    found = ctx.found.counts
    assert found is not None
    assert (found.learning, found.held_out) == (a, b)
    assert (found.learning_passed, found.held_out_passed) == (0, 0)
    assert not found.holds
    assert "cannot be tried" in found.text


@then('"harness.records" holds it as a diagnosis with its class query and its counts')
def stored(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    with record.admin() as connection:
        rows = connection.execute(
            "SELECT record, kind, department, lever, class_query, body -> 'counts' ->> 'held_out'"
            " FROM harness.records"
        ).fetchall()
    held = str(_failed(ctx)[1])
    assert rows == [(ctx.found.record, "diagnosis", "desk", "context", FAILED, held)]


@then("a step whose task carries a persona suffix is counted in its base task's partition")
def suffixed(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    held = next(t for t, part in ctx.before.items() if part == "held_out")
    with record.admin() as connection:
        connection.execute(
            "INSERT INTO record.episodes (run, episode, case_id, step, agent, department, "
            "task, split, started_seq, started_at, outcome) "
            "VALUES (%s, 'e-sfx', 'c-sfx', 0, 'kai', 'desk', %s, 'train', 99, %s, 'fail')",
            (RUN, f"{held}~p1234abcd", T0),
        )
    found = class_counts(record.database(), FAILED)
    assert not isinstance(found, QueryRefused)
    a, b = _failed(ctx)
    assert (found.learning, found.held_out) == (a, b + 1)
