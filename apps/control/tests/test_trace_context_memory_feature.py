"""features/trace_context.feature on in-memory stores, the only place the run lives (design
note 150 §8, amendment of 20 Nov 2026). Offline. The stores are the episode's settings' own
and are put at the scenario's data directories, so a path that looks the store up by its data
directory finds them too. The steps are `trace_steps`'s; the Postgres suite runs the same."""

import dataclasses
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path

import pytest
from pytest_bdd import scenarios

from habitat_control.ports import Stores
from habitat_control.shell.memory import memory_stores
from habitat_control.shell.runner import Settings
from habitat_control.shell.stores import injected

from .trace_steps import *  # noqa: F403
from .trace_steps import Beside, Outage

scenarios("trace_context.feature")


@pytest.fixture
def beside(tmp_path: Path) -> Iterator[Beside]:
    stores = memory_stores()
    state = {"down": False}
    guarded = Stores(
        runs=Outage(stores.runs, state),  # type: ignore[arg-type]
        archives=Outage(stores.archives, state),  # type: ignore[arg-type]
        artefacts=Outage(stores.artefacts, state),  # type: ignore[arg-type]
        traces=Outage(stores.traces, state),  # type: ignore[arg-type]
        reports=Outage(stores.reports, state),  # type: ignore[arg-type]
        leases=Outage(stores.leases, state),  # type: ignore[arg-type]
    )

    def settings(found: Settings) -> Settings:
        return dataclasses.replace(found, record=guarded)

    with ExitStack() as stack:
        for data_dir in (tmp_path / "runs", tmp_path / "b"):
            stack.enter_context(injected(data_dir, guarded))
        yield Beside(
            name="memory",
            stores=stores,
            settings=settings,
            down=lambda: state.update(down=True),
            up=lambda: state.update(down=False),
            release=stack.close,
        )
