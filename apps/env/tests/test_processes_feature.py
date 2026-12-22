"""Step definitions for features/processes.feature (design note 044). Offline."""

import asyncio
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import ToolCall
from habitat_core.triage import Process
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.api import create_app
from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import Runtime, SessionOpened, SessionRequest

from .memory_pack import MemoryEnvironment, module
from .memory_workspace import make_workspace

scenarios("processes.feature")

PROCESSES = (
    Process(label="cancel", description="Cancel a pending order"),
    Process(label="inform", description="Answer a question"),
)


class ProcessEnvironment(MemoryEnvironment):
    def processes(self) -> tuple[Process, ...]:
        return PROCESSES

    def process_of(self, gold: tuple[ToolCall, ...]) -> str:
        return "cancel" if gold else "inform"


def module_with_processes() -> ModuleType:
    pack = module()
    pack.environment = lambda domain, options: ProcessEnvironment(domain)  # type: ignore[attr-defined]
    return pack


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.runtime: Runtime | None = None
        self.opened: SessionOpened | None = None
        self.listing: Any = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(make_workspace(tmp_path / "workspace"))


def runtime(ctx: Ctx, pack: ModuleType) -> None:
    found = load_runtime(ctx.root, sealed_token="gate-token", importer=lambda _: pack)
    assert isinstance(found, Runtime), found
    ctx.runtime = found


@given(parsers.parse('a runtime whose pack declares the processes "{first}" and "{second}"'))
def with_processes(ctx: Ctx, first: str, second: str) -> None:
    assert (first, second) == tuple(p.label for p in PROCESSES)
    runtime(ctx, module_with_processes())


@given("a runtime whose pack declares no processes")
def without_processes(ctx: Ctx) -> None:
    runtime(ctx, module())


@when("a session opens on a train task")
def opens(ctx: Ctx) -> None:
    assert ctx.runtime is not None
    request = SessionRequest(department="shop", task_id="t1", counterpart="replay")
    loop = asyncio.new_event_loop()
    try:
        ctx.opened = loop.run_until_complete(ctx.runtime.open(request, token=None))
    finally:
        loop.close()
    with TestClient(create_app(ctx.runtime)) as client:
        ctx.listing = client.get("/departments").json()


@then(parsers.parse('the opening carries the processes "{first}" and "{second}"'))
def carries(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.opened is not None
    assert tuple(p.label for p in ctx.opened.processes) == (first, second)
    assert ctx.opened.transcript, "the customer spoke first"


@then("the department listing carries them too")
def listing(ctx: Ctx) -> None:
    shop = next(d for d in ctx.listing if d["id"] == "shop")
    assert [p["label"] for p in shop["processes"]] == ["cancel", "inform"]


@then("the opening carries no processes")
def no_processes(ctx: Ctx) -> None:
    assert ctx.opened is not None
    assert ctx.opened.processes == ()
