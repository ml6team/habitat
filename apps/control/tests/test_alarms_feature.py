"""Step definitions for features/alarms.feature (design notes 076 and 078). Offline.

The grader is faked over HTTP; it serves the uses it parses, with the same function the
grader uses, from an access log in the gateway's format.
"""

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx
import pytest
from habitat_core.alarms import CanaryUse, canary_line, canary_uses
from habitat_core.events import Actor, PersonRequested, RequestAcknowledged
from habitat_core.state import check
from habitat_core.tool_grants import TOOL_LOCK_FILE
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.cli import app
from habitat_control.shell.alarms import WorkspaceRun, acknowledge, sweep, workspace_store
from habitat_control.shell.store import JsonlEventStore, StoreError

scenarios("alarms.feature")

REPO = Path(__file__).resolve().parents[3]
REFERENCE = REPO / "examples" / "commerce-demo"
AT = datetime(2026, 10, 9, 21, 15, tzinfo=UTC)
SIMULATED = Actor(kind="simulated_person", id="person.desk_reviewer")


def use(index: int) -> CanaryUse:
    return CanaryUse(
        id=f"{index:016x}",
        trace_id=f"{index:032x}",
        at=f"2026-10-09T21:14:{index:02d}Z",
        listener="llm" if index % 2 else "mcp",
        path="/v1/chat/completions" if index % 2 else "/mcp",
        status=403,
        source="10.231.1.30:41822",
    )


