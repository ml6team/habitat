"""Step definitions for features/replay.feature (design note 005)."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.baseline import BaselineRef
from habitat_core.events import Actor, ClockAdvanced, Log, TaskQueued, append
from habitat_core.jsonl import Loaded, Rejected, load
from habitat_core.model_view import model_view
from habitat_core.runs import RunsView, judged_configurations, run_card
from habitat_core.state import fold
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.api import create_app, organisation_view
from habitat_control.cli import app as cli
from habitat_control.core.replay import Scheduled, schedule
from habitat_control.core.run_detail import RunDetail, run_detail
from habitat_control.shell.runs import RunCards
from habitat_control.shell.store import load_log

REPO = Path(__file__).resolve().parents[3]
SAMPLE = REPO / "fixtures" / "sample-run" / "events.jsonl"

scenarios("replay.feature")


def sample() -> Loaded:
    loaded = load(SAMPLE.read_text())
    assert isinstance(loaded, Loaded)
    return loaded


def clock_log(minutes: tuple[int, ...], between: int = 0) -> Log:
    """Clock ticks with `between` task events after the first tick."""
    log: Log = ()
    t0 = datetime(2026, 10, 7, tzinfo=UTC)
    actor = Actor(kind="system", id="test")
    for i, minute in enumerate(minutes):
        log = append(
            log,
            run="r",
            at=t0 + timedelta(seconds=len(log)),
            actor=actor,
            payload=ClockAdvanced(minute=minute),
        )
        if i == 0:
            for n in range(between):
                payload = TaskQueued(department="retail", task_id=f"t{n}")
                log = append(
                    log, run="r", at=t0 + timedelta(seconds=len(log)), actor=actor, payload=payload
                )
    return log


class Ctx:
    def __init__(self) -> None:
        self.log_path = SAMPLE
        self.exit_code: int | None = None
        self.output = ""
        self.client: TestClient | None = None
        self.scheduled: tuple[Scheduled, ...] = ()
        self.log: Log = ()
        self.responses: list[int] = []
        self.runs: dict[str, Any] = {}
        self.baselines: dict[str, Any] = {}
        self.organisation: dict[str, Any] = {}
        self.models: dict[str, Any] = {}
        self.workspace: Workspace | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def client(ctx: Ctx) -> TestClient:
    assert ctx.client is not None
    return ctx.client


@given(parsers.parse("a sample log whose event {seq:d} was edited"))
def tampered(ctx: Ctx, tmp_path: Path, seq: int) -> None:
    rows = SAMPLE.read_text().splitlines()
    row = json.loads(rows[seq])
    row["at"] = "2030-01-01T00:00:00Z"
    rows[seq] = json.dumps(row, sort_keys=True, separators=(",", ":"))
    ctx.log_path = tmp_path / "tampered.jsonl"
    ctx.log_path.write_text("\n".join(rows) + "\n")


@when("habitat replay starts on it")
def replay_tampered(ctx: Ctx) -> None:
    result = CliRunner().invoke(cli, ["replay", str(ctx.log_path), "--api-only", "--check-only"])
    ctx.exit_code = result.exit_code
    ctx.output = result.output


@then(parsers.parse("it exits with code {code:d}"))
def exits(ctx: Ctx, code: int) -> None:
    assert ctx.exit_code == code, ctx.output


@then(parsers.parse("the message names seq {seq:d}"))
def names_seq(ctx: Ctx, seq: int) -> None:
    assert f"seq {seq}" in ctx.output


@given("replay is serving the sample log")
def serving(ctx: Ctx) -> None:
    ctx.client = TestClient(create_app(sample().log, web_dir=None))


@given("replay is serving the sample log with a built frontend")
def serving_web(ctx: Ctx, tmp_path: Path) -> None:
    web = tmp_path / "out"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>Habitat</title>")
    ctx.client = TestClient(create_app(sample().log, web_dir=web))
    ctx.log_path = web


@when("a client sends POST, PUT, PATCH and DELETE requests")
def mutate(ctx: Ctx) -> None:
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        for path in ("/api/events", "/api/state", "/", "/anything"):
            ctx.responses.append(client(ctx).request(method, path, json={"x": 1}).status_code)


@then("every answer is 405")
def all_405(ctx: Ctx) -> None:
    assert set(ctx.responses) == {405}


@then("the log is unchanged")
def unchanged(ctx: Ctx) -> None:
    run = client(ctx).get("/api/run").json()
    assert run["events"] == len(sample().log)
    assert run["head"] == sample().state.head


@given("an environment with no keys, no model endpoint and no database")
def bare_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    for name in list(os.environ):
        if name.endswith(("_KEY", "_TOKEN", "_URL")) or name.startswith(
            ("OLLAMA", "DATABASE", "PG")
        ):
            monkeypatch.delenv(name, raising=False)


@when("replay serves the sample log")
def serves_sample(ctx: Ctx, tmp_path: Path) -> None:
    web = tmp_path / "out"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>Habitat</title>")
    ctx.client = TestClient(create_app(sample().log, web_dir=web))


@then("the API answers and the frontend is served")
def answers(ctx: Ctx) -> None:
    assert client(ctx).get("/healthz").json()["mode"] == "replay"
    assert "Habitat" in client(ctx).get("/").text


@when("events after a seq beyond the head are requested")
def beyond(ctx: Ctx) -> None:
    ctx.output = client(ctx).get("/api/events", params={"after": 10_000}).text


@then("the page is empty")
def empty(ctx: Ctx) -> None:
    assert json.loads(ctx.output)["events"] == []


@given(parsers.parse("two clock ticks eight simulated minutes apart"))
def two_ticks(ctx: Ctx) -> None:
    ctx.log = clock_log((10, 18))


@when(parsers.parse("the stream is scheduled at speed {speed:d}"))
def scheduled(ctx: Ctx, speed: int) -> None:
    ctx.scheduled = schedule(ctx.log, speed=speed)


@then("the second tick is sent one real second after the first")
def one_second(ctx: Ctx) -> None:
    assert [s.delay for s in ctx.scheduled] == [0.0, 1.0]


@given("three events between two clock ticks")
def three_between(ctx: Ctx) -> None:
    ctx.log = clock_log((0, 5), between=3)


@then("those three events carry no delay and keep their order")
def no_delay(ctx: Ctx) -> None:
    middle = ctx.scheduled[1:4]
    assert [s.delay for s in middle] == [0.0, 0.0, 0.0]
    assert [s.envelope.seq for s in middle] == [1, 2, 3]
    assert ctx.scheduled[4].delay == 5.0


@when("the state is requested")
def state(ctx: Ctx) -> None:
    ctx.output = client(ctx).get("/api/state").text


@then("it equals the fold of the sample log")
def equals_fold(ctx: Ctx) -> None:
    assert json.loads(ctx.output) == fold(sample().log).model_dump(mode="json")


@when("the OpenAPI document is fetched")
def openapi(ctx: Ctx) -> None:
    ctx.output = client(ctx).get("/openapi.json").text


@then("it documents the run, events, state and stream routes")
def documents_routes(ctx: Ctx) -> None:
    paths = json.loads(ctx.output)["paths"]
    assert {"/api/run", "/api/events", "/api/state", "/api/stream", "/healthz"} <= set(paths)


@then("it includes the envelope and state schemas")
def documents_schemas(ctx: Ctx) -> None:
    schemas = json.loads(ctx.output)["components"]["schemas"]
    assert {"Envelope", "RunState"} <= set(schemas)


@then("the root path serves the frontend's index page")
def serves_index(ctx: Ctx) -> None:
    assert "Habitat" in client(ctx).get("/").text


@then("with api-only the root path answers 404 and the API still answers")
def api_only(ctx: Ctx) -> None:
    api_only_client = TestClient(create_app(sample().log, web_dir=None))
    assert api_only_client.get("/").status_code == 404
    assert api_only_client.get("/api/run").status_code == 200


def test_stream_sends_every_envelope_in_order() -> None:
    log = sample().log
    test_client = TestClient(create_app(log, web_dir=None, sleep=lambda _: None))
    with test_client.websocket_connect("/api/stream?speed=1000&from_seq=600") as socket:
        received = [json.loads(socket.receive_text())["seq"] for _ in range(len(log) - 600)]
    assert received == list(range(600, len(log)))


# --- B055.11, B055.15: the Overview's run and baseline cards (note 055, 21 Oct 2026) --------


class Volume:
    """A data volume on disk: run directories with logs, and directories that are not runs."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.cards = RunCards(root)
        self.first: RunsView | None = None
        self.second: RunsView | None = None
        self.folds_before = 0

    def write(self, run: str, events: int, at: float) -> None:
        """`run`'s log: the sample's first `events` envelopes, modified at `at`."""
        path = self.root / run / "events.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = SAMPLE.read_text().splitlines(keepends=True)[:events]
        path.write_text("".join(lines))
        os.utime(path, (at, at))


