"""Shared fixtures of the dataset's tests. The `docker` ones need a Docker engine and run
with `pytest -m docker`; the rest are offline."""

from pathlib import Path

import pytest

from habitat_dataset.shell.load import Written, load

from .pg import Environment, Server, lab, server

REPO = Path(__file__).resolve().parents[3]
SUPPORT_DESK = REPO / "fixtures" / "exports" / "support-desk"
SEED = 1

__all__ = ["REPO", "SEED", "SUPPORT_DESK", "Loaded", "lab", "loaded", "server"]


class Loaded:
    """The synthetic export, loaded once a session into the second environment's database."""

    def __init__(self, environment: Environment, written: Written) -> None:
        self.environment = environment
        self.written = written


def load_support_desk(environment: Environment) -> Written:
    return load(
        SUPPORT_DESK, environment.database("control"), environment.database("tracker"), seed=SEED
    )


@pytest.fixture(scope="session")
def loaded(server: Server) -> Loaded:
    return Loaded(server.export, load_support_desk(server.export))
