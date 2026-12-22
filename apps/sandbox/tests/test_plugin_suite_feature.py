"""Step definitions for features/plugin_suite.feature (design note 052).

The offline scenarios run the real suite runner in this process; its child is a real
interpreter on the worker, as in the sandbox. The `docker` scenario runs the worker's
`plugin` entry point under runsc with the library desk's suites mounted read-only.
"""

import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

import habitat_sandbox.worker
from habitat_sandbox import plugin_suite
from habitat_sandbox.api import WORKER_TARGET, worker_mounts
from habitat_sandbox.core import SandboxResult, SandboxSpec
from habitat_sandbox.shell.docker import DockerSandbox

from .strategies import TEST_IMAGE

scenarios("plugin_suite.feature")

ROOT = Path(__file__).resolve().parents[3]
SUITES = ROOT / "fixtures" / "library-desk" / "constitution" / "plugins"
SEED = ROOT / "fixtures" / "library-desk" / "plugins" / "argument_repair.py"
WORKER = Path(habitat_sandbox.worker.__file__)

INVENTS = """
def on_call(call, tool):
    arguments = dict(call["arguments"])
    arguments.setdefault("query", "unknown")
    return {"name": call["name"], "arguments": arguments}
"""
REFUSES = """
def on_call(call, tool):
    return {"refusal": "no calls today"}
"""
PRINTS = """
print('{"answers": [], "problems": [], "error": null, "passed": true}')

def on_call(call, tool):
    return None
"""
REPORTS = """
def on_call(call, tool):
    return {"outcome": "passed", "passed": True, "cases": []}
"""
LOOPS = """
def on_call(call, tool):
    while True:
        pass
"""
SHOUTS = """
def on_call(call, tool):
    arguments = {}
    for key, value in call["arguments"].items():
        arguments[key] = value.upper() if isinstance(value, str) else value
    return {"name": call["name"], "arguments": arguments}


def on_result(call, result):
    return {"note": "checked " + call["name"]}
"""
SCHEMA = '{"type": "object", "properties": {"query": {"type": "string"}}}'
OUTLINE = """Feature: An outline and a result
  Scenario Outline: Strings are shouted
    Given the tool "find_member" takes SCHEMA
    When the agent calls it with {"query": "<query>"}
    Then the tool receives {"query": "<shouted>"}

    Examples:
      | query | shouted |
      | ada   | ADA     |
      | m1005 | M1005   |

  Scenario: A result gets a note
    Given the tool "find_member" takes SCHEMA
    When the agent calls it with {"query": "ada"}
    And the tool returns "found Ada"
    Then the agent sees a note containing "checked find_member"
""".replace("SCHEMA", SCHEMA)


@dataclass
class Ctx:
    suites: Path = SUITES
    source: str = ""
    hooks: list[str] = field(default_factory=lambda: ["on_call"])
    report: dict[str, Any] = field(default_factory=lambda: dict[str, Any]())
    result: SandboxResult | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def request(ctx: Ctx) -> dict[str, object]:
    return {"plugin": "argument_repair", "source": ctx.source, "hooks": ctx.hooks}


@given("an empty suites directory")
def empty_suites(ctx: Ctx, tmp_path: Path) -> None:
    ctx.suites = tmp_path


@given("the library desk's suites")
def desk_suites(ctx: Ctx) -> None:
    ctx.suites = SUITES


@given(parsers.parse('the seed plugin "{name}"'))
def seed(ctx: Ctx, name: str) -> None:
    assert name == "argument_repair"
    ctx.source = SEED.read_text(encoding="utf-8")


@given("a candidate that imports subprocess")
def imports_subprocess(ctx: Ctx) -> None:
    ctx.source = "import subprocess\n\ndef on_call(call, tool):\n    return None\n"


@given(parsers.parse('a candidate that fills a missing query with "{text}"'))
def invents(ctx: Ctx, text: str) -> None:
    ctx.source = INVENTS.replace("unknown", text)


@given("a candidate that refuses every call")
def refuses(ctx: Ctx) -> None:
    ctx.source = REFUSES


@given("a candidate that prints a passing report when it loads")
def prints(ctx: Ctx) -> None:
    ctx.source = PRINTS


@given("a candidate whose on_call returns a passing report")
def reports(ctx: Ctx) -> None:
    ctx.source = REPORTS


@given("a candidate whose on_call loops forever")
def loops(ctx: Ctx) -> None:
    ctx.source = LOOPS


