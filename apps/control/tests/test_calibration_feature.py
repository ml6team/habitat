"""Step definitions for features/calibration.feature (design note 058). Offline."""

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from habitat_core.events import (
    Actor,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    Log,
    Payload,
    TaskQueued,
    append,
)
from habitat_core.jsonl import export_jsonl
from pytest_bdd import given, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.cli import app
from habitat_control.core.episode import run_started
from habitat_control.shell.runner import run_episode

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("calibration.feature")

T0 = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="control")
GRADER = Actor(kind="grader", id="grader")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.output = ""


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("a data directory with a workspace run of 2 simulated retail episodes")
def workspace_run(ctx: Ctx) -> None:
    settings = settings_for(ctx.root, ctx.data)
    for seed in (0, 1):
        run_episode(
            settings, REGISTRY, department="retail", task_id="1", agent="ava", seed=seed,
            run_id="commerce-demo", client=FakeServices().client,
        )  # fmt: skip


@given("a visit run with 1 human-played retail episode on the same task")
def visit_run(ctx: Ctx) -> None:
    settings = settings_for(ctx.root, ctx.data)
    payloads: list[tuple[Payload, Actor]] = [
        (run_started(settings.workspace, "visit-run", "local", 0), SYSTEM),
        (TaskQueued(department="retail", task_id="1", visit="v-1"), SYSTEM),
        (
            EpisodeStarted(
                agent="ava", department="retail", task_id="1", split="train", seed=0, visit="v-1"
            ),
            SYSTEM,
        ),
        (
            EpisodeGraded(
                episode_id="ep-visit",
                agent="ava",
                department="retail",
                task_id="1",
                outcome="fail",
                basis=("DB",),
                checks=(),
                reported=(),
                termination="customer_stop",
                governed=False,
                trajectory="sha256:" + "0" * 64,
            ),
            GRADER,
        ),
        (
            EpisodeCompleted(
                agent="ava", department="retail", task_id="1", passed=False, reward_basis=("DB",)
            ),
            SYSTEM,
        ),
    ]
    log: Log = ()
    for i, (payload, actor) in enumerate(payloads):
        log = append(
            log, run="visit-run", at=T0 + timedelta(seconds=i), actor=actor, payload=payload
        )
    (ctx.data / "visit-run").mkdir(parents=True)
    (ctx.data / "visit-run" / "events.jsonl").write_text(export_jsonl(log))


@given("a quarantined experiment arm with 1 simulated retail episode")
def quarantined(ctx: Ctx) -> None:
    shutil.copytree(ctx.data / "commerce-demo", ctx.data / "exp-principle-5-as_specified-s0")


@when("habitat experiment principle-3 runs with the report only")
def report(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.data))
    result = CliRunner().invoke(
        app, ["experiment", "principle-3", "--workspace", str(ctx.root), "--report"]
    )
    assert result.exit_code == 0, result.output
    ctx.output = result.output


@then("it prints a retail row with 2 simulated and 1 human episodes")
def retail_row(ctx: Ctx) -> None:
    assert "read 2 runs: commerce-demo, visit-run" in ctx.output
    retail = next(line for line in ctx.output.splitlines() if line.startswith("retail "))
    assert "  0/2 " in retail
    assert "  0/1 " in retail
    assert "+0.00" in retail


@then("it prints the advice for the departments without human episodes")
def advice(ctx: Ctx) -> None:
    assert "- telecom: 0 human-played episodes; collect at least 10 more" in ctx.output
    assert "- retail: 1 human-played episodes; collect at least 9 more" in ctx.output
    assert "make play SEAT=customer" in ctx.output
