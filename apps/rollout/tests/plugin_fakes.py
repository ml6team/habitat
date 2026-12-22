"""Fakes for the plugin scenarios: a sandbox that records every payload, a desk and tools.

The fake sandbox stands in for the runner: it executes a plugin's hook on the payload's
inputs, here in the test process, and answers as the worker does (an answer, or an error).
The rollout itself never executes plugin code; that is what these tests check.
"""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from habitat_core.domain import ToolResult
from habitat_core.plugins import Plugin, plugin_from_source
from pydantic import JsonValue

from habitat_rollout.shell.plugins import PluginAnswer
from habitat_rollout.shell.ports import Exchange

ROOT = Path(__file__).resolve().parents[3]
SEED_FILE = ROOT / "fixtures" / "library-desk" / "plugins" / "argument_repair.py"


def seed_plugin() -> Plugin:
    found = plugin_from_source("argument_repair", SEED_FILE.read_text(encoding="utf-8"))
    assert isinstance(found, Plugin), found
    return found


def hook_of(source: str, hook: str) -> Callable[..., object]:
    namespace: dict[str, Any] = {}
    exec(compile(source, "<test plugin>", "exec"), namespace)  # test fixtures only
    return cast("Callable[..., object]", namespace[hook])


class RecordingSandbox:
    """Answers hook calls as the worker would; `timeout` makes every call time out."""

    def __init__(self, timeout: bool = False, seconds: float = 0.4) -> None:
        self.payloads: list[dict[str, JsonValue]] = []
        self.timeout = timeout
        self.seconds = seconds

    async def call(self, payload: dict[str, JsonValue]) -> PluginAnswer:
        self.payloads.append(payload)
        if self.timeout:
            return PluginAnswer(error="sandbox timeout", seconds=self.seconds)
        hook = str(payload["hook"])
        second = payload["tool"] if hook == "on_call" else payload["result"]
        inputs = json.loads(json.dumps([payload["call"], second]))
        try:
            answer = hook_of(str(payload["source"]), hook)(*inputs)
        except Exception as error:
            return PluginAnswer(error=f"raised {type(error).__name__}: {error}", seconds=0.4)
        return PluginAnswer(answer=cast(JsonValue, answer), seconds=self.seconds)


class FakeDesk:
    def __init__(self) -> None:
        self.heard: list[str] = []

    async def say(self, content: str) -> Exchange:
        self.heard.append(content)
        return Exchange(turns=(), ended=True, termination="customer_stop")

    async def listen(self, after: int) -> Exchange:
        return Exchange(turns=(), ended=False)


class FakeTools:
    def __init__(self, failing: frozenset[str] = frozenset()) -> None:
        self.failing = failing
        self.calls: list[tuple[str, dict[str, JsonValue]]] = []
        self.results: list[ToolResult] = []

    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        self.calls.append((name, arguments))
        if name in self.failing:
            result = ToolResult(call_id=call_id, content="validation error: query", error=True)
        else:
            result = ToolResult(call_id=call_id, content=f"{name} found Ada Okafor, M1005")
        self.results.append(result)
        return result