@pytest.fixture
def volume(tmp_path: Path) -> Volume:
    return Volume(tmp_path)


@when("the runs and the baselines are requested")
def runs_and_baselines(ctx: Ctx) -> None:
    ctx.responses = []
    ctx.runs = client(ctx).get("/api/runs").json()
    ctx.baselines = client(ctx).get("/api/baselines").json()


@then("the runs list the sample run alone, marked as followed")
def sample_alone(ctx: Ctx) -> None:
    run_id = sample().log[0].run
    assert [r["run"] for r in ctx.runs["runs"]] == [run_id]
    assert ctx.runs["following"] == run_id
    assert ctx.runs["runs"][0]["events"] == len(sample().log)


@then("the baselines list none")
def no_baselines(ctx: Ctx) -> None:
    assert ctx.baselines["baselines"] == []


@given("a data volume with two runs and the directories scheduler, artefacts, baselines and dev")
def volume_with_others(volume: Volume) -> None:
    volume.write("dev-fast-older", 40, 1_000_000)
    volume.write("dev-fast-newer", 60, 2_000_000)
    for name in ("scheduler", "artefacts", "baselines", "dev"):
        volume.write(name, 5, 3_000_000)


@given("a baseline condition's run part-way through its episodes", target_fixture="partway")
def baseline_partway() -> RunDetail:
    loaded = load(SAMPLE.read_text())
    assert isinstance(loaded, Loaded)
    log = loaded.log[:40]
    name = "baseline-commerce-demo-v1"
    card = run_card(name, log, {name: BaselineRef(baseline="commerce-demo", version=1)})
    assert card.kind == "baseline"
    return run_detail(card, log, following=False)


