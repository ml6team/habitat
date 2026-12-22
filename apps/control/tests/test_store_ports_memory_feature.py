"""features/store_ports.feature on the in-memory adapters (design note 150 §7). The steps are
`port_steps`'s; every adapter's suite runs the same ones."""

from collections.abc import Sequence
from datetime import datetime, timedelta

import pytest
from habitat_core.events import ClockAdvanced, Envelope
from pytest_bdd import scenarios

from habitat_control.shell.memory import MemoryLeases, MemoryRuns, memory_stores

from .port_steps import *  # noqa: F403
from .port_steps import T0, Adapters

scenarios("store_ports.feature")


def _memory() -> Adapters:
    stores = memory_stores()
    runs = stores.runs
    assert isinstance(runs, MemoryRuns)
    now = [T0]

    def clock() -> datetime:
        return now[0]

    def advance(seconds: float) -> None:
        now[0] += timedelta(seconds=seconds)

    def extend(run: str, envelopes: Sequence[Envelope]) -> None:
        runs.create(run).extend(envelopes)

    def tamper(run: str, seq: int) -> None:
        store = runs.create(run)
        log = store.read()
        changed = log[seq].model_copy(update={"payload": ClockAdvanced(minute=4242)})
        store._log = (*log[:seq], changed, *log[seq + 1 :])  # pyright: ignore[reportPrivateUsage]

    return Adapters(
        name="memory",
        stores=stores,
        create=runs.create,
        extend=extend,
        tamper=tamper,
        leases=MemoryLeases(clock),
        advance=advance,
    )


@pytest.fixture
def adapters() -> Adapters:
    return _memory()
