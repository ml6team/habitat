"""features/record_transfer.feature on the in-memory stores (design note 150 §8). Offline. The
steps are `transfer_steps`'s; the Postgres suite runs the same ones."""

import pytest
from habitat_core.events import ClockAdvanced
from pytest_bdd import scenarios

from habitat_control.shell.memory import MemoryRuns, memory_stores

from .transfer_steps import *  # noqa: F403
from .transfer_steps import Target

scenarios("record_transfer.feature")


@pytest.fixture
def target() -> Target:
    stores = memory_stores()
    runs = stores.runs
    assert isinstance(runs, MemoryRuns)

    def tamper(run: str, seq: int) -> None:
        store = runs.create(run)
        log = store.read()
        changed = log[seq].model_copy(update={"payload": ClockAdvanced(minute=4242)})
        store._log = (*log[:seq], changed, *log[seq + 1 :])  # pyright: ignore[reportPrivateUsage]

    return Target(name="memory", stores=stores, tamper=tamper)
