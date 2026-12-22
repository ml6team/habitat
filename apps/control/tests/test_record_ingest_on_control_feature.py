"""Step definitions for features/record_ingest_on_control.feature (design note 150 §7)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pytest_bdd import given, scenarios, then, when

from habitat_control.api import create_app
from habitat_control.shell.ingest import INGEST_PATH, mount_ingest
from habitat_control.shell.memory import MemoryTraceRecord

from .port_steps import EPISODE, EPISODE_RUN

scenarios("record_ingest_on_control.feature")

SPANS = Path(__file__).parent / "fixtures" / "record" / "episode-spans.jsonl"
TOKEN = "hab-ingest-test"


class Ctx:
    def __init__(self) -> None:
        self.record = MemoryTraceRecord()
        self.client: TestClient | None = None
        self.status: int | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("control's app with no ingest mounted")
def _bare(ctx: Ctx) -> None:
    ctx.client = TestClient(create_app((), web_dir=None))


@given("control's app with the ingest mounted on a trace record")
def _mounted(ctx: Ctx, tmp_path: Path) -> None:
    # As the stack serves it: with the built pages mounted at the root.
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    app = create_app((), web_dir=tmp_path)
    assert mount_ingest(app, ctx.record, {}, token=TOKEN)
    ctx.client = TestClient(app)


def _post(ctx: Ctx, headers: dict[str, str]) -> None:
    assert ctx.client is not None
    body = SPANS.read_text(encoding="utf-8").splitlines()[0]
    answer = ctx.client.post(
        INGEST_PATH, content=body, headers={"content-type": "application/json", **headers}
    )
    ctx.status = answer.status_code


@when("the collector posts a batch of spans to the ingest's address")
@when("the collector posts a batch of spans to the ingest's address without its token")
def _without(ctx: Ctx) -> None:
    _post(ctx, {})


@when("the collector posts a batch of spans to the ingest's address with its token")
def _with(ctx: Ctx) -> None:
    _post(ctx, {"authorization": f"Bearer {TOKEN}"})


def _written(ctx: Ctx) -> int:
    return len(ctx.record.calls(EPISODE_RUN, EPISODE))


@then("the answer is 405 and nothing is written")
def _refused(ctx: Ctx) -> None:
    assert ctx.status == 405
    assert _written(ctx) == 0


@then("the answer is 401 and nothing is written")
def _unauthorised(ctx: Ctx) -> None:
    assert ctx.status == 401
    assert _written(ctx) == 0


@then("the answer is 200 and the spans are in the trace record")
def _stored(ctx: Ctx) -> None:
    assert ctx.status == 200
    assert _written(ctx) > 0


@given("the built pages are served at the root")
def _pages(ctx: Ctx) -> None:
    assert ctx.client is not None
    assert ctx.client.get("/").status_code == 200
