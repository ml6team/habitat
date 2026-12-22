"""Step definitions for features/verification_map.feature (design note 145 §3, B145.16,
B145.19 to B145.21). The grader tests run as a subprocess on the library pack: no τ data, no
model and no network; the desk fixture run is read from the frontend's fixtures."""

import json
import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.verification_types import VerificationMap
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner, Result

from habitat_control.api import create_app
from habitat_control.cli import app
from habitat_control.shell.store import load_log
from habitat_control.shell.verification import read_map, validation

scenarios("verification_map.feature")

REPO = Path(__file__).resolve().parents[3]
LIBRARY = REPO / "fixtures" / "library-desk"
DEMO = REPO / "examples" / "commerce-demo"
DESK_RUN = REPO / "web" / "tests" / "fixtures" / "desk-run"


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.workspace = tmp / "library-desk"
        self.run = tmp / "desk-run"
        self.result: Result | None = None
        self.line = ""
        self.problems: tuple[object, ...] = ()
        self.answer: object = None
        self.client: TestClient | None = None
        self.status = 0
        self.body: object = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def invoke(*arguments: str) -> Result:
    return CliRunner().invoke(app, list(arguments))


def result(ctx: Ctx) -> Result:
    assert ctx.result is not None
    return ctx.result


@given("a copy of the library desk workspace")
def library_copy(ctx: Ctx) -> None:
    shutil.copytree(LIBRARY, ctx.workspace)
    # The copy's pack is the repository's, wherever the copy sits.
    path = ctx.workspace / "habitat.yaml"
    manifest = yaml.safe_load(path.read_text())
    manifest["packs"]["library"]["source"] = str(REPO / "packs" / "mcp_sqlite_example")
    path.write_text(yaml.safe_dump(manifest))


@given(parsers.parse('its verification policy maps every tool but "{left_out}"'))
def policy_without(ctx: Ctx, left_out: str) -> None:
    constitution = ctx.workspace / "constitution"
    lock = json.loads((constitution / "tools.lock.json").read_text())
    tools = {
        tool: {"kind": "read", "risk": "reversible"}
        for tool in lock["departments"]["desk"]
        if tool != left_out
    }
    policy = {
        "version": 0,
        "risk_classes": {"reversible": {"tolerance": 0.1}},
        "departments": {
            "desk": {"tools": tools, "hand_over": "reversible", "final_reply": "reversible"}
        },
    }
    (constitution / "verification.yaml").write_text(yaml.safe_dump(policy))


@when("habitat validate runs on it")
def validate(ctx: Ctx) -> None:
    ctx.result = invoke("validate", str(ctx.workspace))


@then(parsers.parse('it exits non-zero naming "{first}" and "{second}"'))
def non_zero_naming(ctx: Ctx, first: str, second: str) -> None:
    assert result(ctx).exit_code != 0
    assert first in result(ctx).output
    assert second in result(ctx).output


@then("the grader tests did not start")
def no_grader(ctx: Ctx) -> None:
    assert "gate basis" not in result(ctx).output


@then("every stage passes")
def passes(ctx: Ctx) -> None:
    output = result(ctx).output
    assert result(ctx).exit_code == 0, output
    assert "FAIL" not in output


@then("the verification stage says there is no verification.yaml")
def no_policy_line(ctx: Ctx) -> None:
    assert "ok    verification (no verification.yaml" in result(ctx).output


@when("the commerce demo's verification policy is checked")
def check_demo(ctx: Ctx) -> None:
    ctx.line, ctx.problems = validation(DEMO / "constitution")


@then("it passes, naming how many tools it maps")
def demo_passes(ctx: Ctx) -> None:
    assert ctx.problems == (), ctx.problems
    lock = json.loads((DEMO / "constitution" / "tools.lock.json").read_text())
    total = sum(len(tools) for tools in lock["departments"].values())
    assert (
        ctx.line == f"ok    verification: {total} tools mapped to a decision kind and a risk class"
    )


@given("a copy of the desk fixture run")
def desk_copy(ctx: Ctx) -> None:
    shutil.copytree(DESK_RUN, ctx.run)


@when(parsers.parse("habitat verification map runs on it with the {which} workspace"))
def map_command(ctx: Ctx, which: str) -> None:
    workspace = {"commerce demo's": DEMO, "library desk's": LIBRARY}[which]
    ctx.result = invoke("verification", "map", str(ctx.run), "--workspace", str(workspace))