@given("a baseline condition's run whose every episode has ended", target_fixture="partway")
def baseline_ended() -> RunDetail:
    loaded = load(SAMPLE.read_text())
    assert isinstance(loaded, Loaded)
    log = loaded.log
    started = {e.payload.episode_id for e in log if e.payload.type == "EpisodeStarted"}  # type: ignore[union-attr]
    ended = {
        e.payload.episode_id  # type: ignore[union-attr]
        for e in log
        if e.payload.type in ("EpisodeCompleted", "EpisodeAborted")
    }
    assert started
    assert started <= ended, "the sample day ends every episode it starts"
    name = "baseline-commerce-demo-v1"
    card = run_card(name, log, {name: BaselineRef(baseline="commerce-demo", version=1)})
    return run_detail(card, log, following=False)


@then("its detail says nothing is in flight")
def baseline_nothing_in_flight(partway: RunDetail) -> None:
    assert partway.now is None
    assert not partway.card.measuring


@then("its detail says what is in flight: the episodes started and completed so far")
def baseline_in_flight(partway: RunDetail) -> None:
    loaded = load(SAMPLE.read_text())
    assert isinstance(loaded, Loaded)
    started = sum(1 for e in loaded.log[:40] if e.payload.type == "EpisodeStarted")
    assert started > 0
    assert partway.now is not None
    assert partway.now.started == started
    assert partway.card.measuring


@given("a data volume with two runs")
def volume_with_two(volume: Volume) -> None:
    volume.write("dev-fast-older", 40, 1_000_000)
    volume.write("dev-fast-newer", 60, 2_000_000)


@when("the runs of the data volume are listed")
def listed(volume: Volume) -> None:
    volume.first = volume.cards.view()


@then("they list the two runs only, the one changed last first and followed")
def two_runs_only(volume: Volume) -> None:
    assert volume.first is not None
    assert [r.run for r in volume.first.runs] == ["dev-fast-newer", "dev-fast-older"]
    assert volume.first.following == "dev-fast-newer"
    assert [r.kind for r in volume.first.runs] == ["dev", "dev"]


@when("the runs of the data volume are listed twice, the older run's log growing in between")
def listed_twice(volume: Volume) -> None:
    volume.first = volume.cards.view()
    volume.folds_before = volume.cards.folds
    volume.write("dev-fast-older", 80, 3_000_000)
    volume.second = volume.cards.view()


@then("the grown run comes first the second time, with its new events")
def grown_first(volume: Volume) -> None:
    assert volume.second is not None
    assert [r.run for r in volume.second.runs] == ["dev-fast-older", "dev-fast-newer"]
    assert volume.second.runs[0].events == 80


