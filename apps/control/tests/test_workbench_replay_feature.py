"""Step definitions for features/workbench_replay.feature (design note 150 §8)."""

import json
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from pytest_bdd import given, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.api import create_app
from habitat_control.cli import app as cli
from habitat_control.cli import replay_app
from habitat_control.core.workbench import types as t
from habitat_control.shell.export import EVENTS, MANIFEST, RUNS, SPANS, Manifest, load_export

from .workbench_world import BASELINE, EXPERIMENT, EXPORT, LOOPS, REPO, TRACED, TRACED_RUN
from .write_workbench_responses import write_responses

scenarios("workbench_replay.feature")

# The fixture is the frontend's recorded export, which an app's image does not hold.
pytestmark = pytest.mark.checkout

TRACED_CASE = "shopping_trip~j5361c007#87"
CASE = quote(TRACED_CASE, safe="")
SPAN = "9f6c985910366db9"
# Every endpoint of note 150 §6, with the fixture's addresses.
CONTRACTS: tuple[tuple[str, type[BaseModel]], ...] = (
    ("/api/experiments", t.ExperimentsView),
    (f"/api/experiments/{EXPERIMENT}", t.ExperimentView),
    ("/api/cases", t.CasesPage),
    (f"/api/cases/{CASE}?run={TRACED_RUN}", t.CaseDetail),
    (f"/api/cases/{CASE}/trace?run={TRACED_RUN}", t.CaseTrace),
    (f"/api/episodes/{TRACED}/trace?run={TRACED_RUN}&payload=1", t.SessionTrace),
    (f"/api/episodes/{TRACED}/trace/{SPAN}?run={TRACED_RUN}", t.Call),
    ("/api/agents/dev", t.AgentDetail),
    ("/api/tools", t.ToolsView),
)
TRACE_PATHS = tuple(path for path, _ in CONTRACTS if "/trace" in path)


class Ctx:
    def __init__(self) -> None:
        self.source = EXPORT
        self.client: TestClient | None = None
        self.result: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _client(ctx: Ctx) -> TestClient:
    assert ctx.client is not None
    return ctx.client


@given("the recorded export of an experiment with four learning loops")
def _export(ctx: Ctx) -> None:
    ctx.source = EXPORT


@given("a copy of the recorded export in which one line of a run's log is changed")
def _broken(ctx: Ctx, tmp_path: Path) -> None:
    ctx.source = tmp_path / "export"
    shutil.copytree(EXPORT, ctx.source)
    path = ctx.source / RUNS / TRACED_RUN / EVENTS
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[5] = lines[5].replace('"at":"2026-10-26', '"at":"2026-10-27', 1)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@given("a copy of the recorded export made without its spans")
def _without_spans(ctx: Ctx, tmp_path: Path) -> None:
    ctx.source = tmp_path / "export"
    shutil.copytree(EXPORT, ctx.source)
    for spans in ctx.source.glob(f"{RUNS}/*/{SPANS}"):
        spans.unlink()
    manifest = Manifest.model_validate_json((ctx.source / MANIFEST).read_text(encoding="utf-8"))
    bare = manifest.model_copy(
        update={"spans": False, "counts": manifest.counts.model_copy(update={"spans": 0})}
    )
    (ctx.source / MANIFEST).write_text(bare.model_dump_json(indent=2), encoding="utf-8")


@given("a run's directory as the data volume lays it out")
def _run_directory(ctx: Ctx, tmp_path: Path) -> None:
    ctx.source = tmp_path / "data" / BASELINE
    ctx.source.mkdir(parents=True)
    shutil.copyfile(EXPORT / RUNS / BASELINE / EVENTS, ctx.source / EVENTS)
    shutil.copytree(EXPORT / "archives", ctx.source / "trajectories")
    shutil.copytree(EXPORT / "artefacts", ctx.source.parent / "artefacts")


@when("habitat replay checks it")
def _check(ctx: Ctx) -> None:
    ctx.result = CliRunner().invoke(cli, ["replay", str(ctx.source), "--api-only", "--check-only"])


@then("it is refused with the run's log named, and nothing is served")
def _refused(ctx: Ctx) -> None:
    assert ctx.result.exit_code == 2
    assert "refusing export" in ctx.result.output
    assert TRACED_RUN in ctx.result.output
    assert EVENTS in ctx.result.output


