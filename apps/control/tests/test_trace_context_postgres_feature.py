"""features/trace_context.feature with the Postgres store beside the file store (design note
150 §8, step 1). `docker`: a throwaway Postgres 17 (`pg_support`), chosen as a stack chooses
it: `HABITAT_STORE=postgres` and the database's address in the episode's settings. The steps
are `trace_steps`'s. An outage is the server's own: the role's connections are refused."""

import dataclasses

import pytest
from pytest_bdd import scenarios

from habitat_control.shell.runner import Settings

from .pg_support import CONTROL, Postgres, postgres, record  # noqa: F401
from .trace_steps import *  # noqa: F403
from .trace_steps import Beside

pytestmark = pytest.mark.docker
scenarios("trace_context.feature")


@pytest.fixture
def beside(record: Postgres) -> Beside:  # noqa: F811
    def settings(found: Settings) -> Settings:
        return dataclasses.replace(found, environ={**found.environ, **record.environ()})

    def allow(connect: bool) -> None:
        """The record's database closed to control's role, and its open connections ended:
        what a stopped database looks like to control, without stopping the test's own."""
        with record.admin() as connection:
            connection.execute(
                f"ALTER ROLE {CONTROL} {'LOGIN' if connect else 'NOLOGIN'}"  # type: ignore[arg-type]
            )
            if not connect:
                connection.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE usename = '{CONTROL}'"
                )

    stores = record.stores()
    # The episode's own stores are made from the settings; a first use reaches the database
    # while it is up, as a control that started with it does (B150.7 holds the other case).
    stores.runs.names()
    from habitat_control.shell.pg import database_of

    database_of(record.environ())
    return Beside(
        name="postgres",
        stores=stores,
        settings=settings,
        down=lambda: allow(False),
        up=lambda: allow(True),
    )


@pytest.fixture(autouse=True)
def _login_again(record: Postgres):  # noqa: F811
    yield
    with record.admin() as connection:
        connection.execute(f"ALTER ROLE {CONTROL} LOGIN")  # type: ignore[arg-type]
