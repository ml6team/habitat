"""Step definitions for features/plugin_host.feature (design note 051).

The offline scenarios call the worker's `plugin` entry point in this process with fixture
source; the `docker` scenarios run the same entry point under runsc, with the worker's
siblings mounted as the runner mounts them.
"""

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_sandbox.api import WORKER_TARGET, worker_mounts
from habitat_sandbox.core import SandboxResult, SandboxSpec
from habitat_sandbox.plugin_host import rules
from habitat_sandbox.shell.docker import DockerSandbox
from habitat_sandbox.worker import plugin

from .strategies import TEST_IMAGE

scenarios("plugin_host.feature")

ROOT = Path(__file__).resolve().parents[3]
SEED = ROOT / "fixtures" / "library-desk" / "plugins" / "argument_repair.py"
FIND_MEMBER = {
    "name": "find_member",
    "description": "Find members.",
    "kind": "read",
    "parameters": {
        "type": "object",
        "properties": {"query": {"title": "Query", "type": "string"}},
        "required": ["query"],
    },
}
WRAPPED = {
    "name": "find_member",
    "arguments": {"query": {"type": "string", "value": "ada@example.org"}},
}


@dataclass
class Ctx:
    source: str = ""
    hooks: list[str] = field(default_factory=lambda: ["on_call"])
    marker: Path | None = None
    answer: dict[str, Any] = field(default_factory=lambda: dict[str, Any]())
    result: SandboxResult | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(marker=tmp_path / "marker")


def ask(ctx: Ctx, op: str, call: object = None, tool: object = None) -> None:
    payload = {"op": op, "plugin": "candidate", "source": ctx.source, "hooks": ctx.hooks,
               "hook": "on_call", "call": call, "tool": tool}  # fmt: skip
    ctx.answer = json.loads(plugin(json.dumps(payload).encode()))


@given("plugin source that imports os and would write a marker when loaded")
def writes_marker(ctx: Ctx) -> None:
    assert ctx.marker is not None
    ctx.source = (
        "import os\n"
        f"MARK = open({str(ctx.marker)!r}, 'w')\n"
        "def on_call(call, tool):\n    return None\n"
    )


@given("plugin source whose on_call returns the names json exposes")
def json_names(ctx: Ctx) -> None:
    ctx.source = (
        "import json\n\ndef on_call(call, tool):\n    return {'refusal': ' '.join(dir(json))}\n"
    )


@given(parsers.parse('the seed plugin "{name}"'))
def seed(ctx: Ctx, name: str) -> None:
    assert name == "argument_repair"
    ctx.source = SEED.read_text(encoding="utf-8")


@given("plugin source whose on_call raises a KeyError")
def raises(ctx: Ctx) -> None:
    ctx.source = "def on_call(call, tool):\n    return call['missing']\n"


@given("plugin source whose on_call loops forever")
def loops(ctx: Ctx) -> None:
    ctx.source = "def on_call(call, tool):\n    while True:\n        pass\n"


@when("the worker is asked to call its on_call hook")
def asked(ctx: Ctx) -> None:
    ask(ctx, "call", {"name": "find_member", "arguments": {}}, FIND_MEMBER)


@when("the worker calls its on_call hook on find_member with a schema-wrapped query")
def calls_seed(ctx: Ctx) -> None:
    ask(ctx, "call", WRAPPED, FIND_MEMBER)


@when("the worker loads it")
def loads(ctx: Ctx) -> None:
    ask(ctx, "load")


@then(parsers.parse('the answer is a refusal under the rule "{rule}"'))
def refusal(ctx: Ctx, rule: str) -> None:
    assert ctx.answer["answer"] is None
    assert any(p["rule"] == rule for p in ctx.answer["problems"]), ctx.answer
    assert str(ctx.answer["error"]).startswith("refused:")


@then("no marker was written")
def no_marker(ctx: Ctx) -> None:
    assert ctx.marker is not None
    assert not ctx.marker.exists()


@then("the names are only those the rules allow for json")
def only_allowed(ctx: Ctx) -> None:
    names = {n for n in str(ctx.answer["answer"]["refusal"]).split() if not n.startswith("_")}
    assert names == set(rules.ALLOWED["json"])
    assert "codecs" not in names


@then(parsers.parse('the decision is the call with the query "{query}"'))
def repaired(ctx: Ctx, query: str) -> None:
    answer = ctx.answer if ctx.result is None else json.loads(ctx.result.stdout)
    assert answer["error"] is None, answer
    assert rules.call_decision(WRAPPED, answer["answer"]) == ("call", {"query": query})


@then("the answer reports the hook's error and no decision")
def hook_error(ctx: Ctx) -> None:
    assert ctx.answer["answer"] is None
    assert str(ctx.answer["error"]).startswith("raised KeyError")


@then(parsers.parse('it reports the hooks "{hooks}"'))
def reports_hooks(ctx: Ctx, hooks: str) -> None:
    assert ctx.answer["hooks"] == hooks.split(", ")
    assert ctx.answer["problems"] == []


# --- Under gVisor ---------------------------------------------------------------------------


def runsc(wall_s: float = 20.0) -> DockerSandbox:
    spec = SandboxSpec(
        image=TEST_IMAGE,
        runtime="runsc",
        wall_s=wall_s,
        ro_mounts=worker_mounts(),
        worker_command=("python", "-I", WORKER_TARGET),
    )
    return DockerSandbox(spec=spec)


def under_runsc(ctx: Ctx, wall_s: float = 20.0) -> None:
    payload = {
        "op": "call",
        "plugin": "argument_repair",
        "source": ctx.source,
        "hooks": ctx.hooks,
        "hook": "on_call",
        "call": WRAPPED,
        "tool": FIND_MEMBER,
    }
    ctx.result = runsc(wall_s).call("plugin", json.dumps(payload).encode())


@when("its on_call hook is called under runsc on find_member with a schema-wrapped query")
def seed_under_runsc(ctx: Ctx, test_image: str) -> None:
    under_runsc(ctx)
    assert ctx.result is not None
    assert ctx.result.outcome == "ok", ctx.result.stderr_tail
    assert ctx.result.runtime == "runsc"


@when("its on_call hook is called under runsc with a two second wall clock")
def loop_under_runsc(ctx: Ctx, test_image: str) -> None:
    under_runsc(ctx, wall_s=2.0)


@then("it is reported as a timeout")
def timeout(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.outcome == "timeout"


@then("the container no longer exists")
def gone(ctx: Ctx) -> None:
    assert ctx.result is not None
    listed = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name=habitat-sbx-{ctx.result.call_id}", "-q"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert listed.stdout.strip() == ""
