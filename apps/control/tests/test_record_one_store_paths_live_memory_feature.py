"""The B150.51 scenarios of features/record_one_store_paths.feature on in-memory stores
(design note 150 §8). Offline. The steps are `live_store_steps`'s; the Postgres suite runs the
same ones."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from pytest_bdd import scenario

from habitat_control.shell.memory import memory_stores

from .live_store_steps import *  # noqa: F403
from .live_store_steps import OnStore, memory_on_store

FEATURE = "record_one_store_paths.feature"


@pytest.fixture
def on_store(tmp_path: Path) -> Iterator[OnStore]:
    yield from memory_on_store(memory_stores(), tmp_path / "data")


@scenario(FEATURE, "B150.51 The live control serves the followed run from the store")
def test_live_control_serves_the_followed_run() -> None:
    pass


@scenario(FEATURE, "B150.51 A person's answer and a decision land in the store")
def test_answer_and_decision_land_in_the_store() -> None:
    pass
