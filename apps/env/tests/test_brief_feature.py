"""Step definitions for features/brief.feature (design note 034). Offline: the memory pack."""

from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import CustomerBrief
from habitat_core.splits import DepartmentSplit, SplitLock, sealed_digest
from pytest_bdd import given, scenarios, then, when

from habitat_env.api import create_app
from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import Runtime

from .memory_pack import MemoryEnvironment, module
from .memory_workspace import make_workspace

scenarios("brief.feature")


class BriefedEnvironment(MemoryEnvironment):
    def brief(self, task_id: str) -> CustomerBrief:
        return CustomerBrief(task_id=task_id, persona="You are Ada.", goal="Cancel order o1.")


def briefed_module() -> ModuleType:
    pack = module()
    pack.environment = lambda domain, options: BriefedEnvironment(domain)  # type: ignore[attr-defined]
    return pack


class Ctx:
    def __init__(self) -> None:
        self.runtime: Runtime | None = None
        self.status = 0
        self.body: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def runtime_for(tmp_path: Path, pack: ModuleType) -> Runtime:
    runtime = load_runtime(
        make_workspace(tmp_path / "ws"), sealed_token="t", importer=lambda _: pack
    )
    assert isinstance(runtime, Runtime), runtime
    department = next(iter(runtime.departments))
    runtime.split_lock = SplitLock(
        version=0,
        policy="p",
        departments={
            department: DepartmentSplit(
                catalogue="c",
                train=("t1",),
                validation=("t3",),
                test=(sealed_digest(department, "t2"),),
            )
        },
    )
    return runtime


@given("the env runtime on a workspace with a briefed pack")
def briefed(ctx: Ctx, tmp_path: Path) -> None:
    ctx.runtime = runtime_for(tmp_path, briefed_module())


@given("the env runtime on a workspace with a pack that has no briefs")
def unbriefed(ctx: Ctx, tmp_path: Path) -> None:
    ctx.runtime = runtime_for(tmp_path, module())


def ask(ctx: Ctx, task: str) -> None:
    assert ctx.runtime is not None
    department = next(iter(ctx.runtime.departments))
    with TestClient(create_app(ctx.runtime)) as client:
        response = client.get(f"/departments/{department}/tasks/{task}/brief")
    ctx.status, ctx.body = response.status_code, response.json()


@when("the brief of a train task is requested")
def train_brief(ctx: Ctx) -> None:
    ask(ctx, "t1")


@when("the brief of a validation task is requested")
def validation_brief(ctx: Ctx) -> None:
    ask(ctx, "t3")


@when("the brief of a sealed task is requested")
def sealed_brief(ctx: Ctx) -> None:
    ask(ctx, "t2")


@then("it holds the persona and the goal")
def holds(ctx: Ctx) -> None:
    assert ctx.status == 200
    assert ctx.body["persona"] == "You are Ada."
    assert ctx.body["goal"] == "Cancel order o1."


@then("it is refused")
def refused(ctx: Ctx) -> None:
    assert ctx.status == 403


@then("it is not found")
def not_found(ctx: Ctx) -> None:
    assert ctx.status == 404