@then("only the grown log was folded again")
def folded_once(volume: Volume) -> None:
    assert volume.folds_before == 2
    assert volume.cards.folds == 3


@when(parsers.parse('the detail of "{name}" is requested'))
def detail_requested(ctx: Ctx, volume: Volume, name: str) -> None:
    app = create_app((), web_dir=None, runs=volume.cards.view, run_detail=volume.cards.detail)
    response = TestClient(app).get(f"/api/runs/{name}")
    ctx.responses = [response.status_code]
    ctx.runs = response.json() if response.status_code == 200 else {}


@then("it answers 404")
def answers_404(ctx: Ctx) -> None:
    assert ctx.responses == [404]


@then("it answers with the run's card and its graded episodes")
def answers_detail(ctx: Ctx) -> None:
    assert ctx.responses == [200]
    assert ctx.runs["card"]["run"] == "dev-fast-older"
    log = load(SAMPLE.read_text())
    assert isinstance(log, Loaded)
    graded = sum(1 for e in log.log[:40] if e.payload.type == "EpisodeGraded")
    assert len(ctx.runs["episodes"]) == graded == ctx.runs["card"]["episodes"]
    assert ctx.runs["lab"] is None


@then("with the judges' scores per agent configuration its episodes ran under")
def answers_judges(ctx: Ctx) -> None:
    log = load(SAMPLE.read_text())
    assert isinstance(log, Loaded)
    expected = judged_configurations(log.log[:40])
    assert [j["agent"] for j in ctx.runs["judges"]] == [j.agent for j in expected]
    assert len(ctx.runs["judges"]) > 0


# --- B126.4: the workspace's environments for the page (note 126 §4) --------------------------


@given("control is serving the sample log with the reference workspace's organisation")
def serving_organisation(ctx: Ctx) -> None:
    loaded = load_workspace(REPO / "examples" / "commerce-demo")
    assert not isinstance(loaded, tuple)
    ctx.client = TestClient(
        create_app(sample().log, web_dir=None, organisation=organisation_view(loaded))
    )


@when("the organisation is requested")
def organisation_requested(ctx: Ctx) -> None:
    response = client(ctx).get("/api/organisation")
    assert response.status_code == 200
    ctx.organisation = response.json()


@then("it lists no environment")
def no_environment(ctx: Ctx) -> None:
    assert ctx.organisation["environments"] == []


@then(parsers.parse('it lists the environment "{environment}" named "{name}"'))
def lists_environment(ctx: Ctx, environment: str, name: str) -> None:
    found = ctx.organisation["environments"]
    assert [(e["id"], e["name"], e["demo"]) for e in found] == [(environment, name, True)]


@then("its units are retail, airline, telecom and banking_knowledge, and its process is commerce")
def units_and_process(ctx: Ctx) -> None:
    (found,) = ctx.organisation["environments"]
    assert found["units"] == ["retail", "airline", "telecom", "banking_knowledge"]
    assert found["process"] == "commerce"


# --- B143.22: the constitution's seats for the Workplace map (note 143) -----------------------


@then("the Shop's team is listed with Gus at the front desk and Jun and Lena among its roles")
def shop_team(ctx: Ctx) -> None:
    team = ctx.organisation["teams"]["retail"]
    assert team["front"] == "gus"
    roles = [r["agent"] for r in team["roles"]]
    assert {"gus", "jun", "lena"} <= set(roles)
    assert all(r["title"] and r["processes"] for r in team["roles"])


@then("every department is listed with its name, title and icon")
def departments_listed(ctx: Ctx) -> None:
    found = {d["id"]: d for d in ctx.organisation["departments"]}
    assert set(found) == {"retail", "telecom", "airline", "banking_knowledge", "commerce"}
    assert (found["retail"]["title"], found["retail"]["icon"]) == ("Shop", "retail")
    assert found["airline"]["name"] == "Airline reservations"


@then("it lists no scenario until control reads the environment's layout")
def no_scenario(ctx: Ctx) -> None:
    assert ctx.organisation["scenarios"] == []


# --- B129.1: the workspace's model routes for the page (note 129) -------------------------


@given("control is serving the sample log with the reference workspace's model routes")
def serving_models(ctx: Ctx) -> None:
    loaded = load_workspace(REPO / "examples" / "commerce-demo")
    assert not isinstance(loaded, tuple)
    ctx.workspace = loaded
    ctx.client = TestClient(create_app(sample().log, web_dir=None, models=model_view(loaded)))


