"""Step definitions for features/stack_profile.feature (design note 101). Offline: the stack is
a data directory holding the gateway's render record, and `HABITAT_IN_CONTAINER`."""

import json
from pathlib import Path

import pytest
from habitat_core.jobs import JobSubmitted
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner, Result

from habitat_control import cli
from habitat_control.shell.jobstore import job_store
from tests.fake_services import REFERENCE

from .fake_services import copy_reference, layer_check

scenarios("stack_profile.feature")

REPO = REFERENCE.parents[1]
STACK_SERVICES = (
    "env=http://env:8080,rollout=http://rollout:8080,grader=http://grader:8080,"
    "learn=http://learn:8080"
)
LIVE_DAY = ("jobs", "submit", "town", "--executor", "live", "--regime", "fixed")
PERSON = ("jobs", "submit", "person", "--run", "commerce-demo")
JOBS: dict[str, tuple[str, ...]] = {
    "a live town day": LIVE_DAY,
    "a synthetic town day": ("jobs", "submit", "town", "--executor", "synthetic"),
    "a live town day with --direct": (*LIVE_DAY, "--direct"),
    "an experiment": ("jobs", "submit", "experiment", "allocation"),
    "a layer experiment": ("jobs", "submit", "experiment", "layers-check"),
    "a person on its personas": PERSON,
    "the scripted person": (
        *PERSON,
        "--scripted",
        str(REPO / "examples" / "commerce-demo" / "scripted" / "person.yaml"),
    ),
}
COMMANDS: dict[str, tuple[str, ...]] = {
    "an episode": ("episode", "--department", "retail", "--task", "1"),
}


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.result: Result | None = None
        self.profile = ""

    @property
    def gateway(self) -> Path:
        return self.tmp / "dev" / "gateway"

    def invoke(self, args: tuple[str, ...], profile: str) -> Result:
        """In a copy of the reference workspace holding a layer experiment on `profile`
        (note 123: an experiment names its profile)."""
        self.profile = profile
        root = self.tmp / "workspace" / "commerce-demo"
        if not root.exists():
            root = copy_reference(self.tmp / "workspace")
        layer_check(root, profile)
        self.result = CliRunner().invoke(
            cli.app, [*args, "--workspace", str(root), "--profile", profile]
        )
        return self.result


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def _stack(ctx: Ctx, monkeypatch: pytest.MonkeyPatch, *, in_container: bool = True) -> None:
    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.tmp))
    monkeypatch.setenv("HABITAT_SERVICES", STACK_SERVICES)
    monkeypatch.setenv("HABITAT_GATEWAY_URL", "http://agentgateway:4000")
    if in_container:
        monkeypatch.setenv("HABITAT_IN_CONTAINER", "1")
    else:
        monkeypatch.delenv("HABITAT_IN_CONTAINER", raising=False)
    ctx.gateway.mkdir(parents=True)
    (ctx.gateway / "keys.json").write_text("{}\n")


@given(parsers.parse('a stack whose gateway was rendered for the "{profile}" profile'))
def stack_rendered(ctx: Ctx, monkeypatch: pytest.MonkeyPatch, profile: str) -> None:
    _stack(ctx, monkeypatch)
    (ctx.gateway / "render.json").write_text(json.dumps({"profile": profile}) + "\n")


@given(parsers.parse('a stack whose gateway render record reads "{text}"'))
def stack_unreadable(ctx: Ctx, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    _stack(ctx, monkeypatch)
    (ctx.gateway / "render.json").write_text(text)


@given(parsers.parse('a native run whose gateway was rendered for the "{profile}" profile'))
def native_rendered(ctx: Ctx, monkeypatch: pytest.MonkeyPatch, profile: str) -> None:
    _stack(ctx, monkeypatch, in_container=False)
    (ctx.gateway / "render.json").write_text(json.dumps({"profile": profile}) + "\n")


@given("a stack whose gateway was rendered before the record existed")
def stack_without_record(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    _stack(ctx, monkeypatch)


@when(parsers.parse('{job} is submitted under the "{profile}" profile'))
def submitted(ctx: Ctx, job: str, profile: str) -> None:
    ctx.invoke(JOBS[job], profile)


@when(parsers.parse('{command} runs under the "{profile}" profile'))
def runs(ctx: Ctx, command: str, profile: str) -> None:
    ctx.invoke(COMMANDS[command], profile)


@then(parsers.parse('it is refused with exit 2, naming the "{rendered}" and "{asked}" profiles'))
def refused_naming_both(ctx: Ctx, rendered: str, asked: str) -> None:
    result = ctx.result
    assert result is not None
    assert result.exit_code == 2, result.output
    assert (
        f"the stack's gateway routes models for the {rendered} profile, not {asked}"
        in result.output
    ), result.output
    assert f"--profile {rendered}" in result.output, result.output
    assert f"make up PROFILE={asked}" in result.output, result.output


@then("it is refused with exit 2, naming the render record and how to re-render it")
def refused_unreadable(ctx: Ctx) -> None:
    result = ctx.result
    assert result is not None
    assert result.exit_code == 2, result.output
    assert "render.json" in result.output, result.output
    assert "make up" in result.output, result.output


@then("nothing is queued")
def nothing_queued(ctx: Ctx) -> None:
    assert job_store(ctx.tmp).read() == ()


@then("the run records nothing")
def records_nothing(ctx: Ctx) -> None:
    assert job_store(ctx.tmp).read() == ()
    scheduler = job_store(ctx.tmp).path.parent
    logs = [p for p in ctx.tmp.rglob("events.jsonl") if not p.is_relative_to(scheduler)]
    assert logs == [], logs


@then("it is queued")
def queued(ctx: Ctx) -> None:
    result = ctx.result
    assert result is not None
    assert result.exit_code == 0, result.output
    submitted = [
        e.payload for e in job_store(ctx.tmp).read() if isinstance(e.payload, JobSubmitted)
    ]
    assert submitted, result.output
    assert {s.job.profile for s in submitted} == {ctx.profile}


@when(parsers.parse('the gateway is rendered for the "{profile}" profile'))
def rendered(ctx: Ctx, profile: str) -> None:
    ctx.result = CliRunner().invoke(
        cli.app,
        [
            "gateway", "render", "--workspace", str(REFERENCE), "--profile", profile,
            "--out", str(ctx.tmp / "gateway" / "config.yaml"),
        ],
        env={"OLLAMA_BASE_URL": "http://host.docker.internal:11434/v1"},
    )  # fmt: skip


@then(parsers.parse('a render record beside the keys file names the "{profile}" profile'))
def record_names(ctx: Ctx, profile: str) -> None:
    result = ctx.result
    assert result is not None
    assert result.exit_code == 0, result.output
    assert (ctx.tmp / "gateway" / "keys.json").is_file()
    record = json.loads((ctx.tmp / "gateway" / "render.json").read_text())
    assert record == {"profile": profile}
