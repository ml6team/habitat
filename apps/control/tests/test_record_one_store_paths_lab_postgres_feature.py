"""The scenario "B150.52 A learning loop's lab plays through the store" of
features/record_one_store_paths.feature on a throwaway Postgres 17 (design note 150 §8,
amendment of 20 Nov 2026). `docker`: `pg_support`'s server, chosen as a stack chooses it:
`HABITAT_STORE=postgres` and the database's address in the settings and in the process's
environment, so a path that looks the store up by its data directory finds it too. The steps
are `lab_store_steps`'s."""

import dataclasses
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

import pytest
from pytest_bdd import scenario

from habitat_control.shell.runner import Settings

from .lab_store_steps import *  # noqa: F403
from .lab_store_steps import LabOnStore
from .pg_support import Postgres, postgres, record  # noqa: F401

pytestmark = pytest.mark.docker


@scenario("record_one_store_paths.feature", "B150.52 A learning loop's lab plays through the store")
def test_learning_loop_lab_through_the_store() -> None:
    pass


@pytest.fixture
def lab_on_store(record: Postgres, monkeypatch: pytest.MonkeyPatch) -> LabOnStore:  # noqa: F811
    def settings(found: Settings) -> Settings:
        return dataclasses.replace(found, environ={**found.environ, **record.environ()})

    @contextmanager
    def named(_: Path) -> Iterator[object]:
        for key, value in record.environ().items():
            monkeypatch.setenv(key, value)
        yield None

    def at(data_dir: Path) -> AbstractContextManager[object]:
        return named(data_dir)

    return LabOnStore(name="postgres", stores=record.stores(), settings=settings, at=at)