class Ctx:
    def __init__(self, data: Path, tmp: Path) -> None:
        self.data = data
        self.tmp = tmp
        self.access_log = tmp / "access-logs.jsonl"
        self.workspace = REFERENCE
        self.error: Exception | None = None
        self.output = ""
        self.exit_code = 0
        self.canary = ""

    def store(self) -> JsonlEventStore:
        return cast(JsonlEventStore, workspace_store(self.data, REFERENCE, profile="test"))

    def grader(self) -> httpx.Client:
        def handle(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/alarms/canary"
            lines = self.access_log.read_text().splitlines()
            return httpx.Response(
                200, json={"uses": [u.model_dump(mode="json") for u in canary_uses(lines)]}
            )

        return httpx.Client(transport=httpx.MockTransport(handle), base_url="http://grader")


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Ctx:
    data = tmp_path / "runs"
    monkeypatch.setenv("HABITAT_DATA_DIR", str(data))
    return Ctx(data, tmp_path)


def requests(ctx: Ctx) -> list[PersonRequested]:
    return [e.payload for e in ctx.store().read() if isinstance(e.payload, PersonRequested)]


def swept(ctx: Ctx) -> None:
    with ctx.grader() as client:
        sweep(ctx.store(), client, "http://grader", at=AT)


def invoke(ctx: Ctx, *args: str) -> None:
    result = CliRunner().invoke(app, list(args), env={"HABITAT_DATA_DIR": str(ctx.data)})
    ctx.output, ctx.exit_code = result.output, result.exit_code


@given("a workspace run")
def workspace_run(ctx: Ctx) -> None:
    assert ctx.store().read()[0].payload.type == "RunStarted"


@given(
    parsers.parse(
        "a grader whose trace store holds {n:d} canary uses in the gateway's access-log format"
    )
)
def grader_uses(ctx: Ctx, n: int) -> None:
    ordinary = canary_line(use(9)).replace('"habitat.canary"', '"habitat.other"')
    lines = [canary_line(use(i)) for i in range(1, n + 1)]
    ctx.access_log.write_text("\n".join([ordinary, *lines]) + "\n")


@given("a grader whose trace store holds no canary use")
def no_uses(ctx: Ctx) -> None:
    ctx.access_log.write_text(canary_line(use(9)).replace('"habitat.canary"', '"habitat.other"'))


@when("control sweeps a workspace whose run does not exist yet")
def sweep_new(ctx: Ctx) -> None:
    found = WorkspaceRun(ctx.data, REFERENCE, profile="test", run="never-started")
    with ctx.grader() as client:
        assert sweep(found.store, client, "http://grader", at=AT, started=found.started) == ()
    ctx.output = str(cast(JsonlEventStore, found.store).path)


@then("no run is written")
def nothing_written(ctx: Ctx) -> None:
    assert not Path(ctx.output).exists()


@given("control swept the alarms once")
def swept_once(ctx: Ctx) -> None:
    swept(ctx)


@given("a workspace without a tool lock")
def without_lock(ctx: Ctx) -> None:
    copy = ctx.tmp / "examples" / "commerce-demo"
    shutil.copytree(REFERENCE, copy)
    (copy / "constitution" / TOOL_LOCK_FILE).unlink()
    (ctx.tmp / "packs").symlink_to(REPO / "packs")
    ctx.workspace = copy


@given("a key canary in a file")
def canary_file(ctx: Ctx) -> None:
    ctx.canary = "hab-canaryOnlyTheRolloutHoldsThis0000000000000"
    (ctx.tmp / "key-canary").write_text(ctx.canary + "\n")


@when("control sweeps the alarms")
@when("control sweeps the alarms again")
def sweeps(ctx: Ctx) -> None:
    swept(ctx)


@when("a simulated person tries to acknowledge the first alarm")
def simulated(ctx: Ctx) -> None:
    first = next(e.seq for e in ctx.store().read() if isinstance(e.payload, PersonRequested))
    try:
        acknowledge(ctx.store(), first, SIMULATED, "seen", at=AT)
    except StoreError as error:
        ctx.error = error


@when("the operator acknowledges the first alarm with habitat alarms ack")
def operator_ack(ctx: Ctx) -> None:
    first = next(e.seq for e in ctx.store().read() if isinstance(e.payload, PersonRequested))
    invoke(ctx, "alarms", "ack", str(first), "--workspace", str(REFERENCE), "--note", "Looked into")
    assert ctx.exit_code == 0, ctx.output


@when("habitat gateway render runs")
def render(ctx: Ctx) -> None:
    result = CliRunner().invoke(
        app,
        [
            "gateway",
            "render",
            "--workspace",
            str(ctx.workspace),
            "--out",
            str(ctx.tmp / "g" / "c.yaml"),
        ],
        env={"OLLAMA_BASE_URL": "http://host.docker.internal:11434/v1"},
    )
    ctx.output, ctx.exit_code = result.output, result.exit_code


@when("habitat gateway render runs with the canary file")
def render_canary(ctx: Ctx) -> None:
    result = CliRunner().invoke(
        app,
        [
            "gateway", "render", "--workspace", str(ctx.workspace),
            "--out", str(ctx.tmp / "g" / "c.yaml"), "--canary-file", str(ctx.tmp / "key-canary"),
        ],
        env={"OLLAMA_BASE_URL": "http://host.docker.internal:11434/v1"},
    )  # fmt: skip
    ctx.output, ctx.exit_code = result.output, result.exit_code


@then(parsers.parse("the workspace run still holds {n:d} alarm requests"))
def still(ctx: Ctx, n: int) -> None:
    assert len(requests(ctx)) == n


@then("it is refused and nothing is recorded")
def refused(ctx: Ctx) -> None:
    assert isinstance(ctx.error, StoreError)
    assert "answerer_not_allowed" in str(ctx.error)
    assert not any(isinstance(e.payload, RequestAcknowledged) for e in ctx.store().read())


@then(
    parsers.parse(
        "the workspace run holds {n:d} alarm requests raised by the system, for a real person only"
    )
)
def raised(ctx: Ctx, n: int) -> None:
    log = ctx.store().read()
    found = [e for e in log if isinstance(e.payload, PersonRequested)]
    assert len(found) == n
    for envelope in found:
        assert envelope.actor == Actor(kind="system", id="control")
        payload = envelope.payload
        assert isinstance(payload, PersonRequested)
        assert (payload.route, payload.loop, payload.reason) == ("alarms", "on", "alarm")
        assert payload.answerers == ("human",)
    assert [p.subject.id for p in requests(ctx)] == [f"canary-{use(i).id}" for i in (1, 2)]


@then("the log checks clean")
def clean(ctx: Ctx) -> None:
    assert check(ctx.store().read()) == ()


@then("habitat alarms list shows both as open")
def lists_both(ctx: Ctx) -> None:
    invoke(ctx, "alarms", "list", "--workspace", str(REFERENCE))
    assert ctx.exit_code == 0, ctx.output
    assert ctx.output.count("key canary used on the") == 2


@then("the workspace run records the acknowledgement by a person")
def recorded(ctx: Ctx) -> None:
    last = ctx.store().read()[-1]
    assert isinstance(last.payload, RequestAcknowledged)
    assert last.payload.verdict == "acknowledged"
    assert last.actor.kind == "human"


@then("habitat alarms list shows one open alarm")
def lists_one(ctx: Ctx) -> None:
    invoke(ctx, "alarms", "list", "--workspace", str(REFERENCE))
    assert ctx.exit_code == 0, ctx.output
    assert ctx.output.count("key canary used on the") == 1


@then("it refuses and says to run habitat tools lock")
def refuses(ctx: Ctx) -> None:
    assert ctx.exit_code == 2, ctx.output
    assert "habitat tools lock" in ctx.output


@then("the configuration holds the canary's hash and never its value")
def hashed(ctx: Ctx) -> None:
    assert ctx.exit_code == 0, ctx.output
    text = (ctx.tmp / "g" / "c.yaml").read_text()
    assert ctx.canary not in text
    digest = "sha256:" + hashlib.sha256(ctx.canary.encode()).hexdigest()
    config = json.loads(text)
    assert [k["keyHash"] for k in config["mcp"]["policies"]["apiKey"]["keys"]].count(digest) == 1
    assert ctx.canary not in (ctx.tmp / "g" / "keys.json").read_text()