@when("the model routes are requested")
def models_requested(ctx: Ctx) -> None:
    response = client(ctx).get("/api/models")
    assert response.status_code == 200
    ctx.models = response.json()


@then("they list no profile and no agent")
def no_models(ctx: Ctx) -> None:
    assert ctx.models["profiles"] == []
    assert ctx.models["agents"] == []


@then(parsers.parse('every agent of the workspace has its modules\' routes under "{profile}"'))
def agents_routed(ctx: Ctx, profile: str) -> None:
    assert ctx.workspace is not None
    found = {a["agent"]: a for a in ctx.models["agents"]}
    assert set(found) == {a.id for a in ctx.workspace.agents}
    for agent in ctx.workspace.agents:
        modules = found[agent.id]["modules"]
        assert [m["module"] for m in modules] == list(agent.modules)
        assert all(m["profiles"][profile]["model"] for m in modules)


@then(parsers.parse('the "{profile}" options are listed for every agent'))
def options_listed(ctx: Ctx, profile: str) -> None:
    assert ctx.workspace is not None
    declared = list(ctx.workspace.models.options[profile])
    assert all([o["name"] for o in a["options"][profile]] == declared for a in ctx.models["agents"])


# --- Design note 145 §2d: a replay serves the organisation it is given ----------------------


def _replayed(ctx: Ctx, log: Path, workspace: Path) -> None:
    from habitat_control.shell.declared import replay_organisation

    loaded = load_log(log)
    assert not isinstance(loaded, Rejected)
    found = replay_organisation(workspace)
    assert not isinstance(found, tuple), found
    ctx.client = TestClient(create_app(loaded.log, web_dir=None, organisation=found))


def _organisation(ctx: Ctx) -> dict[str, Any]:
    response = client(ctx).get("/api/organisation")
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


@given("replay is started on the back office's run with its directory as the workspace")
def back_office_replay(ctx: Ctx) -> None:
    root = REPO / "fixtures" / "back-office"
    _replayed(ctx, root / "events.jsonl", root)


@given("replay is started on the sample log with the commerce demo as the workspace")
def demo_replay(ctx: Ctx) -> None:
    _replayed(ctx, SAMPLE, REPO / "examples" / "commerce-demo")


@then("its departments are listed with their function, requester and organisation")
def back_office_departments(ctx: Ctx) -> None:
    body = _organisation(ctx)
    found = {
        (d["id"], d["function"], d["requester"], d["organisation"]) for d in body["departments"]
    }
    assert found == {
        ("ledger_office", "finance", False, "Kestrel Works"),
        ("yard_office", "operations", False, "Kestrel Works"),
    }
    assert body["environments"][0]["vocabulary"]["case"] == "document"


@then("its processes are listed with their steps")
def back_office_processes(ctx: Ctx) -> None:
    processes = {p["id"]: p for p in _organisation(ctx)["processes"]}
    assert set(processes) == {"invoice_match", "change_request", "payment_release"}
    assert processes["payment_release"]["steps"][1]["person"] == "controller"
    assert processes["invoice_match"]["type"] == "invoice match"


@then("its environment and its four departments' functions are listed")
def demo_departments(ctx: Ctx) -> None:
    body = _organisation(ctx)
    assert body["environments"][0]["id"] == "commerce-demo"
    functions = [d["function"] for d in body["departments"] if d["function"]]
    assert functions == ["customer_service"] * 4


@then("its scenarios are listed")
def demo_scenarios(ctx: Ctx) -> None:
    assert len(_organisation(ctx)["scenarios"]) == 3


@given("a directory whose org.yaml declares a department without a name")
def broken_declarations(ctx: Ctx, tmp_path: Path) -> None:
    (tmp_path / "org.yaml").write_text(
        "version: 0\ndepartments:\n  - {id: desk, pack: p, domain: d}\nallocation: fixed\n"
    )
    ctx.log_path = tmp_path


@when("habitat replay checks the sample log with that directory as the workspace")
def replay_broken(ctx: Ctx) -> None:
    args = ["replay", str(SAMPLE), "--api-only", "--check-only", "--workspace", str(ctx.log_path)]
    result = CliRunner().invoke(cli, args)
    ctx.exit_code = result.exit_code
    ctx.output = result.output
