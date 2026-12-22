"""Step definitions for features/gateway_render.feature (design note 070)."""

import json
from pathlib import Path

import pytest
from habitat_core.secrets import looks_like_credential
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.cli import app

scenarios("gateway_render.feature")

REPO = Path(__file__).resolve().parents[3]


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.out = tmp / "gateway" / "config.yaml"
        self.env: dict[str, str] = {}
        self.output = ""


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("the Fast profile with a project variable set")
def project(ctx: Ctx) -> None:
    # A project id is not a credential: agentgateway authenticates with application default
    # credentials mounted into its own container (note 070).
    ctx.env = {"GOOGLE_CLOUD_PROJECT": "habitat-fast-test"}


@when(parsers.parse('"habitat gateway render" runs for the {profile} profile'))
def render(ctx: Ctx, profile: str) -> None:
    result = CliRunner().invoke(
        app,
        [
            "gateway", "render", "--workspace", str(REPO / "examples" / "commerce-demo"),
            "--profile", profile, "--out", str(ctx.out),
        ],
        env=ctx.env,
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    ctx.output = result.output


@then("it writes the configuration")
def writes(ctx: Ctx) -> None:
    config = json.loads(ctx.out.read_text())
    regions = {m["params"]["vertexRegion"] for m in config["llm"]["models"]}
    assert regions == {"eu"}


@then(parsers.parse('it lists "{first}" and "{second}" as to verify, with the reason'))
def lists(ctx: Ctx, first: str, second: str) -> None:
    # Note 122 §3: each persona runs on its own role, both on the partner model to verify.
    lines = [line for line in ctx.output.splitlines() if line.startswith("to verify:")]
    assert len(lines) == 2, lines
    for role, line in zip((first, second), sorted(lines), strict=True):
        assert line.startswith(f"to verify: {role}: ")
        assert "eu endpoint" in line


@then("the written configuration and keys contain no credential value")
def no_credentials(ctx: Ctx) -> None:
    config = ctx.out.read_text()
    keys = json.loads((ctx.out.parent / "keys.json").read_text())
    assert not any(key in config for key in keys.values())
    assert not looks_like_credential(config)
    assert "apiKey" not in json.dumps([m["params"] for m in json.loads(config)["llm"]["models"]])
