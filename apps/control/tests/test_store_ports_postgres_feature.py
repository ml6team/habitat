"""features/store_ports.feature on the Postgres adapters (design note 150 §7). `docker`: a
throwaway Postgres 17 (`pg_support`). The steps are `port_steps`'s; every adapter's suite runs
the same ones."""

from collections.abc import Sequence
from datetime import datetime, timedelta

import pytest
from habitat_core.events import Envelope
from pytest_bdd import scenarios

from habitat_control.ports import Stores
from habitat_control.shell.pg import PgLeases, PgRuns

from .pg_support import Postgres, postgres, record  # noqa: F401
from .port_steps import *  # noqa: F403
from .port_steps import T0, Adapters

pytestmark = pytest.mark.docker
scenarios("store_ports.feature")


def _postgres(found: Postgres) -> Adapters:
    database = found.database()
    stores: Stores = found.stores()
    runs = stores.runs
    assert isinstance(runs, PgRuns)
    now = [T0]

    def clock() -> datetime:
        return now[0]

    def advance(seconds: float) -> None:
        now[0] += timedelta(seconds=seconds)

    def extend(run: str, envelopes: Sequence[Envelope]) -> None:
        runs.create(run).extend(envelopes)

    def tamper(run: str, seq: int) -> None:
        """A row changed outside control, as the administrator: control's role cannot."""
        with found.admin() as connection:
            changed = connection.execute(
                "UPDATE record.events SET line = replace(line, %s, %s) WHERE run = %s AND seq = %s",
                ('"minute":1', '"minute":4242', run, seq),
            )
            assert changed.rowcount == 1

    return Adapters(
        name="postgres",
        stores=stores,
        create=runs.create,
        extend=extend,
        tamper=tamper,
        leases=PgLeases(database, clock),
        advance=advance,
    )


@pytest.fixture
def adapters(record: Postgres) -> Adapters:  # noqa: F811
    return _postgres(record)
