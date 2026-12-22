"""Step definitions for features/harness_record.feature (design note 159, step 3: B159.51,
B159.68, B159.73): the synthetic world's loop of the harness, its log appended to a throwaway
Postgres of the tests' own, and the derived `harness` rows read back."""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import Log, MoveMade, ResultRecorded, VisitsReplayed
from habitat_core.harness_clock import ticks
from habitat_core.harness_loop import ClassTasks
from habitat_core.harness_records import MOVES
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.pg import PgEventStore
from habitat_control.shell.pg.dataset import class_tasks
from habitat_control.shell.pg.derived import run_clock

from .fake_services import copy_reference
from .pg_support import Postgres, postgres, record  # noqa: F401
from .test_harness_loop_feature import NAME, QUIET, _play
from .test_harness_loop_feature import Ctx as Loop

pytestmark = pytest.mark.docker
scenarios("harness_record.feature")

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TABLES = {
    "records": "SELECT record, kind, experiment, experiment_run, loop, answers, agent, verdict, "
    "body, run, seq FROM harness.records ORDER BY record",
    "moves": "SELECT * FROM harness.moves ORDER BY move",
    "experiment_runs": "SELECT * FROM harness.experiment_runs ORDER BY experiment",
}


@dataclass
class Ctx:
    run: str = ""
    log: Log = ()
    before: dict[str, list[tuple[Any, ...]]] = field(
        default_factory=dict[str, list[tuple[Any, ...]]]
    )
    found: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _rows(found: Postgres, table: str) -> list[tuple[Any, ...]]:
    with found.admin() as connection:
        return connection.execute(TABLES[table]).fetchall()  # type: ignore[arg-type]


def _uses(found: Postgres) -> dict[str, int]:
    with found.admin() as connection:
        rows = connection.execute("SELECT subject, uses FROM harness.partitions").fetchall()
    return {str(subject): int(uses) for subject, uses in rows}


@given("a loop of the harness that adopted a change set for Kai, played in the synthetic world")
def played(ctx: Ctx, tmp_path: Path) -> None:
    loop = Loop(tmp=tmp_path, root=copy_reference(tmp_path))
    loop.world = replace(
        loop.world,
        attempts={**QUIET, ("kai", "prompt"): (12.0, 0.0), ("kai", "harness"): (12.0, 0.0)},
    )
    loop.harness = {"agents": ["dev", "kai"]}
    loop.partitions = {
        "telecom": {
            **dict.fromkeys(("t1", "t3", "t5", "t7", "t9"), "learning"),
            **dict.fromkeys(("t2", "t4", "t6", "t8"), "held_out"),
        },
        "airline": {
            **dict.fromkeys(("0", "3", "5", "7", "10", "11"), "learning"),
            **dict.fromkeys(("1", "4", "9", "12"), "held_out"),
        },
    }
    _play(loop, 1)
    ((ctx.run, ctx.log),) = loop.logs
    assert [p.result.verdict for e in ctx.log if isinstance(p := e.payload, ResultRecorded)] == [
        "adopted"
    ]


@given(
    parsers.parse(
        "the telecom's tasks {learning} in the learning partition and {held} in the held-out "
        "partition of the record"
    )
)
def parts(record: Postgres, learning: str, held: str) -> None:  # noqa: F811
    with record.admin() as connection:
        for part, tasks in (("learning", learning), ("held_out", held)):
            for task in tasks.split(", "):
                connection.execute(
                    "INSERT INTO harness.partitions (subject_kind, subject, department, part, "
                    "assigned_seq) VALUES ('task', %s, 'telecom', %s, 0)",
                    (task, part),
                )


