"""Step definitions for features/ladder.feature (design note 109 §6). Offline: control's ladder
over the real sandbox code (the suite runner and the plugin host, loaded from their files and
run in-process, as the runner's `POST /call/plugin` runs them), the workspace's plugins and
suites, and recorded train episodes."""

import importlib.util
import json
import shutil
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from habitat_core.domain import Message, ToolCall, ToolResult, ToolSpec, Turn
from habitat_core.events import PluginRungs
from habitat_core.learning import LadderResult
from habitat_core.plugins import SuiteReport
from habitat_core.workshop import Bundle, BundlePlugin
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.ladder import Recorded, climb
from habitat_control.shell.plugins import seed_plugin
from habitat_control.shell.runner import ensure_run

from .fake_services import settings_for

scenarios("ladder.feature")

REPO = Path(__file__).resolve().parents[3]
TAU_TOWN = REPO / "examples" / "commerce-demo"
SANDBOX_SRC = REPO / "apps" / "sandbox" / "src" / "habitat_sandbox"
RUN = "commerce-demo"


def sandbox_module(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"sandbox_{name}", SANDBOX_SRC / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tool(name: str, kind: str, *properties: str) -> ToolSpec:
    return ToolSpec.model_validate(
        {
            "name": name,
            "description": name.replace("_", " "),
            "parameters": {
                "type": "object",
                "properties": {p: {"type": "string"} for p in properties},
                "required": list(properties),
            },
            "kind": kind,
        }
    )


TOOLS = {
    t.name: t
    for t in (
        tool("find_user_id_by_email", "read", "email"),
        tool("get_user_details", "read", "user_id"),
        tool("get_order_details", "read", "order_id"),
        tool("cancel_pending_order", "write", "order_id", "reason"),
    )
}


def episode(name: str, task: str, *calls: tuple[str, dict[str, JsonValue]]) -> Recorded:
    turns: list[Turn] = [Message(role="customer", content="Please help with my order.")]
    for n, (tool_name, arguments) in enumerate(calls):
        turns.append(ToolCall(id=f"c{n}", name=tool_name, arguments=arguments))
        turns.append(ToolResult(call_id=f"c{n}", content="ok", error=False))
    turns.append(Message(role="agent", content="Done."))
    return Recorded(episode=name, task=task, passed=True, transcript=tuple(turns))


LOOKED_UP_AND_CANCELLED = episode(
    "t-1",
    "retail/1",
    ("find_user_id_by_email", {"email": "sara.doe@example.com"}),
    ("get_order_details", {"order_id": "#W2611340"}),
    ("cancel_pending_order", {"order_id": "#W2611340", "reason": "no longer needed"}),
)


class LocalRunner:
    """The sandbox runner's `plugin` entry point, in-process: the suite runner for `test`, the
    plugin host for `sealed` and `replay`; every payload is recorded."""

    def __init__(self, suites: Path) -> None:
        self.suites = suites
        self.suite = sandbox_module("plugin_suite")
        self.host = sandbox_module("plugin_host")
        self.payloads: list[dict[str, Any]] = []

    def test(self, payload: Mapping[str, JsonValue]) -> tuple[SuiteReport, str]:
        self.payloads.append(dict(payload))
        report = self.suite.run(dict(payload), SANDBOX_SRC / "worker.py", self.suites)
        return SuiteReport.model_validate(report), "test"

    def sealed(self, payload: Mapping[str, JsonValue]) -> tuple[SuiteReport, str]:
        self.payloads.append(dict(payload))
        answer = self.host.serve(json.dumps(payload).encode(), SANDBOX_SRC / "worker.py")
        return SuiteReport.model_validate_json(answer), "test"

    def replay(self, payload: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
        self.payloads.append(dict(payload))
        answer = self.host.serve(json.dumps(payload).encode(), SANDBOX_SRC / "worker.py")
        return json.loads(answer)

    def ops(self) -> list[str]:
        return [str(p.get("op")) for p in self.payloads]


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = tmp / "commerce-demo"
        shutil.copytree(TAU_TOWN, self.root, ignore=shutil.ignore_patterns("runs", ".data"))
        self.data = tmp / "runs"
        self.runner = LocalRunner(self.root / "constitution" / "plugins")
        self.child = Bundle()
        self.episodes: list[Recorded] = [LOOKED_UP_AND_CANCELLED]
        self.result: LadderResult | None = None

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def bundle_of(ctx: Ctx, name: str, source: str | None = None) -> Bundle:
    seed = seed_plugin(ctx.settings(), name)
    assert seed.manifest is not None
    found = BundlePlugin(source=source or seed.source, manifest=seed.manifest)
    return Bundle(plugins={name: found})


REFUSES_WRITES = """
def on_call(event, state):
    if event["tool"]["kind"] == "write":
        return {"refusal": "No writes at all."}
    return None
"""


@given(parsers.parse('a candidate of "{name}" that refuses every write'))
def refuses_writes(ctx: Ctx, name: str) -> None:
    ctx.child = bundle_of(ctx, name, REFUSES_WRITES)


@given(parsers.parse('the workspace\'s plugin "{name}"'))
def workspace(ctx: Ctx, name: str) -> None:
    ctx.child = bundle_of(ctx, name)


@given(
    parsers.parse(
        'a candidate of "{name}" that also refuses "{refused}", which its suite never calls'
    )
)
def refuses_more(ctx: Ctx, name: str, refused: str) -> None:
    seed = bundle_of(ctx, name).plugins[name]
    source = seed.source.replace(
        '    call = event["call"]\n',
        f'    call = event["call"]\n    if call["name"] == "{refused}":\n'
        '        return {"refusal": "Not this one."}\n',
    )
    assert source != seed.source
    ctx.child = Bundle(plugins={name: seed.model_copy(update={"source": source})})


@given(parsers.parse('a recorded passing train episode on another task that called "{name}"'))
def canary_episode(ctx: Ctx, name: str) -> None:
    ctx.episodes.append(episode("t-9", "retail/9", (name, {"user_id": "sara_doe_496"})))


@when("control climbs it up the ladder")
def climbs(ctx: Ctx) -> None:
    settings = ctx.settings()
    ctx.result = climb(
        settings,
        ensure_run(settings, RUN),
        child=ctx.child,
        runner=ctx.runner,
        tools=TOOLS,
        episodes=tuple(ctx.episodes),
        replay_tasks=frozenset({"retail/1"}),
    )


def rungs(ctx: Ctx) -> list[tuple[str, bool]]:
    assert ctx.result is not None
    return [(r.rung, r.passed) for r in ctx.result.rungs]


@then("the climb stops at the suite naming a failing case")
def stops_at_suite(ctx: Ctx) -> None:
    assert rungs(ctx) == [("static", True), ("suite", False)]
    assert ctx.result is not None
    assert not ctx.result.passed
    assert ctx.result.rungs[-1].reasons


@then("no replay or canary ran")
def no_replay(ctx: Ctx) -> None:
    assert "replay" not in ctx.runner.ops()
    assert "sealed" not in ctx.runner.ops()


@then("PluginRungs is recorded by the system")
def recorded(ctx: Ctx) -> None:
    log = ensure_run(ctx.settings(), RUN).read()
    found = [(e.actor.kind, e.payload) for e in log if isinstance(e.payload, PluginRungs)]
    assert len(found) == 1
    actor, rungs = found[0]
    assert actor == "system"
    assert not rungs.passed


@then("it passes the static, suite, sealed, replay and canary rungs")
def passes_all(ctx: Ctx) -> None:
    assert rungs(ctx) == [
        ("static", True),
        ("suite", True),
        ("sealed", True),
        ("replay", True),
        ("canary", True),
    ], ctx.result
    assert ctx.result is not None
    assert ctx.result.passed
    assert set(ctx.result.plugins) == set(ctx.child.plugins)


@then("it passes the static, suite, sealed and replay rungs")
def passes_four(ctx: Ctx) -> None:
    assert rungs(ctx)[:4] == [
        ("static", True),
        ("suite", True),
        ("sealed", True),
        ("replay", True),
    ], ctx.result


@then("it fails the canary rung as a phantom guardrail")
def fails_canary(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert rungs(ctx)[-1] == ("canary", False)
    assert any("phantom guardrail" in r for r in ctx.result.rungs[-1].reasons)
    assert not ctx.result.passed