@then("it says five runs and their events, with their recorded calls")
def _says(ctx: Ctx) -> None:
    assert ctx.result.exit_code == 0, ctx.result.output
    assert "5 runs, 674 events, with their recorded calls" in ctx.result.output


@when("habitat replay serves it")
def _serve(ctx: Ctx) -> None:
    served, _ = replay_app(ctx.source)
    ctx.client = TestClient(served)


@when("habitat replay serves it with the commerce demo as its workspace")
def _serve_workspace(ctx: Ctx) -> None:
    served, _ = replay_app(ctx.source, workspace=REPO / "examples" / "commerce-demo")
    ctx.client = TestClient(served)


@then("every endpoint of the read contracts answers with its response model")
def _contracts(ctx: Ctx) -> None:
    client = _client(ctx)
    assert client.get("/healthz").json()["mode"] == "replay"
    for path, model in CONTRACTS:
        answer = client.get(path)
        assert answer.status_code == 200, (path, answer.text)
        model.model_validate(answer.json())
    # No recorded run has a verification map, so the change has nothing to show.
    assert client.get(f"/api/experiments/{EXPERIMENT}/verification").status_code == 404


@then("a named run answers for each run in the export, and a name that is none is refused")
def _named(ctx: Ctx) -> None:
    client = _client(ctx)
    for run in (BASELINE, *LOOPS):
        assert client.get(f"/api/run?run={run}").json()["run"]["run_id"] == run
        events = client.get(f"/api/events?run={run}&limit=3").json()["events"]
        assert {e["run"] for e in events} == {run}
        assert client.get(f"/api/episodes?run={run}").json()["episodes"]
        assert client.get(f"/api/cases?run={run}").json()["counts"]["all"] == 3
    assert client.get("/api/run").json()["run"]["run_id"] == LOOPS[3]
    for path in ("/api/run", "/api/events", "/api/episodes", "/api/cases"):
        assert client.get(f"{path}?run=no-such-run").status_code == 404


@then("the traced session is recorded, with its turns")
def _traced(ctx: Ctx) -> None:
    answer = _client(ctx).get(f"/api/episodes/{TRACED}/trace?run={TRACED_RUN}")
    trace = t.SessionTrace.model_validate(answer.json())
    assert trace.recorded
    assert sum(len(turn.calls) for turn in trace.turns) == 28
    assert trace.complete is True


@then("each answer equals the one the same stores give a control")
def _as_the_stack(ctx: Ctx) -> None:
    """The routes are the same whatever holds the stores: an app made straight from the
    export's stores, as a control is made from its own, answers the same."""
    other = TestClient(create_app(stores=load_export(ctx.source).stores, web_dir=None))
    for path, _ in CONTRACTS:
        assert _client(ctx).get(path).json() == other.get(path).json(), path


@then("the traced session is not recorded and shows its conversation")
def _not_recorded(ctx: Ctx) -> None:
    answer = _client(ctx).get(f"/api/episodes/{TRACED}/trace?run={TRACED_RUN}")
    trace = t.SessionTrace.model_validate(answer.json())
    assert not trace.recorded
    assert trace.turns == ()
    assert trace.conversation[0].text == "Hi! How can I help you today?"
    one = _client(ctx).get(f"/api/episodes/{TRACED}/trace/{SPAN}?run={TRACED_RUN}")
    assert one.status_code == 404


@then("its case's trace is not recorded")
def _case_not_recorded(ctx: Ctx) -> None:
    answer = _client(ctx).get(f"/api/cases/{CASE}/trace?run={TRACED_RUN}")
    trace = t.CaseTrace.model_validate(answer.json())
    assert not trace.recorded
    assert [(s.model_calls, s.tool_calls) for s in trace.sessions] == [(0, 0), (0, 0)]


@then("every other read contract answers as with the spans")
def _same_otherwise(ctx: Ctx) -> None:
    whole, _ = replay_app(EXPORT)
    with_spans = TestClient(whole)
    for path, model in CONTRACTS:
        if path in TRACE_PATHS:
            continue
        answer = _client(ctx).get(path)
        model.model_validate(answer.json())
        expected = with_spans.get(path).json()
        if model is t.CaseDetail:
            # The one difference: no step says it has recorded calls.
            assert [s["recorded"] for s in answer.json()["steps"]] == [False, False]
            for step in expected["steps"]:
                step["recorded"] = False
        assert answer.json() == expected, path


