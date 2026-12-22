"""Step definitions for features/adapters.feature (design note 163 §8): a person approves or
refuses an adapter version at their desk, through the page's routes. The intake's rows are
held in memory; the run `intake` is a file store's."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.adapter_states import INTAKE_RUN
from habitat_core.events import Actor, AdapterApproved, AdapterRefused
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.api import create_app
from habitat_control.shell.adapter_desk import AdapterDesk
from habitat_control.shell.approvals import PERSON_HEADER
from habitat_control.shell.files import file_stores
from habitat_control.shell.store import StoreError

scenarios("adapters.feature")

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
TOKEN = "a-person-token"
PERSON = Actor(kind="human", id="ada")
DIGEST = "sha256:" + "d" * 64
REPORT = "sha256:" + "e" * 64


class Rows:
    """The intake's rows as control reads them."""

    def __init__(self, environment: str) -> None:
        self._environment = environment
        self.saved: list[dict[str, Any]] = []
        self.made: list[dict[str, Any]] = []

    def environment(self) -> str:
        return self._environment

    def adapters(self) -> Sequence[Mapping[str, Any]]:
        return self.saved

    def reports(self) -> Sequence[Mapping[str, Any]]:
        return self.made


class Ctx:
    def __init__(self, data: Path) -> None:
        self.stores = file_stores(data)
        self.rows = Rows("habitat_export")
        self.desk = AdapterDesk(self.rows, self.stores.runs, TOKEN, PERSON, lambda: NOW)
        self.client = TestClient(create_app(web_dir=None, adapters=self.desk))
        self.response: Any = None
        self.before = 0

    def log(self) -> tuple[Any, ...]:
        store = self.stores.runs.log(INTAKE_RUN)
        return () if store is None else store.read()


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('an adapter version proposed in the environment "{environment}"'))
def _(ctx: Ctx, environment: str) -> None:
    ctx.rows = Rows(environment)
    ctx.desk = AdapterDesk(ctx.rows, ctx.stores.runs, TOKEN, PERSON, lambda: NOW)
    ctx.client = TestClient(create_app(web_dir=None, adapters=ctx.desk))
    ctx.rows.saved.append(
        {"digest": DIGEST, "adapter": "foundry-eval", "version": 2, "saved_at": NOW,
         "saved_by": "intake"}
    )  # fmt: skip
    ctx.rows.made.append(
        {"digest": REPORT, "adapter": DIGEST, "source": "foundry-2026-11",
         "report": {"passed": True, "unread": []}, "made_at": NOW, "made_by": "intake"}
    )  # fmt: skip
    listed = ctx.client.get("/api/adapters").json()
    assert [(a["adapter"], a["state"]) for a in listed["adapters"]] == [
        ("foundry-eval", "proposed")
    ]


@given("no proposal")
def _(ctx: Ctx) -> None:
    ctx.before = len(ctx.log())


def _decide(ctx: Ctx, digest: str, action: str, reason: str) -> None:
    ctx.before = len(ctx.log())
    ctx.response = ctx.client.post(
        f"/api/adapters/{digest}/{action}", json={"reason": reason}, headers={PERSON_HEADER: TOKEN}
    )


@when(parsers.parse('a person approves it with the reason "{reason}"'))
def _(ctx: Ctx, reason: str) -> None:
    _decide(ctx, DIGEST, "approve", reason)


@when(parsers.parse('a person refuses it with the reason "{reason}"'))
def _(ctx: Ctx, reason: str) -> None:
    _decide(ctx, DIGEST, "refuse", reason)


@when(parsers.parse('a person approves the digest "{digest}"'))
def _(ctx: Ctx, digest: str) -> None:
    _decide(ctx, digest, "approve", "looks fine")


def _last(ctx: Ctx, kind: type) -> Any:
    found = [e for e in ctx.log() if isinstance(e.payload, kind)]
    assert len(found) == 1
    return found[0]


@then("AdapterApproved records the person, the digest, the environment and the reason")
def _(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    event = _last(ctx, AdapterApproved)
    assert (event.actor.kind, event.actor.id) == ("human", "ada")
    payload = event.payload
    assert (payload.adapter, payload.version, payload.digest) == ("foundry-eval", 2, DIGEST)
    assert payload.environment == "habitat_export"
    assert payload.reason == "read the report and five cases"


@then("AdapterRefused records the person, the digest and the reason")
def _(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    event = _last(ctx, AdapterRefused)
    assert (event.actor.id, event.payload.digest) == ("ada", DIGEST)
    assert event.payload.reason == "drops tool results"


@then(parsers.parse("the adapters list shows the version {state}"))
def _(ctx: Ctx, state: str) -> None:
    listed = ctx.client.get("/api/adapters").json()
    (found,) = listed["adapters"]
    assert (found["state"], found["decided_by"], found["report_digest"]) == (state, "ada", REPORT)
    assert found["report"] == {"passed": True, "unread": []}


@then("it is refused: the version was not proposed")
def _(ctx: Ctx) -> None:
    assert ctx.response.status_code == 404, ctx.response.text


@then("nothing is recorded")
def _(ctx: Ctx) -> None:
    assert len(ctx.log()) == ctx.before


@then("AdapterApproved and AdapterRefused may be recorded by a person only")
def _(ctx: Ctx) -> None:
    store = ctx.stores.runs.create(INTAKE_RUN)
    for kind in (AdapterApproved, AdapterRefused):
        event = kind(
            adapter="foundry-eval", version=2, digest=DIGEST, environment="habitat_export",
            reason="an agent may not",
        )  # fmt: skip
        with pytest.raises((StoreError, ValueError), match="human"):
            store.append(event, Actor(kind="agent", id="intake"), NOW)
    without = ctx.client.post(f"/api/adapters/{DIGEST}/approve", json={"reason": "no token"})
    assert without.status_code == 401
