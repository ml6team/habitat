"""The harness's dataset in control (design note 159 §2 and §3): assigning partitions,
counting a class query on both partitions, and recording diagnoses.

Control is the only writer of the derived `harness` tables: each row here is written by the
event it is derived from (`shell.pg.derived`), into the log of the run `harness`, which holds
what belongs to the environment and to no experiment's run.
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Final, cast

from habitat_core.dataset import (
    ClassCounts,
    Diagnosis,
    QueryRefused,
    class_query_checked,
    record_of,
)
from habitat_core.events import Actor, DiagnosisRecorded, PartitionsAssigned, RunStarted
from habitat_core.harness_loop import ClassTasks, TaskCases, task_cases
from habitat_core.partitions import Partition, assign
from habitat_core.town import TownLayout
from psycopg import sql

from habitat_control.ports import EventStore, Stores
from habitat_control.shell.pg.database import Database
from habitat_control.shell.store import StoreError

HARNESS_RUN: Final = "harness"
SYSTEM: Final = Actor(kind="system", id="control")


def harness_log(stores: Stores, workspace: str, clock: Callable[[], datetime]) -> EventStore:
    """The log of the run `harness`, started when it holds nothing: a run's first event is
    its `RunStarted`, here with no department, agent or floor of its own."""
    store = stores.runs.create(HARNESS_RUN)
    if not store.read():
        store.append(
            RunStarted(
                run_id=HARNESS_RUN, workspace=workspace, profile="", seed=0, departments=(),
                agents=(), layout=TownLayout(width=0, height=0, rooms=(), spawn=()),
            ),
            SYSTEM,
            clock(),
        )  # fmt: skip
    return store


def _workspace(database: Database) -> str:
    found = database.scope()
    return found[0] if found else ""


def partitions(database: Database) -> tuple[Partition, ...]:
    """Every row of `harness.partitions`."""
    with database.transaction() as connection:
        rows = connection.execute(
            "SELECT subject_kind, subject, department, part FROM harness.partitions "
            "ORDER BY department, subject"
        ).fetchall()
    return tuple(
        Partition(subject_kind=r[0], subject=r[1], department=r[2], part=r[3]) for r in rows
    )


def assign_partitions(
    stores: Stores,
    database: Database,
    subjects: Mapping[str, Sequence[str]],
    seed: int,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> tuple[Partition, ...]:
    """B159.30: draw each department's subjects with no row into learning and held out, half
    each, and record the rows added (`PartitionsAssigned`); none when every subject has one."""
    added = assign(subjects, seed, partitions(database))
    if added:
        harness_log(stores, _workspace(database), clock).append(
            PartitionsAssigned(seed=seed, rows=added), SYSTEM, clock()
        )
    return added


# How long a class query may run on one partition.
COUNT_TIMEOUT_MS: Final = 30_000
# The query as a table, and of the cases it selects those with a graded step: a case passed
# when every graded step of it the partition shows passed.
_COUNT: Final = """
WITH chosen AS (SELECT DISTINCT case_id FROM ({query}) AS class_query),
graded AS (
  SELECT s.run, s.case_id, bool_and(s.outcome = 'pass') AS passed
  FROM steps s WHERE s.case_id IN (SELECT case_id FROM chosen) AND s.outcome IS NOT NULL
  GROUP BY s.run, s.case_id
)
SELECT (SELECT count(*) FROM chosen), (SELECT count(*) FROM graded WHERE passed)
"""


def _count(database: Database, query: str, schema: str) -> tuple[int, int]:
    with database.transaction() as connection:
        connection.execute("SET TRANSACTION READ ONLY")
        connection.execute(sql.SQL("SET LOCAL search_path = {}").format(sql.Identifier(schema)))
        connection.execute(
            sql.SQL("SET LOCAL statement_timeout = {}").format(sql.Literal(COUNT_TIMEOUT_MS))
        )
        row = connection.execute(_COUNT.format(query=query)).fetchone()  # type: ignore[arg-type]
    found = cast(tuple[int, int] | None, row)
    return (int(found[0]), int(found[1])) if found else (0, 0)


def class_counts(database: Database, query: str) -> ClassCounts | QueryRefused:
    """B159.36: how many cases the class query selects on the learning partition and on the
    held-out one, and how many of them passed. The same text runs on both, read-only, the
    search path naming the partition's views; only the counts leave the held-out partition.
    A query the text check or the database refuses is refused with the reason (B159.27)."""
    checked = class_query_checked(query)
    if isinstance(checked, QueryRefused):
        return checked
    try:
        learning, learning_passed = _count(database, checked, "analysis")
        held_out, held_out_passed = _count(database, checked, "analysis_held_out")
    except StoreError as error:
        return QueryRefused(reason=f"the class query does not run: {error}")
    return ClassCounts(
        learning=learning, learning_passed=learning_passed,
        held_out=held_out, held_out_passed=held_out_passed,
    )  # fmt: skip


# Of the cases the class query selects, those with a step at the department, by the step's
# task: a case passed there when every graded step of it at the department passed.
_TASKS: Final = """
WITH chosen AS (SELECT DISTINCT case_id FROM ({query}) AS class_query),
stepped AS (
  SELECT s.task, s.run, s.case_id, bool_and(s.outcome = 'pass') AS passed
  FROM steps s
  WHERE s.case_id IN (SELECT case_id FROM chosen) AND s.task IS NOT NULL
    AND s.department = {department}
  GROUP BY s.task, s.run, s.case_id
)
SELECT task, run, case_id, passed FROM stepped ORDER BY task, run, case_id
"""


def _tasks(database: Database, query: str, department: str, schema: str) -> tuple[TaskCases, ...]:
    with database.transaction() as connection:
        connection.execute("SET TRANSACTION READ ONLY")
        connection.execute(sql.SQL("SET LOCAL search_path = {}").format(sql.Identifier(schema)))
        connection.execute(
            sql.SQL("SET LOCAL statement_timeout = {}").format(sql.Literal(COUNT_TIMEOUT_MS))
        )
        # No parameter is bound: the class query's own text may hold a `%`.
        literal = sql.Literal(department).as_string(connection)
        text = _TASKS.format(query=query, department=literal)
        rows = cast(
            list[tuple[str, str, str, bool]],
            connection.execute(text).fetchall(),  # type: ignore[arg-type]
        )
    # A task with a persona's suffix is its base task (B159.36); each selected case is named
    # by its run and case (design note 174, B174.2).
    return task_cases((str(t), str(r), str(c), bool(p)) for t, r, c, p in rows)


def class_tasks(database: Database, query: str, department: str) -> ClassTasks | QueryRefused:
    """Design note 159, step 3 (B159.51, B159.63): the tasks at `department` of the cases a
    class query selects on each partition, with how many of each task's cases passed there.
    Read as `class_counts` reads: the same text on both partitions, read-only. For control's
    own use: no agent is given a held-out task or a count per held-out task (B159.56)."""
    checked = class_query_checked(query)
    if isinstance(checked, QueryRefused):
        return checked
    try:
        return ClassTasks(
            learning=_tasks(database, checked, department, "analysis"),
            held_out=_tasks(database, checked, department, "analysis_held_out"),
        )
    except StoreError as error:
        return QueryRefused(reason=f"the class query does not run: {error}")


def record_diagnosis(
    stores: Stores,
    database: Database,
    diagnosis: Diagnosis,
    experiment: str,
    experiment_run: int = 0,
    *,
    iterations: int | None = None,
    sub_calls: int | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DiagnosisRecorded | QueryRefused:
    """B159.27, B159.35, B159.36: count the diagnosis's class on both partitions and record
    it with the counts (`DiagnosisRecorded`, a row of `harness.records`). A class query the
    database refuses is not recorded."""
    counts = class_counts(database, diagnosis.class_query)
    if isinstance(counts, QueryRefused):
        return counts
    event = DiagnosisRecorded(
        record=record_of(diagnosis), diagnosis=diagnosis, experiment=experiment,
        experiment_run=experiment_run, counts=counts, iterations=iterations,
        sub_calls=sub_calls,
    )  # fmt: skip
    harness_log(stores, _workspace(database), clock).append(event, SYSTEM, clock())
    return event