@then("a request that is not a read is refused on every read contract")
def _read_only(ctx: Ctx) -> None:
    client = _client(ctx)
    for path, _ in CONTRACTS:
        for send in (client.post, client.put, client.delete):
            assert send(path).status_code == 405, path


@then("the run and its cases are served, and a session says nothing was recorded")
def _one_run(ctx: Ctx) -> None:
    client = _client(ctx)
    assert client.get("/api/run").json()["run"]["run_id"] == BASELINE
    page = t.CasesPage.model_validate(client.get("/api/cases").json())
    assert (page.counts.all, {row.run for row in page.cases}) == (3, {BASELINE})
    episode = "bc-4c2406da0375505b5bfee8a5e66d099d-1"
    trace = t.SessionTrace.model_validate(client.get(f"/api/episodes/{episode}/trace").json())
    assert not trace.recorded
    assert trace.conversation
    # A lone run is no experiment: none is listed and none is the default.
    assert client.get("/api/experiments").json() == {"default": None, "experiments": []}


@then("the tools have the policy's titles and a process its declared title")
def _titled(ctx: Ctx) -> None:
    client = _client(ctx)
    tools = t.ToolsView.model_validate(client.get("/api/tools").json())
    assert {d.department for d in tools.departments} >= {"retail", "airline"}
    detail = t.CaseDetail.model_validate(client.get(f"/api/cases/{CASE}?run={TRACED_RUN}").json())
    assert detail.decided is not None
    action = next(line for line in detail.decided.lines if line.kind == "action")
    assert action.title == "Get the details of a user, including their reservations"
    organisation = client.get("/api/organisation").json()
    declared = {s["id"]: s["title"] for s in organisation["scenarios"]}
    assert detail.row.title == declared[detail.row.process or ""]


@then("no agent asks anyone, since the workspace declares no control")
def _no_asks(ctx: Ctx) -> None:
    assert _client(ctx).get("/api/organisation").json()["asks"] == {}
    assert _client(ctx).get("/api/agents/dev").json()["asks"] == []


# The recorded responses' names (`web/tests/fixtures/workbench/responses/`) and their models.
RESPONSES: dict[str, type[BaseModel]] = {
    "experiments": t.ExperimentsView,
    "experiment": t.ExperimentView,
    "verification": t.VerificationChange,
    "cases": t.CasesPage,
    "case": t.CaseDetail,
    "case-trace": t.CaseTrace,
    "session-trace": t.SessionTrace,
    "call": t.Call,
    "agent": t.AgentDetail,
    "agents": t.AgentsView,
    "tools": t.ToolsView,
}


@when(
    "each endpoint's response is written from the projections, with the commerce demo as "
    "the workspace"
)
def _write(ctx: Ctx, tmp_path: Path) -> None:
    ctx.result = tmp_path / "responses"
    written = write_responses(ctx.source, ctx.result, REPO / "examples" / "commerce-demo")
    assert all(written.values()), written


@then(
    "there is a file per endpoint under the recorded names, and each validates against its "
    "response model"
)
def _files(ctx: Ctx) -> None:
    assert {p.stem for p in ctx.result.glob("*.json")} == set(RESPONSES)
    recorded = REPO / "web" / "tests" / "fixtures" / "workbench" / "responses"
    assert {p.stem for p in recorded.glob("*.json")} == set(RESPONSES)
    for name, model in RESPONSES.items():
        model.model_validate_json((ctx.result / f"{name}.json").read_text(encoding="utf-8"))


@then("each written back from its model is the file")
def _round_trip(ctx: Ctx) -> None:
    for name, model in RESPONSES.items():
        text = (ctx.result / f"{name}.json").read_text(encoding="utf-8")
        assert model.model_validate_json(text).model_dump(mode="json") == json.loads(text), name


@then("the verification change is made from the maps of the baseline condition and the latest loop")
def _maps(ctx: Ctx) -> None:
    text = (ctx.result / "verification.json").read_text(encoding="utf-8")
    change = t.VerificationChange.model_validate_json(text)
    assert (change.baseline_run, change.now_run) == (BASELINE, LOOPS[3])
    assert change.rows
    assert all(row.check_baseline or row.check_now for row in change.rows)
    view = t.ExperimentView.model_validate_json(
        (ctx.result / "experiment.json").read_text(encoding="utf-8")
    )
    assert view.people is not None
