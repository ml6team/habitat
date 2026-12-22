"""Step definitions for features/pools.feature (design note 104). Needs the τ clone.

The runtime holds one department on the τ pack's telecom domain, in a workspace written to a
temporary directory. Its customer is scripted: it says the task's reason for calling, so no
model is called. Every step of a scenario runs on one event loop, as in sessions.feature.
"""

import asyncio
from collections.abc import Coroutine, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.domain import CounterpartReply, Message, ModelEndpoint, Turn
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.api import create_app
from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import Runtime, SessionOpened, SessionRequest

pytestmark = pytest.mark.tau

scenarios("pools.feature")

TAU_PACK = Path(__file__).resolve().parents[3] / "packs" / "tau"
DEPARTMENT = "telecom"

FILES: dict[str, object] = {
    "habitat.yaml": {
        "version": 0,
        "name": "telecom_town",
        "packs": {"tau": {"source": str(TAU_PACK)}},
    },
    "org.yaml": {
        "version": 0,
        "departments": [
            {"id": DEPARTMENT, "name": "Telecom", "pack": "tau", "domain": "telecom"},
        ],
    },
    "agents/ana.yaml": {
        "version": 0,
        "id": "ana",
        "name": "Ana",
        "role_card": "Technical support.",
        "badges": [DEPARTMENT],
        "harness": "habitat.dspy_react",
        "modules": ["resolve"],
    },
    "models.yaml": {
        "version": 0,
        "backends": {"fake": {"kind": "openai_compatible", "base_url_env": "FAKE_LLM_BASE_URL"}},
        "roles": ["agent.ana.resolve", f"customer.{DEPARTMENT}"],
        "profiles": {"test": {"*": {"backend": "fake", "model": "fake-model"}}},
    },
    "telemetry.yaml": {"version": 0, "pipelines": {"trace_store": False}},
    "constitution/budgets.yaml": {"version": 0, "default": {"tokens": 1000}},
}


class Opening:
    """A scripted customer: the task's reason for calling, the same on every turn."""

    kind: Literal["replay"] = "replay"

    def __init__(self, line: str) -> None:
        self.line = line

    def respond(self, transcript: tuple[Turn, ...]) -> CounterpartReply:
        return CounterpartReply(message=self.line)


def scripted_tau(name: str) -> ModuleType:
    """The τ pack with its simulated customer swapped for the scripted one."""
    import habitat_pack_tau

    module = ModuleType(name)

    def counterpart(env: Any, task_id: str, model: ModelEndpoint | None) -> Opening:
        return Opening(env.brief(task_id).goal)

    module.environment = habitat_pack_tau.environment  # type: ignore[attr-defined]
    module.evaluation = habitat_pack_tau.evaluation  # type: ignore[attr-defined]
    module.counterpart = counterpart  # type: ignore[attr-defined]
    return module


def make_workspace(root: Path) -> Path:
    for name, data in FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, sort_keys=False))
    return root


class Ctx:
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.runtime: Runtime | None = None
        self.task_set = ""
        self.task_id = ""
        self.status = 0
        self.body: Any = None
        self.opened: SessionOpened | None = None

    def run[T](self, work: Coroutine[Any, Any, T]) -> T:
        return self.loop.run_until_complete(work)

    def live_runtime(self) -> Runtime:
        assert self.runtime is not None
        return self.runtime


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    loop = asyncio.new_event_loop()
    yield Ctx(loop)
    loop.close()


@given("the runtime with the τ pack's telecom department")
def telecom_runtime(ctx: Ctx, tau_data_dir: Path, tmp_path: Path) -> None:
    runtime = load_runtime(
        make_workspace(tmp_path / "workspace"), sealed_token="gate", importer=scripted_tau
    )
    assert isinstance(runtime, Runtime), runtime
    ctx.runtime = runtime


@when(parsers.parse('the pool listing of the task set "{name}" is asked for'))
def asked_for(ctx: Ctx, name: str) -> None:
    ctx.task_set = name
    with TestClient(create_app(ctx.live_runtime())) as client:
        response = client.get(f"/departments/{DEPARTMENT}/pools/{name}")
    ctx.status, ctx.body = response.status_code, response.json()


@then("it answers 404 naming the set")
def not_found(ctx: Ctx) -> None:
    assert ctx.status == 404
    assert repr(ctx.task_set) in ctx.body["detail"]


@then(parsers.parse("it lists {count:d} tasks, each with its case type and no content"))
def listed(ctx: Ctx, count: int) -> None:
    assert ctx.status == 200
    assert ctx.body["department"] == DEPARTMENT
    assert ctx.body["task_set"] == ctx.task_set
    tasks = ctx.body["tasks"]
    assert len(tasks) == count
    assert len({t["id"] for t in tasks}) == count
    assert all(set(t) == {"id", "case_type"} for t in tasks)
    assert {t["case_type"] for t in tasks} == {"mms_issue", "mobile_data_issue", "service_issue"}
    catalogue = {t.id for t in ctx.live_runtime().department(DEPARTMENT).environment.catalogue()}
    assert not catalogue & {t["id"] for t in tasks}


@given(parsers.parse('a task of the "{name}" set outside the catalogue'))
def pool_task(ctx: Ctx, name: str) -> None:
    ctx.task_id = ctx.live_runtime().pool(DEPARTMENT, name).tasks[0].id


@when("a session is opened on it with the scripted customer")
def opened(ctx: Ctx) -> None:
    request = SessionRequest(department=DEPARTMENT, task_id=ctx.task_id, counterpart="replay")
    ctx.opened = ctx.run(ctx.live_runtime().open(request, token=None))


@then("the session opens with the task's policy and tools")
def opens_with_policy_and_tools(ctx: Ctx) -> None:
    runtime, opened = ctx.live_runtime(), ctx.opened
    assert opened is not None
    env = runtime.department(DEPARTMENT).environment
    agent_tools = tuple(t for t in env.tools(ctx.task_id) if t.side == "agent")
    assert opened.policy == env.policy()
    assert agent_tools
    assert opened.tools == agent_tools
    assert not opened.ended
    said = opened.transcript[-1]
    assert isinstance(said, Message)
    assert said.role == "customer"
    live = runtime.live(opened.session_id)
    assert live.session.task.id == ctx.task_id
    assert live.state.digest == env.reset(ctx.task_id, 0).digest
