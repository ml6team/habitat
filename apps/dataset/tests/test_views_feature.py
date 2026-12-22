"""Step definitions for features/views.feature (design note 159 §2 and §2a, B159.24 and
B159.29)."""

import json
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.shell.db import text
from habitat_dataset.shell.load import write_interactions
from habitat_dataset.shell.server import call

from .pg import Environment
from .seeds import TASKS, episode_of, rows_of, seed_episode, seed_run

scenarios("views.feature")

VIEWS = ("cases", "steps", "spans", "outcomes", "organisation", "changes", "interactions")
# The views that hold a unit of work's own rows, and the role that reads each schema.
ROWS = ("cases", "steps", "spans", "outcomes", "interactions")
READERS = {"analysis": "reader", "analysis_held_out": "measurer"}
PERSONA = "t-held~p123"


class Ctx:
    def __init__(self) -> None:
        self.answers: dict[str, dict[str, Any]] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _shown(environment: Environment, schema: str, view: str) -> str:
    """Every row of a view, as text, read by the role that reads its schema."""
    with environment.connect(READERS[schema]) as connection:
        found = connection.execute(f"SELECT to_jsonb(v) FROM {schema}.{view} v").fetchall()  # type: ignore[arg-type]
    return json.dumps([row[0] for row in found])


def _names(shown: str) -> set[str]:
    """The seeded tasks a text names, by their episodes."""
    return {task for task in (*TASKS, PERSONA) if f'"{episode_of(task)}"' in shown}


@given("an environment's database with the schema files applied", target_fixture="environment")
def _(lab: Environment) -> Environment:
    return lab


@then(
    parsers.parse(
        '"harness" holds the tables scope, partitions, interactions, experiment_runs, moves, '
        "records and memory, and the view memory_current"
    )
)
def _(environment: Environment) -> None:
    with environment.connect() as connection:
        found = connection.execute(
            "SELECT table_name, table_type FROM information_schema.tables "
            "WHERE table_schema = 'harness' ORDER BY table_name"
        ).fetchall()
    tables = [name for name, kind in found if kind == "BASE TABLE"]
    assert tables == [
        "experiment_runs", "interactions", "memory", "moves", "partitions", "records", "scope",
    ]  # fmt: skip
    assert "memory_current" in [name for name, kind in found if kind == "VIEW"]


@then(
    parsers.parse(
        '"analysis" and "analysis_held_out" each hold the views cases, steps, spans, outcomes, '
        "organisation, changes and interactions"
    )
)
def _(environment: Environment) -> None:
    with environment.connect() as connection:
        for schema in READERS:
            found = connection.execute(
                "SELECT table_name, table_type FROM information_schema.tables "
                "WHERE table_schema = %s ORDER BY table_name",
                (schema,),
            ).fetchall()
            assert found == [(view, "VIEW") for view in sorted(VIEWS)]


@then('"harness.scope" is empty')
def _(environment: Environment) -> None:
    with environment.connect() as connection:
        assert connection.execute("SELECT count(*) FROM harness.scope").fetchone() == (0,)


@given(
    "a record with one graded episode each on a learning task, a held-out task and a task "
    "with no partition",
    target_fixture="environment",
)
def _(lab: Environment) -> Environment:
    seed_run(lab)
    with lab.connect() as connection:
        for task in TASKS:
            seed_episode(connection, task, "pass" if task == "t-learn" else "fail")
    return lab


@given("each episode's spans and indexed interactions")
def _(environment: Environment) -> None:
    with environment.connect("tracker") as connection:
        for task in TASKS:
            assert write_interactions(connection, rows_of(task)) == 3


@then(
    '"analysis" shows the cases, steps, spans, outcomes and interactions of the learning task only'
)
def _(environment: Environment) -> None:
    for view in ROWS:
        assert _names(_shown(environment, "analysis", view)) == {"t-learn"}, view
    assert '"cases": 1' in _shown(environment, "analysis", "organisation")


@then('"analysis_held_out" shows those of the held-out task only')
def _(environment: Environment) -> None:
    for view in ROWS:
        assert _names(_shown(environment, "analysis_held_out", view)) == {"t-held"}, view


