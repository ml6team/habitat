"""The B150.51 scenarios of features/record_one_store_paths.feature on Postgres (design note
150 §8). `docker`: a throwaway Postgres 17 (`pg_support`), chosen as a stack chooses it:
`HABITAT_STORE=postgres` and the database's address in control's environment. The steps are
`live_store_steps`'s."""

from pathlib import Path

import pytest
from pytest_bdd import scenario

from .live_store_steps import *  # noqa: F403
from .live_store_steps import OnStore
from .pg_support import Postgres, postgres, record  # noqa: F401

pytestmark = pytest.mark.docker
FEATURE = "record_one_store_paths.feature"


@pytest.fixture
def on_store(record: Postgres, tmp_path: Path) -> OnStore:  # noqa: F811
    return OnStore(
        name="postgres",
        stores=record.stores(),
        environ=record.environ(),
        data_dir=tmp_path / "data",
    )


@scenario(FEATURE, "B150.51 The live control serves the followed run from the store")
def test_live_control_serves_the_followed_run() -> None:
    pass


@scenario(FEATURE, "B150.51 A person's answer and a decision land in the store")
def test_answer_and_decision_land_in_the_store() -> None:
    pass
