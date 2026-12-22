"""Step definitions for features/stage_page.feature (design note 145 §2e)."""

from dataclasses import dataclass
from pathlib import Path

from fastapi.testclient import TestClient
from habitat_core.jsonl import Loaded, load
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.api import create_app

REPO = Path(__file__).resolve().parents[3]
SAMPLE = REPO / "fixtures" / "sample-run" / "events.jsonl"

scenarios("stage_page.feature")


@dataclass
class Ctx:
    client: TestClient | None = None
    status: int = 0
    text: str = ""


def client(ctx: Ctx) -> TestClient:
    assert ctx.client is not None
    return ctx.client


@given("replay is serving a built frontend that holds a stage page", target_fixture="ctx")
def serving(tmp_path: Path) -> Ctx:
    web = tmp_path / "out"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>Habitat</title>")
    (web / "stage.html").write_text("<!doctype html><title>Habitat stage</title>")
    # The export writes the page's data in a directory of the page's name.
    (web / "stage").mkdir()
    (web / "stage" / "__next._tree.txt").write_text("tree")
    (web / "404.html").write_text("<!doctype html><title>Not found</title>")
    loaded = load(SAMPLE.read_text())
    assert isinstance(loaded, Loaded)
    return Ctx(client=TestClient(create_app(loaded.log, web_dir=web)))


@when(parsers.parse('"{path}" is requested'))
def requested(ctx: Ctx, path: str) -> None:
    response = client(ctx).get(path)
    ctx.status = response.status_code
    ctx.text = response.text


@then("the answer is 404")
def not_found(ctx: Ctx) -> None:
    assert ctx.status == 404
    assert "Habitat stage" not in ctx.text


@then("the stage page is served")
def stage_served(ctx: Ctx) -> None:
    assert ctx.status == 200
    assert "Habitat stage" in ctx.text
