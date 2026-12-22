"""Step definitions for features/sealed_traces.feature (design notes 067 and 095). Offline:
fakes."""

from pathlib import Path
from typing import Any

import pytest
from habitat_core.traces import SEALED_HEADER
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.runner import Settings, run_episode

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("sealed_traces.feature")


class Ctx:
    def __init__(self) -> None:
        self.fakes = FakeServices()
        self.settings: Settings | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("the reference workspace with fake services")
def reference(ctx: Ctx, tmp_path: Path) -> None:
    ctx.settings = settings_for(copy_reference(tmp_path), tmp_path / "runs")


@when(parsers.parse('"{agent}" runs an open episode on {department} task "{task}"'))
def open_episode(ctx: Ctx, agent: str, department: str, task: str) -> None:
    assert ctx.settings is not None
    run_episode(
        ctx.settings, REGISTRY, department=department, task_id=task, agent=agent, seed=0,
        run_id="commerce-demo", client=ctx.fakes.client,
    )  # fmt: skip


@then("no model endpoint the rollout received carries the sealed header")
def unmarked(ctx: Ctx) -> None:
    assert ctx.fakes.rollouts
    models: list[dict[str, Any]] = [
        found for body in ctx.fakes.rollouts for found in body["models"].values()
    ]
    assert models
    for found in models:
        headers = (found.get("params") or {}).get("extra_headers") or {}
        assert SEALED_HEADER not in headers


@then("no episode request the rollout received is marked sealed")
def request_unmarked(ctx: Ctx) -> None:
    """Design note 095: only the grader marks a request; control never does."""
    assert ctx.fakes.rollouts
    assert all(not body.get("sealed", False) for body in ctx.fakes.rollouts)
