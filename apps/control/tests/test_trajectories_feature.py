"""Step definitions for features/trajectories.feature (design note 039). Offline."""

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.events import EpisodeCompleted, EpisodeGraded, EpisodeStarted
from habitat_core.jsonl import Loaded, load
from habitat_core.workspace import TelemetryLinks, Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.api import create_app
from habitat_control.shell.runner import artefact_store, run_episode
from habitat_control.shell.store import TrajectoryStore

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("trajectories.feature")

RUN = "commerce-demo"


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.loaded: Workspace | tuple[Any, ...] | None = None
        self.client: TestClient | None = None
        self.answer: dict[str, Any] = {}

    def run_one(self) -> None:
        settings = settings_for(self.root, self.data)
        run_episode(
            settings, REGISTRY, department="retail", task_id="1", agent="ava", seed=0,
            run_id=RUN, client=FakeServices().client,
        )  # fmt: skip

    def serve(self, links: TelemetryLinks | None) -> None:
        loaded = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(loaded, Loaded)
        settings = settings_for(self.root, self.data)
        app = create_app(
            loaded.log,
            web_dir=None,
            trajectories=TrajectoryStore(self.data / RUN / "trajectories"),
            artefacts=artefact_store(settings),
            telemetry=links,
        )
        self.client = TestClient(app)

    def log(self):  # type: ignore[no-untyped-def]
        loaded = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(loaded, Loaded)
        return loaded.log


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def write_link(root: Path, url: str, project: str = "habitat") -> None:
    path = root / "telemetry.yaml"
    data = yaml.safe_load(path.read_text())
    data["links"] = {"langfuse": {"url": url, "project": project}}
    path.write_text(yaml.safe_dump(data))


@given(parsers.parse('a workspace whose telemetry links Langfuse at "{url}"'))
def bad_link(ctx: Ctx, url: str) -> None:
    write_link(ctx.root, url)


@given("a run with one graded episode, served without a workspace")
def served_bare(ctx: Ctx) -> None:
    ctx.run_one()
    ctx.serve(None)


@given(
    parsers.parse(
        "a run with one graded episode, served with a workspace whose telemetry links Langfuse "
        'at "{url}" project "{project}"'
    )
)
def served_with_link(ctx: Ctx, url: str, project: str) -> None:
    write_link(ctx.root, url, project)
    loaded = load_workspace(ctx.root)
    assert isinstance(loaded, Workspace)
    ctx.run_one()
    ctx.serve(loaded.telemetry.links)


@given("a run with one graded episode whose archive was removed from the store")
def archive_removed(ctx: Ctx) -> None:
    ctx.run_one()
    shutil.rmtree(ctx.data / RUN / "trajectories")
    ctx.serve(None)


@when("the workspace is loaded")
def load_it(ctx: Ctx) -> None:
    ctx.loaded = load_workspace(ctx.root)


@when("the telemetry links are requested")
def links(ctx: Ctx) -> None:
    assert ctx.client is not None
    ctx.answer = ctx.client.get("/api/telemetry").json()


@when("the trajectories are requested")
def trajectories(ctx: Ctx) -> None:
    assert ctx.client is not None
    response = ctx.client.get("/api/trajectories")
    assert response.status_code == 200
    ctx.answer = response.json()


@then(parsers.parse('it is refused naming "{path}"'))
def refused(ctx: Ctx, path: str) -> None:
    assert isinstance(ctx.loaded, tuple)
    rendered = [p.render() for p in ctx.loaded]
    assert any(p.path == path for p in ctx.loaded), rendered


@then("there is no Langfuse link")
def no_link(ctx: Ctx) -> None:
    assert ctx.answer == {"links": None}


@then(parsers.parse('the Langfuse link is "{url}" with project "{project}"'))
def the_link(ctx: Ctx, url: str, project: str) -> None:
    assert ctx.answer["links"]["langfuse"] == {"url": url, "project": project}


@then("there is one row with the episode's outcome and context")
def one_row(ctx: Ctx) -> None:
    (row,) = ctx.answer["trajectories"]
    graded = next(e.payload for e in ctx.log() if isinstance(e.payload, EpisodeGraded))
    started = next(e.payload for e in ctx.log() if isinstance(e.payload, EpisodeStarted))
    assert row["episode"]["outcome"] == graded.outcome
    assert row["episode"]["context"] == started.context
    assert row["archived"] is False


@then("the row has the usage the log recorded, and an unknown counterpart and harness")
def logged_usage(ctx: Ctx) -> None:
    """Since note 062 every episode records its usage in the log; the archive adds the rest."""
    (row,) = ctx.answer["trajectories"]
    completed = next(e.payload for e in ctx.log() if isinstance(e.payload, EpisodeCompleted))
    assert completed.usage is not None
    assert row["usage"] == completed.usage.model_dump(mode="json")
    assert (row["counterpart"], row["harness"]) == ("unknown", None)


@then("the row's configuration names the episode's context")
def configuration(ctx: Ctx) -> None:
    (row,) = ctx.answer["trajectories"]
    started = next(e.payload for e in ctx.log() if isinstance(e.payload, EpisodeStarted))
    assert started.context is not None
    recorded = started.model_dump(mode="json", exclude_none=True)
    # Every layer the start carries (Phase 5 added the harness), and nothing else.
    expected = {
        layer: recorded[layer]
        for layer in ("model", "harness", "context", "environment")
        if layer in recorded
    }
    assert row["configuration"] == expected
    assert row["configuration"]["context"] == started.context


@then("the row's duration is its grade's time minus its start's")
def duration(ctx: Ctx) -> None:
    (row,) = ctx.answer["trajectories"]
    log = ctx.log()
    start = next(e for e in log if isinstance(e.payload, EpisodeStarted))
    grade = next(e for e in log if isinstance(e.payload, EpisodeGraded))
    assert row["seconds"] == pytest.approx((grade.at - start.at).total_seconds())


@then("the row's usage equals its archive's summary")
def usage(ctx: Ctx) -> None:
    (row,) = ctx.answer["trajectories"]
    assert row["usage"] == {
        "calls": 2,
        "input_tokens": 90,
        "cached_input_tokens": 0,
        "output_tokens": 10,
    }
    assert row["harness"] == "habitat.dspy_react"


@then(parsers.parse('the row\'s counterpart is "{counterpart}"'))
def counterpart(ctx: Ctx, counterpart: str) -> None:
    (row,) = ctx.answer["trajectories"]
    assert row["counterpart"] == counterpart


def test_projections_hold_under_concurrent_requests(tmp_path: Path) -> None:
    """Found while building (note 039): the browser asks for several projections at once and
    FastAPI answers sync routes from a thread pool; no request may see half-computed ones."""
    from concurrent.futures import ThreadPoolExecutor

    ctx = Ctx(tmp_path)
    ctx.run_one()
    ctx.serve(None)
    client = ctx.client
    assert client is not None

    def rows(_: int) -> int:
        return len(client.get("/api/trajectories").json()["trajectories"])

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert set(pool.map(rows, range(16))) == {1}
