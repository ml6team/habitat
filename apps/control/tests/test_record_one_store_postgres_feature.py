"""features/record_one_store.feature on a throwaway Postgres 17 (design note 150 §8,
amendment of 20 Nov 2026). `docker`: `pg_support`'s server. The steps are `one_store_steps`'s."""

from pathlib import Path

import pytest
from pytest_bdd import scenarios

from habitat_control.shell.pg import stores_on

from .one_store_steps import *  # noqa: F403
from .one_store_steps import Chosen
from .pg_support import Postgres, postgres, record  # noqa: F401

pytestmark = pytest.mark.docker
scenarios("record_one_store.feature")


@pytest.fixture
def chosen(record: Postgres, tmp_path: Path) -> Chosen:  # noqa: F811
    return Chosen(
        name="postgres",
        make=lambda clock: stores_on(record.database(), clock),
        data_dir=tmp_path / "data",
    )