@then("the unassigned task's rows are in neither")
def _(environment: Environment) -> None:
    for schema in READERS:
        for view in VIEWS:
            assert "t-none" not in _shown(environment, schema, view), (schema, view)
    # The record does hold them: the views leave them out.
    with environment.connect() as connection:
        assert connection.execute(
            "SELECT count(*) FROM record.spans WHERE episode = 'ep-t-none'"
        ).fetchone() == (2,)


@given(
    "a record with a case of two steps, one on a learning task and one on a held-out task",
    target_fixture="environment",
)
def _(lab: Environment) -> Environment:
    seed_run(lab)
    with lab.connect() as connection:
        seed_episode(connection, "t-learn", "pass", case="case-mixed", step=0)
        seed_episode(connection, "t-held", "fail", case="case-mixed", step=1)
    with lab.connect("tracker") as connection:
        write_interactions(connection, rows_of("t-learn", "case-mixed", 0))
        write_interactions(connection, rows_of("t-held", "case-mixed", 1))
    return lab


@then(parsers.parse('neither schema\'s "cases" shows the case'))
def _(environment: Environment) -> None:
    for schema in READERS:
        assert _shown(environment, schema, "cases") == "[]"


@then('"analysis" shows its learning step only')
def _(environment: Environment) -> None:
    for view in ("steps", "spans", "outcomes", "interactions"):
        assert _names(_shown(environment, "analysis", view)) == {"t-learn"}, view
        assert _names(_shown(environment, "analysis_held_out", view)) == {"t-held"}, view


@when("every tool of the interactions and traces servers is asked without a filter")
def _(ctx: Ctx, environment: Environment) -> None:
    reader = environment.database("reader")
    asked: dict[str, tuple[str, str, dict[str, Any]]] = {
        "interactions.search": ("interactions", "search", {"text": "parcel"}),
        "traces.list": ("traces", "list", {}),
        "traces.get": ("traces", "get", {"where": {"department": "desk"}, "kind": "all"}),
        "traces.query steps": ("traces", "query", {"sql": "SELECT * FROM steps"}),
        "traces.query spans": ("traces", "query", {"sql": "SELECT * FROM spans"}),
        "traces.query cases": ("traces", "query", {"sql": "SELECT * FROM cases"}),
        "traces.query outcomes": ("traces", "query", {"sql": "SELECT * FROM outcomes"}),
        "traces.query index": (
            "traces", "query", {"sql": "SELECT case_id, episode, content FROM interactions"},
        ),
    }  # fmt: skip
    for task in TASKS:
        asked[f"interactions.get {task}"] = ("interactions", "get", {"case": episode_of(task)})
        asked[f"traces.get {task}"] = (
            "traces", "get", {"where": {"case": episode_of(task)}},
        )  # fmt: skip
    ctx.answers = {name: call(reader, *request) for name, request in asked.items()}


@then("every answer names the learning task's episode and neither of the other two")
def _(ctx: Ctx) -> None:
    for name, answer in ctx.answers.items():
        said = text(answer)
        for task in ("t-held", "t-none"):
            if name.endswith(f" {task}"):
                # Asked for by its case's id, a held-out or unassigned case returns nothing.
                rows = answer.get("interactions", answer.get("spans"))
                assert rows == [], name
            else:
                assert f"parcel {task}" not in said.lower(), name
                assert f"ep-{task}" not in said, name
        if not name.endswith((" t-held", " t-none")):
            assert "ep-t-learn" in said, name
    assert len(ctx.answers["interactions.get t-learn"]["interactions"]) == 3
    assert len(ctx.answers["traces.get t-learn"]["spans"]) == 2


@given(
    parsers.parse(
        'a record with a graded episode on the task "{task}", a persona\'s variant of a '
        "held-out task"
    ),
    target_fixture="environment",
)
def _(lab: Environment, task: str) -> Environment:
    assert task == PERSONA
    seed_run(lab)
    with lab.connect() as connection:
        seed_episode(connection, task, "fail")
    with lab.connect("tracker") as connection:
        write_interactions(connection, rows_of(task))
    return lab


@then('no "analysis" view shows a row of that episode')
def _(environment: Environment) -> None:
    for view in VIEWS:
        assert _names(_shown(environment, "analysis", view)) == set(), view
        assert "p123" not in _shown(environment, "analysis", view), view


@then('"analysis_held_out" shows its step, its case, its spans and its outcome')
def _(environment: Environment) -> None:
    for view in ROWS:
        assert _names(_shown(environment, "analysis_held_out", view)) == {PERSONA}, view