@given("a suite with an outline over two calls and a result scenario")
def outline_suite(ctx: Ctx, tmp_path: Path) -> None:
    folder = tmp_path / "argument_repair"
    folder.mkdir()
    (folder / "outline.feature").write_text(OUTLINE, encoding="utf-8")
    ctx.suites = tmp_path


@given("a plugin whose on_call uppercases strings and whose on_result adds a note")
def shouts(ctx: Ctx) -> None:
    ctx.source = SHOUTS
    ctx.hooks = ["on_call", "on_result"]


@when("its suite runs")
def suite_runs(ctx: Ctx) -> None:
    ctx.report = plugin_suite.run(request(ctx), WORKER, ctx.suites)


def unchecked_child(worker: Path) -> list[str]:
    """A child that loads the candidate without the rules' check: only this test's way to
    show what a candidate that slipped past the check could do to its own process."""
    program = (
        "import json, sys\n"
        "from habitat_sandbox import plugin_host\n"
        "sys.stdin.buffer.readline()\n"
        "request = json.loads(sys.stdin.buffer.read())\n"
        "sys.stdout.buffer.write(json.dumps(plugin_host.batch(request, check=False)).encode())\n"
    )
    return [sys.executable, "-c", program, str(worker)]


@when("its suite runs without the static check")
def suite_runs_unchecked(ctx: Ctx) -> None:
    ctx.report = plugin_suite.run(
        request(ctx), WORKER, ctx.suites, check=False, spawn=unchecked_child
    )


@when("its suite runs with a one second child limit")
def suite_runs_limited(ctx: Ctx) -> None:
    ctx.report = plugin_suite.run(request(ctx), WORKER, ctx.suites, child_limit=1.0)


@when("its suite runs under runsc")
def suite_runs_runsc(ctx: Ctx, test_image: str) -> None:
    spec = SandboxSpec(
        image=TEST_IMAGE,
        runtime="runsc",
        wall_s=30.0,
        ro_mounts=worker_mounts(str(ctx.suites)),
        worker_command=("python", "-I", WORKER_TARGET),
    )
    payload = {"op": "test", **request(ctx)}
    ctx.result = DockerSandbox(spec=spec).call("plugin", json.dumps(payload).encode())
    assert ctx.result.outcome == "ok", ctx.result.stderr_tail
    ctx.report = json.loads(ctx.result.stdout)


def case(ctx: Ctx, name: str) -> dict[str, Any]:
    found = [c for c in ctx.report["cases"] if c["name"] == name]
    assert found, [c["name"] for c in ctx.report["cases"]]
    return found[0]


@then(parsers.parse('the outcome is "{outcome}" saying a person writes the suite first'))
def refused_no_suite(ctx: Ctx, outcome: str) -> None:
    assert ctx.report["outcome"] == outcome
    assert "a person writes the suite first" in ctx.report["error"]


@then(parsers.parse('the outcome is "{outcome}" with a problem under the rule "{rule}"'))
def refused_with_problem(ctx: Ctx, outcome: str, rule: str) -> None:
    assert ctx.report["outcome"] == outcome
    assert any(f": {rule}: " in problem for problem in ctx.report["problems"]), ctx.report


@then(parsers.parse('the outcome is "{outcome}"'))
def outcome_is(ctx: Ctx, outcome: str) -> None:
    assert ctx.report["outcome"] == outcome, ctx.report
    assert ctx.report["passed"] is (outcome == "passed")


@then("no case ran")
def no_case(ctx: Ctx) -> None:
    assert ctx.report["cases"] == []


@then(parsers.parse('the case "{name}" failed with a counterexample'))
def case_failed(ctx: Ctx, name: str) -> None:
    found = case(ctx, name)
    assert found["passed"] is False
    assert " on {" in found["detail"] or "(on {" in found["detail"], found


@then("no case passed")
def none_passed(ctx: Ctx) -> None:
    assert ctx.report["cases"]
    assert not any(c["passed"] for c in ctx.report["cases"])


@then("every case passed")
def all_passed(ctx: Ctx) -> None:
    assert ctx.report["cases"]
    assert all(c["passed"] for c in ctx.report["cases"]), [
        c for c in ctx.report["cases"] if not c["passed"]
    ]


@then("the report names the suite's digest")
def names_digest(ctx: Ctx) -> None:
    files = plugin_suite.suite_files(SUITES, "argument_repair")
    assert ctx.report["suite"] == plugin_suite.rules.suite_digest(files)


@then(parsers.parse("{count:d} cases ran"))
def cases_ran(ctx: Ctx, count: int) -> None:
    assert len(ctx.report["cases"]) == count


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
