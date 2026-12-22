"""Step definitions for features/harness_check_record.feature (design note 162: B162.14,
B162.16, B162.17): the synthetic world's checked loops of the harness, their logs appended to
a throwaway Postgres of the tests' own, and the experiment run's derived row read back."""

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from habitat_core.events import CheckPlayed, Log
from habitat_core.harness_clock import ticks
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.pg import PgEventStore
from habitat_control.shell.pg.derived import run_clock

from .fake_services import copy_reference
from .pg_support import Postgres, postgres, record  # noqa: F401
from .test_harness_check_feature import Ctx as Loops
from .test_harness_check_feature import _fix, _play  # pyright: ignore[reportPrivateUsage]

pytestmark = pytest.mark.docker
scenarios("harness_check_record.feature")


@dataclass
class Ctx:
    logs: list[tuple[str, Log]] = field(default_factory=list[tuple[str, Log]])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _played(ctx: Ctx, tmp_path: Path, breaks: tuple[str, str] | None) -> None:
    loops = Loops(tmp=tmp_path, root=copy_reference(tmp_path))
    loops.harness = {"agents": ["kai", "dev"], "check": {"plays": 5}}
    _fix(loops, "kai", breaks)
    _play(loops, 2)
    ctx.logs = loops.logs
    kinds = [c.kind for _, log in ctx.logs for e in log if isinstance(c := e.payload, CheckPlayed)]
    assert kinds[0] == "end"


@given("two checked loops of the harness, the first adopting a change set for Kai")
def played(ctx: Ctx, tmp_path: Path) -> None:
    _played(ctx, tmp_path, None)


@given(
    "two checked loops of the harness, the first adopting a change set for Kai that breaks "
    "another visit"
)
def played_breaking(ctx: Ctx, tmp_path: Path) -> None:
    _played(ctx, tmp_path, ("travel_abroad", "airline"))


@when(parsers.parse("loop {n:d}'s log is appended to the record"))
def appended(ctx: Ctx, record: Postgres, n: int) -> None:  # noqa: F811
    run, log = ctx.logs[n - 1]
    store = record.stores().runs.create(run)
    for envelope in log:
        store.append(envelope.payload, envelope.actor, envelope.at)


@when("each run's derived rows are rebuilt")
def rebuilt(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    for run, _ in ctx.logs:
        PgEventStore(record.database(), run).rebuild()


@then(parsers.parse('"harness.experiment_runs" holds a verified gain of {points:g} points'))
def gain(record: Postgres, points: float) -> None:  # noqa: F811
    with record.admin() as connection:
        (row,) = connection.execute("SELECT gain_points FROM harness.experiment_runs").fetchall()
    assert row[0] == points


@then("its hours are its loops' working time by their clocks, the end check included")
def hours(ctx: Ctx, record: Postgres) -> None:  # noqa: F811
    with record.admin() as connection:
        (row,) = connection.execute("SELECT hours FROM harness.experiment_runs").fetchall()
    _, _, expected = run_clock({run: ticks(log) for run, log in ctx.logs})
    assert row[0] == pytest.approx(expected)  # pyright: ignore[reportUnknownMemberType]
