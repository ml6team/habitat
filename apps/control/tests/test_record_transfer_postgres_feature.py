"""features/record_transfer.feature on the Postgres store (design note 150 §8). `docker`: a
throwaway Postgres 17 (`pg_support`). The steps are `transfer_steps`'s. An import into
Postgres also derives the record's tables (B150.16) and keeps the ledgers (B150.31)."""

from datetime import timedelta
from typing import Any

import pytest
from habitat_core.events import (
    EpisodeStarted,
    JourneyStarted,
    Log,
    append,
)
from pytest_bdd import scenarios

from habitat_control.shell.pg import PgLedgers, PgRuns

from .pg_support import Postgres, postgres, record  # noqa: F401
from .port_steps import LOOP, SYSTEM, T0, recorded_log
from .transfer_steps import *  # noqa: F403
from .transfer_steps import Target

pytestmark = pytest.mark.docker
scenarios("record_transfer.feature")


@pytest.fixture
def target(record: Postgres) -> Target:  # noqa: F811
    ledgers = PgLedgers(record.database())

    def tamper(run: str, seq: int) -> None:
        with record.admin() as connection:
            connection.execute(
                "UPDATE record.events SET line = replace(line, %s, %s) WHERE run = %s AND seq = %s",
                ('"seed":0', '"seed":7', run, seq),
            )

    return Target(
        name="postgres",
        stores=record.stores(),
        ledgers=ledgers,
        tamper=tamper,
        usage=ledgers.usage,
        round=ledgers.round,
        derived=lambda: derived_cases_in(record),
    )


def _rows(found: Postgres, query: str, *parameters: object) -> list[tuple[Any, ...]]:
    with found.admin() as connection:
        return connection.execute(query, parameters).fetchall()  # type: ignore[arg-type]


def derived_cases_in(record: Postgres) -> None:  # noqa: F811
    rows = _rows(
        record,
        "SELECT e.journey, e.case_id, c.process IS NOT NULL FROM record.episodes e "
        "JOIN record.cases c USING (run, case_id) WHERE e.run = %s",
        LOOP,
    )
    assert rows
    journeys = [(j, case) for j, case, _ in rows if j is not None]
    assert journeys
    assert all(case.startswith(f"{j}#") for j, case in journeys)
    assert all(is_journey for j, _, is_journey in rows if j is not None)
    started = _rows(
        record,
        "SELECT count(*) FROM record.events WHERE run = %s AND type = 'JourneyStarted'",
        LOOP,
    )
    assert len({case for _, case in journeys}) == started[0][0]


def _twice() -> Log:
    """A log that plays one journey twice, as after an adoption and after a withdrawal: the
    recorded loop's start, its first journey with its visits, and the same again."""
    recorded = recorded_log("loop-1.events.jsonl")
    first = next(e for e in recorded if isinstance(e.payload, JourneyStarted))
    journey = first.payload.journey  # type: ignore[union-attr]
    visits = [
        e.payload
        for e in recorded
        if isinstance(e.payload, EpisodeStarted) and e.payload.journey == journey
    ][:2]
    log: Log = ()
    payloads = [recorded[0].payload, first.payload, *visits, first.payload, *visits]
    for n, payload in enumerate(payloads):
        if isinstance(payload, EpisodeStarted):
            payload = payload.model_copy(update={"episode_id": f"visit-{n}", "session": None})
        log = append(log, run="twice", at=T0 + timedelta(minutes=n), actor=SYSTEM, payload=payload)
    return log


def test_b150_16_a_journey_played_twice_in_a_run_is_two_cases(record: Postgres) -> None:  # noqa: F811
    log = _twice()
    runs = record.stores().runs
    assert isinstance(runs, PgRuns)
    runs.create("twice").extend(log)
    rows = _rows(
        record,
        "SELECT case_id, array_agg(episode ORDER BY step), array_agg(step ORDER BY step) "
        "FROM record.episodes WHERE run = 'twice' GROUP BY case_id ORDER BY min(started_seq)",
    )
    journey = log[1].payload.journey  # type: ignore[union-attr]
    assert [(case, steps) for case, _, steps in rows] == [
        (f"{journey}#1", [0, 1]),
        (f"{journey}#4", [0, 1]),
    ]
    assert [episodes for _, episodes, _ in rows] == [
        ["visit-2", "visit-3"],
        ["visit-5", "visit-6"],
    ]
    assert _rows(record, "SELECT count(*) FROM record.cases WHERE run = 'twice'") == [(2,)]