@then("the run holds verification-map.json and verification-map.md")
def written(ctx: Ctx) -> None:
    assert result(ctx).exit_code == 0, result(ctx).output
    assert (ctx.run / "verification-map.json").is_file()
    assert (ctx.run / "verification-map.md").is_file()


@then(
    parsers.parse(
        "the JSON reads as the map of its {episodes:d} graded episodes at the gate's confidence"
    )
)
def json_reads(ctx: Ctx, episodes: int) -> None:
    data = json.loads((ctx.run / "verification-map.json").read_text())
    found = VerificationMap.model_validate(data)
    assert found.model_dump(mode="json") == data
    assert found.episodes == episodes
    gate = yaml.safe_load((DEMO / "constitution" / "gate.yaml").read_text())
    assert found.confidence == gate["confidence"]
    loaded = load_log(ctx.run / "events.jsonl")
    assert not hasattr(loaded, "problems")
    assert found.run == loaded.log[0].run  # pyright: ignore[reportAttributeAccessIssue]
    departments = {row.department for row in found.rows}
    assert departments == {"retail", "telecom", "airline"}
    titles = {row.tool: row.title for row in found.rows if row.tool}
    assert titles["cancel_pending_order"] == "Cancel a pending order"
    # The customer's own tools are no decision of the agent's.
    assert "toggle_airplane_mode" not in titles
    markdown = (ctx.run / "verification-map.md").read_text()
    assert "Cancel a pending order" in markdown
    assert "not measured" in markdown


@then("the telecom rows include a final reply that failed unlocated")
def telecom_unlocated(ctx: Ctx) -> None:
    found = read_map(ctx.run)
    assert found is not None
    reply = next(r for r in found.rows if r.department == "telecom" and r.kind == "final_reply")
    assert (reply.decisions, reply.failures, reply.unlocated) == (1, 1, 1)
    assert reply.recommendation == "person_not_enough_evidence"


@then("every row's judge tier is not measured")
def judge_unmeasured(ctx: Ctx) -> None:
    found = read_map(ctx.run)
    assert found is not None
    for row in found.rows:
        judge = next(t for t in row.tiers if t.tier == "judge")
        assert not judge.measured
        assert judge.flagged is None


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert result(ctx).exit_code != 0
    assert name in result(ctx).output


@then("the run holds no verification-map.json")
def not_written(ctx: Ctx) -> None:
    assert not (ctx.run / "verification-map.json").exists()


@given("a copy of the desk fixture run with its map written")
def desk_with_map(ctx: Ctx) -> None:
    desk_copy(ctx)
    map_command(ctx, "commerce demo's")
    assert result(ctx).exit_code == 0, result(ctx).output


@when("the API is asked for the run's verification map")
def ask_api(ctx: Ctx) -> None:
    loaded = load_log(ctx.run / "events.jsonl")
    assert not hasattr(loaded, "problems")
    log = loaded.log  # pyright: ignore[reportAttributeAccessIssue]
    served = log[0].run
    api = create_app(
        log, web_dir=None, verification=lambda name: read_map(ctx.run) if name == served else None
    )
    ctx.client = TestClient(api)
    response = ctx.client.get(f"/api/runs/{served}/verification-map")
    ctx.status = response.status_code
    ctx.body = response.json()


@then("it answers the written map")
def answers_map(ctx: Ctx) -> None:
    assert ctx.status == 200
    written = json.loads((ctx.run / "verification-map.json").read_text())
    assert ctx.body == written


@then("a run without a map answers 404")
def answers_404(ctx: Ctx) -> None:
    assert ctx.client is not None
    assert ctx.client.get("/api/runs/no-such-run/verification-map").status_code == 404


@when("the compose file's learn service is read")
def read_compose(ctx: Ctx) -> None:
    compose = yaml.safe_load((REPO / "compose.yaml").read_text())
    ctx.answer = compose["services"]["learn"].get("volumes", [])


@then("none of its volumes holds the workspace or the data volume's runs")
def learn_volumes(ctx: Ctx) -> None:
    volumes = ctx.answer
    assert isinstance(volumes, list)
    for volume in volumes:  # pyright: ignore[reportUnknownVariableType]
        source = str(volume).split(":", 1)[0]  # pyright: ignore[reportUnknownArgumentType]
        assert "WORKSPACE" not in source
        assert "commerce-demo" not in source
        assert source not in ("control-data", "grader-data")