@when("the loop's log is appended to the record")
def appended(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    store = record.stores().runs.create(ctx.run)
    for envelope in ctx.log:
        store.append(envelope.payload, envelope.actor, envelope.at)
    ctx.before = {table: _rows(record, table) for table in TABLES}


@when("the run's derived rows are rebuilt")
def rebuilt(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    PgEventStore(record.database(), ctx.run).rebuild()


@then(
    '"harness.records" holds its diagnoses, its plan, its change set and its result, each with '
    "its experiment run and loop"
)
def records(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    rows = _rows(record, "records")
    assert sorted(r[1] for r in rows) == ["change_set", "diagnosis", "diagnosis", "plan", "result"]
    for row in rows:
        assert (row[2], row[3], row[4], row[9]) == (NAME, 1, 1, ctx.run), row


@then(
    parsers.parse(
        "the plan answers the diagnosis, the change set the plan and the result the change set, "
        'with the verdict "{verdict}"'
    )
)
def answers(record: Postgres, verdict: str) -> None:  # noqa: F811
    by_kind = {r[1]: r for r in _rows(record, "records") if r[1] != "diagnosis"}
    diagnoses = {r[0] for r in _rows(record, "records") if r[1] == "diagnosis"}
    plan, change_set, result = by_kind["plan"], by_kind["change_set"], by_kind["result"]
    assert len(plan[5]) == 1
    assert plan[5][0] in diagnoses
    assert change_set[5] == [plan[0]]
    assert change_set[6] == "kai"
    assert result[5] == [change_set[0]]
    assert result[7] == verdict
    assert result[8]["gain_points"] == 100
    assert result[8]["held_with"]["played"] == 18


@then(
    '"harness.moves" holds its eight moves in order, each with its tool, reason, seconds and tokens'
)
def moves(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    with record.admin() as connection:
        rows = connection.execute(
            "SELECT experiment, experiment_run, move, tool, reason, result, run, seconds, tokens "
            "FROM harness.moves ORDER BY move"
        ).fetchall()
    made = [e.payload.move for e in ctx.log if isinstance(e.payload, MoveMade)]
    assert [r[2] for r in rows] == list(range(1, 9))
    assert tuple(r[3] for r in rows) == MOVES
    for row, move in zip(rows, made, strict=True):
        assert (row[0], row[1], row[6]) == (NAME, 1, ctx.run), row
        assert (row[4], row[5], row[8]) == (move.reason, move.record, move.tokens)
        assert row[7] == pytest.approx(move.seconds)  # pyright: ignore[reportUnknownMemberType]


@then(
    parsers.parse(
        '"harness.experiment_runs" holds experiment run 1 with {loops:d} loop, a gain of '
        "{points:d} points, its clock's hours and the moves' tokens"
    )
)
def experiment_run(ctx: Ctx, record: Postgres, loops: int, points: int) -> None:  # noqa: F811
    with record.admin() as connection:
        (row,) = connection.execute(
            "SELECT experiment, experiment_run, strategy, loops, gain_points, hours, tokens, "
            "started_at, ended_at FROM harness.experiment_runs"
        ).fetchall()
    made = [e.payload.move for e in ctx.log if isinstance(e.payload, MoveMade)]
    assert row[:5] == (NAME, 1, 0, loops, points)
    # B159.110: the loop's working time by its clock, from its run's first event to its stop,
    # which is more than its moves' own seconds.
    started, ended, hours = run_clock({ctx.run: ticks(ctx.log)})
    assert row[5] == pytest.approx(hours)  # pyright: ignore[reportUnknownMemberType]
    assert row[5] >= sum(m.seconds for m in made) / 3600
    assert row[6] == sum(m.tokens for m in made)
    assert (row[7], row[8]) == (started, ended) == (ctx.log[0].at, ctx.log[-1].at)


@then("the records, the moves and the experiment run are the same as before")
def same(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    assert ctx.before["records"]
    assert ctx.before["moves"]
    assert ctx.before["experiment_runs"]
    for table in TABLES:
        assert _rows(record, table) == ctx.before[table], table


@then(
    parsers.parse(
        "the held-out tasks the loop measured have {uses:d} use each, and a learning task none"
    )
)
def used(ctx: Ctx, record: Postgres, uses: int) -> None:  # noqa: F811
    (held,) = [
        p for e in ctx.log if isinstance(p := e.payload, VisitsReplayed) and p.purpose == "held_out"
    ]
    measured = {t.task for t in held.targets}
    assert measured == {"t2", "t4", "t6"}
    found = _uses(record)
    # The trial and the pinned replays count nothing.
    assert found == {**dict.fromkeys(measured, uses), **dict.fromkeys(("t1", "t3", "t5"), 0)}


@given(
    "a graded step at the telecom for tasks t1, t2, t3, t4, t5, t6, the even ones failed, and "
    "one at the airline"
)
def graded(record: Postgres) -> None:  # noqa: F811
    with record.admin() as connection:
        connection.execute("INSERT INTO record.runs (run) VALUES ('a-run')")
        steps = [("telecom", f"t{n}", "fail" if n % 2 == 0 else "pass") for n in range(1, 7)]
        for n, (department, task, outcome) in enumerate([*steps, ("airline", "t2", "fail")]):
            connection.execute(
                "INSERT INTO record.episodes (run, episode, case_id, step, agent, department, "
                "task, split, started_seq, started_at, outcome) "
                "VALUES ('a-run', %s, %s, 0, 'kai', %s, %s, 'train', %s, %s, %s)",
                (f"e-{n}", f"c-{n}", department, task, n, T0, outcome),
            )
        # The airline's task of the same name is in the learning partition.
        connection.execute(
            "INSERT INTO harness.partitions (subject_kind, subject, department, part, "
            "assigned_seq) VALUES ('task', 't2', 'airline', 'learning', 0)"
        )


@when("control reads the tasks of the class query that selects every step's case, at the telecom")
def read_tasks(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    ctx.found = class_tasks(record.database(), "SELECT case_id FROM steps", "telecom")


@then(
    "the learning tasks are t1, t3, t5, each with 1 case that passed, and the held-out tasks "
    "t2, t4, t6, each with 1 case and none passed"
)
def tasks_read(ctx: Ctx) -> None:
    assert isinstance(ctx.found, ClassTasks), ctx.found
    assert [(t.task, t.cases, t.passed) for t in ctx.found.learning] == [
        ("t1", 1, 1), ("t3", 1, 1), ("t5", 1, 1)
    ]  # fmt: skip
    assert [(t.task, t.cases, t.passed) for t in ctx.found.held_out] == [
        ("t2", 1, 0), ("t4", 1, 0), ("t6", 1, 0)
    ]  # fmt: skip
