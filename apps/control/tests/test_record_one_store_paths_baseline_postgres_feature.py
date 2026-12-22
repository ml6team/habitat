"""The scenario "B150.52 A baseline condition is measured through the store" of
features/record_one_store_paths.feature on a throwaway Postgres 17 (design note 150 §8,
amendment of 20 Nov 2026). `docker`: `pg_support`'s server, chosen as a stack chooses it:
`HABITAT_STORE=postgres` and the database's address in the settings. The steps are
`baseline_store_steps`'s."""

import dataclasses
from contextlib import nullcontext

import pytest
from pytest_bdd import scenario

from habitat_control.shell.runner import Settings

from .baseline_store_steps import *  # noqa: F403
from .baseline_store_steps import OnStore
from .pg_support import Postgres, postgres, record  # noqa: F401

pytestmark = pytest.mark.docker


@scenario(
    "record_one_store_paths.feature", "B150.52 A baseline condition is measured through the store"
)
def test_baseline_condition_through_the_store() -> None:
    pass


@pytest.fixture
def on_store(record: Postgres) -> OnStore:  # noqa: F811
    def settings(found: Settings) -> Settings:
        return dataclasses.replace(found, environ={**found.environ, **record.environ()})

    return OnStore(
        name="postgres", stores=record.stores(), settings=settings, at=lambda _: nullcontext()
    )
