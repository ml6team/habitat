"""The adapters' desk on the environment's database (design note 163 §8, B163.32): control's
role reads the intake's versions and reports, records the proposal and a person's decision in
the run `intake`, and the list shows the decision."""

from datetime import UTC, datetime

import pytest
from habitat_core.adapter_states import INTAKE_RUN
from habitat_core.events import Actor, AdapterApproved, AdapterProposed, RunStarted
from psycopg.types.json import Jsonb

from habitat_control.shell.adapter_desk import AdapterAnswer, AdapterDesk, PgIntakeRows

from .pg_support import ENVIRONMENT, Postgres, postgres, record  # noqa: F401

pytestmark = pytest.mark.docker

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
DIGEST = "sha256:" + "d" * 64
REPORT = "sha256:" + "e" * 64


def test_a_proposal_on_the_record_is_listed_approved_and_recorded(
    record: Postgres,  # noqa: F811 (the fixture)
) -> None:
    with record.admin() as connection:
        connection.execute(
            "INSERT INTO intake.adapters (digest, adapter, version, files, saved_at, saved_by) "
            "VALUES (%s, 'foundry-eval', 2, %s, %s, 'intake')",
            (DIGEST, Jsonb({"adapter.yaml": "adapter: foundry-eval"}), NOW),
        )
        connection.execute(
            "INSERT INTO intake.reports (digest, adapter, source, report, made_at, made_by) "
            "VALUES (%s, %s, NULL, %s, %s, 'intake')",
            (REPORT, DIGEST, Jsonb({"passed": True, "unread": []}), NOW),
        )
    stores = record.stores()
    desk = AdapterDesk(
        PgIntakeRows(record.database()), stores.runs, "token", Actor(kind="human", id="ada"),
        lambda: NOW,
    )  # fmt: skip
    listed = desk.view()
    assert listed.environment == ENVIRONMENT
    assert [(v.adapter, v.state, v.report_digest) for v in listed.adapters] == [
        ("foundry-eval", "proposed", REPORT)
    ]
    answered = desk.answer(DIGEST, AdapterAnswer(reason="read the report"), "token", "approved")
    assert not hasattr(answered, "status"), answered
    log = stores.runs.log(INTAKE_RUN)
    assert log is not None
    kinds = [type(e.payload) for e in log.read()]
    assert kinds == [RunStarted, AdapterProposed, AdapterApproved]
    assert desk.view().adapters[0].state == "approved"
