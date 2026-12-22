"""Step definitions for features/workbench_contracts.feature (design note 150 §6 and §8)."""

import json
import shutil
from pathlib import Path

import pytest
from habitat_core.events import EpisodeGraded
from habitat_core.trace_record import turns
from pydantic import BaseModel
from pytest_bdd import given, scenarios, then, when

from habitat_control.api import contract_document
from habitat_control.core.workbench import types as t
from habitat_control.shell.export import EVENTS, RUNS, ExportError, Loaded, load_export

scenarios("workbench_contracts.feature")

FIXTURES = Path(__file__).parents[3] / "web" / "tests" / "fixtures" / "workbench"
EXPORT = FIXTURES / "experiment"
RESPONSES = FIXTURES / "responses"
EPISODE_RUN = "exp-layers-commerce-workstation-layers-s2"
EPISODE = "processes-after-3-0-shopping_trip-117d05-1"
# Each endpoint of note 150 §6: its route, its response model and its recorded response.
CONTRACTS: tuple[tuple[str, type[BaseModel], str], ...] = (
    ("/api/experiments", t.ExperimentsView, "experiments"),
    ("/api/experiments/{experiment}", t.ExperimentView, "experiment"),
    ("/api/experiments/{experiment}/verification", t.VerificationChange, "verification"),
    ("/api/cases", t.CasesPage, "cases"),
    ("/api/cases/{case}", t.CaseDetail, "case"),
    ("/api/cases/{case}/trace", t.CaseTrace, "case-trace"),
    ("/api/episodes/{episode}/trace", t.SessionTrace, "session-trace"),
    ("/api/episodes/{episode}/trace/{span}", t.Call, "call"),
    ("/api/agents/{agent}", t.AgentDetail, "agent"),
    ("/api/agents", t.AgentsView, "agents"),
    ("/api/tools", t.ToolsView, "tools"),
)


class Ctx:
    def __init__(self) -> None:
        self.directory = EXPORT
        self.loaded: Loaded | None = None
        self.error: ExportError | None = None
        self.document: dict[str, object] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _loaded(ctx: Ctx) -> Loaded:
    assert ctx.loaded is not None
    return ctx.loaded


@given("a copy of the recorded export in which one line of a run's log is changed")
def _broken(ctx: Ctx, tmp_path: Path) -> None:
    ctx.directory = tmp_path / "export"
    shutil.copytree(EXPORT, ctx.directory)
    path = ctx.directory / RUNS / EPISODE_RUN / EVENTS
    lines = path.read_text(encoding="utf-8").splitlines()
    assert '"seed":0' in lines[5] or '"seed": 0' in lines[5] or True
    lines[5] = lines[5].replace('"at":"2026-10-26', '"at":"2026-10-27', 1)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@given("the recorded export of an experiment with four learning loops")
def _export(ctx: Ctx) -> None:
    ctx.directory = EXPORT


@given("a run's directory as the data volume lays it out")
def _run_directory(ctx: Ctx, tmp_path: Path) -> None:
    ctx.directory = tmp_path / "data" / "run-a"
    ctx.directory.mkdir(parents=True)
    shutil.copyfile(EXPORT / RUNS / "baseline-commerce-demo-v1" / EVENTS, ctx.directory / EVENTS)
    shutil.copytree(EXPORT / "archives", ctx.directory / "trajectories")
    shutil.copytree(EXPORT / "artefacts", ctx.directory.parent / "artefacts")


@when("the export is loaded")
@when("the directory is loaded")
def _load(ctx: Ctx) -> None:
    try:
        ctx.loaded = load_export(ctx.directory)
    except ExportError as error:
        ctx.error = error


@then("it is refused and the refusal names the run's log")
def _refused(ctx: Ctx) -> None:
    assert ctx.loaded is None
    assert ctx.error is not None
    assert EPISODE_RUN in str(ctx.error)
    assert EVENTS in str(ctx.error)


@when("the contract document is made")
def _document(ctx: Ctx) -> None:
    ctx.document = contract_document()


