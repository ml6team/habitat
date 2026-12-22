"""Step definitions for features/approvals.feature (design note 054). Offline."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from habitat_core.events import ArtefactPromoted, PromotionDeclined
from habitat_core.state import check
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.api import create_app
from habitat_control.cli import app
from habitat_control.shell.approvals import PERSON_HEADER, DecisionDesk
from habitat_control.shell.contexts import operator

from .decision_runs import RUN, RunWriter, decision
from .fake_services import copy_reference, settings_for

scenarios("approvals.feature")

TOKEN = "a-person-only-token"  # pragma: allowlist secret


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.writer: RunWriter | None = None
        self.seq = -1
        self.before = ""
        self.client: TestClient | None = None
        self.status = 0
        self.output = ""
        self.code = 0

    def writer_or_fail(self) -> RunWriter:
        assert self.writer is not None
        return self.writer


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(
    parsers.parse(
        'a workspace run with a supervised recommendation for "{agent}" on the {layer} layer'
    )
)
def recommendation(ctx: Ctx, agent: str, layer: str) -> None:
    ctx.writer = RunWriter(ctx.data, settings_for(ctx.root, ctx.data).workspace)
    ctx.seq = decision(ctx.writer, agent, layer, "promote")  # type: ignore[arg-type]
    ctx.before = ctx.writer.text()


@given(parsers.parse('a workspace run with a gate rejection for "{agent}" on the {layer} layer'))
def rejection(ctx: Ctx, agent: str, layer: str) -> None:
    ctx.writer = RunWriter(ctx.data, settings_for(ctx.root, ctx.data).workspace)
    ctx.seq = decision(ctx.writer, agent, layer, "reject")  # type: ignore[arg-type]
    ctx.before = ctx.writer.text()


@given("control serves it live with a decisions token")
def live(ctx: Ctx) -> None:
    writer = ctx.writer_or_fail()
    desk = DecisionDesk(lambda: writer.path.parent, token=TOKEN, person=operator({}))
    ctx.client = TestClient(create_app(lambda: writer.log(), web_dir=None, decisions=desk))


def post(ctx: Ctx, headers: dict[str, str], run: str = RUN) -> None:
    assert ctx.client is not None
    response = ctx.client.post(
        f"/api/decisions/{ctx.seq}/approve", json={"run": run}, headers=headers
    )
    ctx.status = response.status_code


@when("a client posts an approval to a replay of it")
def post_replay(ctx: Ctx) -> None:
    ctx.client = TestClient(create_app(ctx.writer_or_fail().log(), web_dir=None))
    post(ctx, {PERSON_HEADER: TOKEN})


@when("a client posts an approval without the token")
def post_without(ctx: Ctx) -> None:
    post(ctx, {})


@when("a client posts an approval with another token")
def post_other(ctx: Ctx) -> None:
    post(ctx, {PERSON_HEADER: "not-the-token"})


@when("a client posts an approval with the token for another run")
def post_other_run(ctx: Ctx) -> None:
    post(ctx, {PERSON_HEADER: TOKEN}, run="another-run")


@when("a client posts an approval with the token")
def post_token(ctx: Ctx) -> None:
    post(ctx, {PERSON_HEADER: TOKEN})


def cli(ctx: Ctx, monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.data))
    result = CliRunner().invoke(app, [*args, "--workspace", str(ctx.root)])
    ctx.code, ctx.output = result.exit_code, result.output


@when(parsers.parse('habitat approve runs for "{agent}" on the {layer} layer'))
def approve_cli(ctx: Ctx, monkeypatch: pytest.MonkeyPatch, agent: str, layer: str) -> None:
    cli(ctx, monkeypatch, "approve", "--agent", agent, "--layer", layer)


@when(
    parsers.parse(
        'habitat decline runs for "{agent}" on the {layer} layer with the reason "{reason}"'
    )
)
def decline_cli(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch, agent: str, layer: str, reason: str
) -> None:
    cli(ctx, monkeypatch, "decline", "--agent", agent, "--layer", layer, "--reason", reason)


@when(parsers.parse('habitat approve runs for "{agent}" on the {layer} layer naming that decision'))
def approve_named(ctx: Ctx, monkeypatch: pytest.MonkeyPatch, agent: str, layer: str) -> None:
    cli(ctx, monkeypatch, "approve", "--agent", agent, "--layer", layer, "--decision", str(ctx.seq))


@then(parsers.parse("the answer is {status:d}"))
def answer_status(ctx: Ctx, status: int) -> None:
    assert ctx.status == status


@then("the run's log is unchanged")
def unchanged(ctx: Ctx) -> None:
    assert ctx.writer_or_fail().text() == ctx.before


@then(parsers.parse("it exits {code:d}"))
def exits(ctx: Ctx, code: int) -> None:
    assert ctx.code == code, ctx.output


@then("it exits 1 saying the gate rejected it")
def exits_rejected(ctx: Ctx) -> None:
    assert ctx.code == 1
    assert "the gate rejected" in ctx.output


@then(parsers.parse("the run's log gains {event} by a person and checks clean"))
def gains(ctx: Ctx, event: str) -> None:
    log = ctx.writer_or_fail().log()
    last = log[-1]
    assert last.payload.type == event
    assert last.actor.kind == "human"
    assert isinstance(last.payload, ArtefactPromoted | PromotionDeclined)
    assert last.payload.gate == ctx.seq
    if isinstance(last.payload, PromotionDeclined) and "decline" in ctx.output:
        assert last.payload.reason == "not this week"
    assert check(log) == ()
