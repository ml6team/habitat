"""Step definitions for features/harness_lab_record.feature (design note 159, steps 4 and 5):
the synthetic world's experiment under `harness.lab`, its logs appended to a throwaway
Postgres of the tests' own, and the derived `harness` rows read back."""

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import (
    ExperimentRunEnded,
    Log,
    MoveMade,
    ReviewRecorded,
    StrategyRevised,
)
from habitat_core.harness_clock import ticks
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab_scenarios_synthetic import SyntheticMove
from habitat_control.shell.pg import PgEventStore
from habitat_control.shell.pg.derived import LAB_SPAN, run_clock

from .fake_services import copy_reference
from .harness_lab_support import play
from .pg_support import Postgres, postgres, record  # noqa: F401
from .test_harness_loop_feature import NAME, QUIET
from .test_harness_loop_feature import Ctx as Loop

pytestmark = pytest.mark.docker
scenarios("harness_lab_record.feature")

TABLES = {
    "records": "SELECT record, kind, experiment, experiment_run, loop, answers, agent, verdict, "
    "body, run, seq FROM harness.records ORDER BY record",
    "moves": "SELECT * FROM harness.moves ORDER BY experiment_run, move",
    "experiment_runs": "SELECT * FROM harness.experiment_runs ORDER BY experiment_run",
}
REVISED = "Take the diagnosis with the most failed learning cases first."


@dataclass
class Ctx:
    logs: list[tuple[str, Log]] = field(default_factory=list[tuple[str, Log]])
    before: dict[str, list[tuple[Any, ...]]] = field(
        default_factory=dict[str, list[tuple[Any, ...]]]
    )

    def of[T](self, kind: type[T]) -> list[T]:
        return [e.payload for _, log in self.logs for e in log if isinstance(e.payload, kind)]


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _rows(found: Postgres, table: str) -> list[tuple[Any, ...]]:
    with found.admin() as connection:
        return connection.execute(TABLES[table]).fetchall()  # type: ignore[arg-type]


@given(
    "an experiment of two experiment runs of one loop, played in the synthetic world, whose lab "
    "agent has a diagnosis reviewed, has a move refused and revises its strategy in the second"
)
def played(ctx: Ctx, tmp_path: Path) -> None:
    loop = Loop(tmp=tmp_path, root=copy_reference(tmp_path))
    loop.world = replace(
        loop.world,
        attempts={**QUIET, ("kai", "prompt"): (12.0, 0.0), ("kai", "harness"): (12.0, 0.0)},
    )
    loop.harness = {"agents": ["dev", "kai"], "lab": {"max_loops": 1, "max_experiment_runs": 2}}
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
    loop.script(
        lab={
            1: (
                SyntheticMove("trial", {"change_set": "abcdef123456"}),
                SyntheticMove("observe"),
                SyntheticMove("diagnose"),
                SyntheticMove("review", {"record": "$diagnosis:kai"}),
            ),
            2: (SyntheticMove("revise_strategy", {"text": REVISED}),),
        },
        # Design note 160, stage C (B160.71): the run that chose the observe had two
        # proposals refused by the lab server first.
        lab_refused={(1, 1): PROPOSALS},
    )
    play(loop)
    ctx.logs = loop.logs
    assert [e.experiment_run for e in ctx.of(ExperimentRunEnded)] == [1, 2]
    assert [s.strategy.version for s in ctx.of(StrategyRevised)] == [2]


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


