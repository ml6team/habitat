"""features/record_one_store.feature on in-memory stores (design note 150 §8, amendment of
20 Nov 2026). Offline. The steps are `one_store_steps`'s; the Postgres suite runs the same."""

from pathlib import Path

import pytest
from pytest_bdd import scenarios

from habitat_control.shell.memory import memory_stores

from .one_store_steps import *  # noqa: F403
from .one_store_steps import Chosen

scenarios("record_one_store.feature")


@pytest.fixture
def chosen(tmp_path: Path) -> Chosen:
    return Chosen(
        name="memory", make=lambda clock: memory_stores(clock=clock), data_dir=tmp_path / "data"
    )
