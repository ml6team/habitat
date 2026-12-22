"""`habitat gateway render`: a configuration without plaintext keys, and a private keys file."""

import json
import stat
from pathlib import Path

from typer.testing import CliRunner, Result

from habitat_control.cli import app

REPO = Path(__file__).resolve().parents[3]


def test_render_writes_hashed_config_and_private_keys(tmp_path: Path) -> None:
    out = tmp_path / "gateway" / "config.yaml"
    result = CliRunner().invoke(
        app,
        [
            "gateway",
            "render",
            "--workspace",
            str(REPO / "examples" / "commerce-demo"),
            "--out",
            str(out),
        ],
        env={"OLLAMA_BASE_URL": "http://host.docker.internal:11434/v1"},
    )
    assert result.exit_code == 0, result.output
    keys = json.loads((tmp_path / "gateway" / "keys.json").read_text())
    config = out.read_text()
    assert keys
    assert not any(key in config for key in keys.values())
    assert stat.S_IMODE((tmp_path / "gateway" / "keys.json").stat().st_mode) == 0o600


def test_render_refuses_unresolved_backend(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app,
        [
            "gateway",
            "render",
            "--workspace",
            str(REPO / "examples" / "commerce-demo"),
            "--out",
            str(tmp_path / "c.yaml"),
        ],
        env={"OLLAMA_BASE_URL": ""},
    )
    assert result.exit_code == 2
    assert "OLLAMA_BASE_URL" in result.output


def test_render_reads_the_judging_network_from_the_environment(tmp_path: Path) -> None:
    """Note 097: compose names the judging network for gateway-config; the rendered listeners
    then serve only judge keys from it, and refuse a value that is not an IP network."""
    out = tmp_path / "gateway" / "config.yaml"

    def render(judging: str) -> Result:
        return CliRunner().invoke(
            app,
            [
                "gateway",
                "render",
                "--workspace",
                str(REPO / "examples" / "commerce-demo"),
                "--out",
                str(out),
            ],
            env={
                "OLLAMA_BASE_URL": "http://host.docker.internal:11434/v1",
                "HABITAT_JUDGING_CIDR": judging,
            },
        )

    result = render("10.231.7.0/24")
    assert result.exit_code == 0, result.output
    config = json.loads(out.read_text())
    llm = config["llm"]["policies"]["authorization"]["rules"]
    mcp = config["mcp"]["policies"]["authorization"]["rules"]
    assert any('cidr("10.231.7.0/24")' in r["require"] and "judge." in r["require"] for r in llm)
    assert any('cidr("10.231.7.0/24")' in r["require"] for r in mcp)
    refused = render("10.231.7.0/24 || true")
    assert refused.exit_code != 0
    assert "judging network" in refused.output


def test_b15923_the_rendered_tracing_stamps_every_span_with_the_environment(
    tmp_path: Path,
) -> None:
    """Design note 159 §2a (B159.23): one gateway serves one environment, so its tracing policy
    records `habitat.environment` as a constant on every span, model calls and tool calls
    alike. The environment is the one compose names, else the workspace's first."""
    out = tmp_path / "gateway" / "config.yaml"

    def attributes(environ: dict[str, str]) -> dict[str, str]:
        result = CliRunner().invoke(
            app,
            [
                "gateway",
                "render",
                "--workspace",
                str(REPO / "examples" / "commerce-demo"),
                "--out",
                str(out),
            ],
            env={"OLLAMA_BASE_URL": "http://host.docker.internal:11434/v1", **environ},
        )
        assert result.exit_code == 0, result.output
        found = json.loads(out.read_text())["frontendPolicies"]["tracing"]["attributes"]
        assert isinstance(found, dict)
        return found  # type: ignore[return-value]

    named = attributes({"HABITAT_ENVIRONMENT": "support-desk"})
    # A string literal of the gateway's expression language: a constant, read from no request.
    assert named["habitat.environment"] == '"support-desk"'
    assert named["habitat.sealed"] == 'request.headers["habitat-sealed"]'
    first = attributes({"HABITAT_ENVIRONMENT": ""})
    assert first["habitat.environment"] == '"commerce-demo"'