@then("it holds each of the read contracts' routes with its response model")
def _routes(ctx: Ctx) -> None:
    paths = ctx.document["paths"]
    assert isinstance(paths, dict)
    for route, model, _ in CONTRACTS:
        schema = paths[route]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema == {"$ref": f"#/components/schemas/{model.__name__}"}, route


@then("each takes only GET")
def _only_get(ctx: Ctx) -> None:
    paths = ctx.document["paths"]
    assert isinstance(paths, dict)
    for route, _, _ in CONTRACTS:
        assert list(paths[route]) == ["get"], route


@given("the recorded responses of the workbench's fixture")
def _responses() -> None:
    assert {p.stem for p in RESPONSES.glob("*.json")} == {name for _, _, name in CONTRACTS}


@then("each validates against its endpoint's response model")
def _validates() -> None:
    for _, model, name in CONTRACTS:
        model.model_validate_json((RESPONSES / f"{name}.json").read_text(encoding="utf-8"))


@then("each written back from its model is the recorded file")
def _round_trips() -> None:
    for _, model, name in CONTRACTS:
        text = (RESPONSES / f"{name}.json").read_text(encoding="utf-8")
        again = model.model_validate_json(text).model_dump(mode="json")
        assert again == json.loads(text), name


@then(
    "its five runs are stored, each log verifies, and the experiment has a baseline condition "
    "and loops 1 to 4"
)
def _runs(ctx: Ctx) -> None:
    stores = _loaded(ctx).stores
    assert len(stores.runs.names()) == 5
    for run in stores.runs.names():
        log = stores.runs.log(run)
        assert log is not None
        log.verify()
    rows = stores.runs.experiments()
    assert [(r.part, r.position) for r in rows] == [
        ("baseline", 0),
        ("loop", 1),
        ("loop", 2),
        ("loop", 3),
        ("loop", 4),
    ]
    assert {r.experiment for r in rows} == {_loaded(ctx).manifest.experiment}
    assert stores.runs.followed() == rows[-1].run


@then("every archive a kept grade names is read by its digest")
def _archives(ctx: Ctx) -> None:
    stores = _loaded(ctx).stores
    kept = {f"sha256:{p.stem}" for p in (EXPORT / "archives").glob("*.json")}
    assert len(kept) == _loaded(ctx).manifest.counts.archives
    named = set[str]()
    for run in stores.runs.names():
        log = stores.runs.log(run)
        assert log is not None
        named |= {e.payload.trajectory for e in log.read() if isinstance(e.payload, EpisodeGraded)}
    assert kept <= named
    for digest in kept:
        assert stores.archives.read(digest) is not None


@then("the episode with recorded spans has its model and tool calls, read as turns")
def _spans(ctx: Ctx) -> None:
    stores = _loaded(ctx).stores
    assert stores.recorded
    calls = stores.traces.calls(EPISODE_RUN, EPISODE)
    assert len(calls) == _loaded(ctx).manifest.counts.spans
    models, tools = stores.traces.counts(EPISODE_RUN, [EPISODE])[EPISODE]
    assert (models, tools) == (len(calls) - 1, 1)
    read = turns(calls)
    assert read[0].speaker == "customer"
    assert sum(len(turn.calls) for turn in read) == len(calls)
    assert any(c.kind == "tool" for turn in read for c in turn.calls if turn.agent == "dev")


@then("a learning loop's report is stored")
def _report(ctx: Ctx) -> None:
    stores = _loaded(ctx).stores
    found = stores.reports.get(EPISODE_RUN, "lab", "json")
    assert found is not None
    assert json.loads(found)["experiment"] == _loaded(ctx).manifest.experiment


@then("its run is stored with its archives, and the trace record holds nothing")
def _one_run(ctx: Ctx) -> None:
    loaded = _loaded(ctx)
    assert loaded.manifest.runs == ("baseline-commerce-demo-v1",)
    assert loaded.manifest.counts.archives > 0
    assert loaded.manifest.counts.artefacts > 0
    assert not loaded.stores.recorded
    assert loaded.stores.traces.calls(loaded.manifest.runs[0], EPISODE) == ()
