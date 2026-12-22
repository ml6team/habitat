"""The scenario "B150.52 A learning loop's lab plays through the store" of
features/record_one_store_paths.feature on in-memory stores, the only place the run lives
(design note 150 §8, amendment of 20 Nov 2026). Offline. The stores are the settings' own and
are put at the scenario's data directory, so a path that looks the store up by its data
directory finds them too. The steps are `lab_store_steps`'s; the Postgres suite runs the
same."""

import dataclasses
from contextlib import AbstractContextManager
from pathlib import Path

import pytest
from pytest_bdd import scenario

from habitat_control.shell.memory import memory_stores
from habitat_control.shell.runner import Settings
from habitat_control.shell.stores import injected

from .lab_store_steps import *  # noqa: F403
from .lab_store_steps import LabOnStore


@scenario("record_one_store_paths.feature", "B150.52 A learning loop's lab plays through the store")
def test_learning_loop_lab_through_the_store() -> None:
    pass


@pytest.fixture
def lab_on_store() -> LabOnStore:
    stores = memory_stores()

    def settings(found: Settings) -> Settings:
        return dataclasses.replace(found, record=stores)

    def at(data_dir: Path) -> AbstractContextManager[object]:
        return injected(data_dir, stores)

    return LabOnStore(name="memory", stores=stores, settings=settings, at=at)