@when("the experiment's logs are appended to the record")
def appended(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    for run, log in ctx.logs:
        store = record.stores().runs.create(run)
        for envelope in log:
            store.append(envelope.payload, envelope.actor, envelope.at)
    ctx.before = {table: _rows(record, table) for table in TABLES}


@when("each run's derived rows are rebuilt")
def rebuilt(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    for run, _ in ctx.logs:
        PgEventStore(record.database(), run).rebuild()


def _moves(record: Postgres) -> list[tuple[Any, ...]]:  # noqa: F811
    with record.admin() as connection:
        return connection.execute(
            "SELECT experiment, experiment_run, move, tool, reason, arguments, result, run, "
            "seconds, tokens FROM harness.moves ORDER BY experiment_run, move"
        ).fetchall()


@then('"harness.moves" holds every move of each loop under its experiment run, in order')
def moves(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    rows = _moves(record)
    made = ctx.of(MoveMade)
    assert len(rows) == len(made)
    assert {m.experiment_run for m in made} == {1, 2}
    for row, move in zip(rows, made, strict=True):
        assert row[0] == NAME
        assert row[1] == move.experiment_run
        assert row[2] == (move.loop - 1) * LAB_SPAN + move.move.number
        assert row[3] == move.move.tool
        assert row[7] == ctx.logs[move.loop - 1][0]


@then(
    "each row holds the move's reason, the lab agent's arguments, and its seconds and tokens "
    "with the choosing"
)
def arguments(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    rows = _moves(record)
    made = [m.move for m in ctx.of(MoveMade)]
    assert any(m.arguments for m in made)
    assert any(m.chosen_tokens for m in made)
    for row, move in zip(rows, made, strict=True):
        assert row[4] == move.reason
        assert row[5]["arguments"] == dict(move.arguments)
        assert row[5].get("chosen_tokens") == move.chosen_tokens
        assert row[6] == move.record
        assert row[8] == pytest.approx(move.seconds + (move.chosen_seconds or 0))  # pyright: ignore[reportUnknownMemberType]
        assert row[9] == move.tokens + (move.chosen_tokens or 0)


PROPOSALS = (
    "plan: diagnoses names no diagnosis of this experiment (one, in this step)",
    "run_loop: change_set names no change set that passed its checks in this experiment",
)


@then("the row of the move chosen after two refused proposals holds them, and no other row any")
def proposals_refused(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    """B160.71: the proposals are on their move's row and are no rows of their own."""
    rows = [r for r in _moves(record) if "refused_proposals" in r[5]]
    assert [(r[1], r[2], r[3]) for r in rows] == [(1, 2, "observe")]
    assert rows[0][5]["refused_proposals"] == list(PROPOSALS)
    assert len(_moves(record)) == len(ctx.of(MoveMade))


@then("the refused move's row holds why it was refused")
def refused(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    rows = [r for r in _moves(record) if "refused" in r[5]]
    assert [(r[1], r[2], r[3]) for r in rows] == [(1, 1, "trial")]
    assert "names no change set" in rows[0][5]["refused"]
    assert rows[0][5]["arguments"] == {"change_set": "abcdef123456"}


def _runs(record: Postgres) -> list[tuple[Any, ...]]:  # noqa: F811
    with record.admin() as connection:
        return connection.execute(
            "SELECT experiment, experiment_run, strategy, ended_because, loops, hours, tokens, "
            "started_at, ended_at FROM harness.experiment_runs ORDER BY experiment_run"
        ).fetchall()


@then(
    '"harness.experiment_runs" holds experiment run 1 on strategy 1 and experiment run 2 on '
    "strategy 2"
)
def strategies(record: Postgres) -> None:  # noqa: F811
    assert [(r[0], r[1], r[2]) for r in _runs(record)] == [(NAME, 1, 1), (NAME, 2, 2)]


@then("each holds why it ended, its loop, its clock's hours and its moves' tokens")
def ended(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    rows = _runs(record)
    for row, end in zip(rows, ctx.of(ExperimentRunEnded), strict=True):
        made = [m.move for m in ctx.of(MoveMade) if m.experiment_run == end.experiment_run]
        assert row[3] == end.reason
        assert row[4] == 1
        # B159.110: the working time of the experiment run's loop by its clock, from its
        # run's first event to its stop.
        (log,) = [log for _, log in ctx.logs if any(e.payload == end for e in log)]
        started, ended_at, hours = run_clock({"loop": ticks(log)})
        assert row[5] == pytest.approx(hours)  # pyright: ignore[reportUnknownMemberType]
        assert row[6] == sum(m.tokens + (m.chosen_tokens or 0) for m in made)
        assert (row[7], row[8]) == (started, ended_at) == (log[0].at, log[-1].at)


@then('"harness.records" holds the review with its verdict, answering the diagnosis')
def review(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    (found,) = ctx.of(ReviewRecorded)
    (row,) = [r for r in _rows(record, "records") if r[1] == "review"]
    assert (row[0], row[2], row[3], row[4]) == (found.record, NAME, 1, 1)
    assert row[5] == [found.review.of]
    assert row[7] == found.review.verdict
    assert row[8] == found.review.model_dump(mode="json")
    kinds = {r[0]: r[1] for r in _rows(record, "records")}
    assert kinds[found.review.of] == "diagnosis"


@then("the records, the moves and the experiment runs are the same as before")
def same(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    for table in TABLES:
        assert ctx.before[table], table
        assert _rows(record, table) == ctx.before[table], table
