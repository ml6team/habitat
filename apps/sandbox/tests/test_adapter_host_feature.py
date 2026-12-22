"""Step definitions for features/adapter_host.feature (design note 163 §3 and §6: B163.2, B163.5,
B163.13 and the reads). Every offline scenario runs the worker as its own process, `python -I
-m habitat_sandbox.worker`, as the container does, so the audit hook, the timers and the memory
ceiling act on that process only. The docker scenario goes through the runner's entry point
under the runtime `HABITAT_SANDBOX_RUNTIME` names."""

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_sandbox.api import create_app, spec_from_environ
from habitat_sandbox.shell.docker import DockerSandbox

scenarios("adapter_host.feature")

WALL_S = 60.0
MIB = 1024 * 1024

ONE_SPAN = """
from adapter_kit import kit


def adapt(group):
    return [
        kit.span(r, trace=group["key"], span=r["id"], name=r["name"], start=0, end=1)
        for r in group["records"]["rows"]
    ]
"""
COPIES = """
from adapter_kit import kit


def adapt(group):
    found = []
    for r in group["records"]["rows"]:
        found.append(
            kit.span(r, trace=group["key"], span=r["id"], name="copy", start=0, end=1,
                     attributes={f"x.{name}": value for name, value in r.items()})
        )
    return found
"""
COUNTS = """
from adapter_kit import kit

CALLS = []


def adapt(group):
    CALLS.append(1)
    r = group["records"]["rows"][0]
    return [kit.span(r, trace=group["key"], span=r["id"], name="n", start=0, end=1,
                     attributes={"x.calls": len(CALLS)})]
"""
REACHES = {
    "opens the file /etc/hostname": """
def adapt(group):
    return [open("/etc/hostname").read()]
""",
    "imports socket through __import__": """
def adapt(group):
    return [__import__("socket").gethostname()]
""",
    "reads os.environ through a class's bases": """
def adapt(group):
    found = [c for c in ().__class__.__bases__[0].__subclasses__() if c.__name__ == "_wrap_close"]
    return [found[0].__init__.__globals__["environ"]]
""",
}
EXCEEDS = {
    "loops forever": """
from adapter_kit import kit


def adapt(group):
    r = group["records"]["rows"][0]
    while group["key"] == "g-2":
        pass
    return [kit.span(r, trace=group["key"], span=r["id"], name="n", start=0, end=1)]
""",
    "builds a list of 400 MiB": """
from adapter_kit import kit


def adapt(group):
    r = group["records"]["rows"][0]
    if group["key"] == "g-2":
        held = [0] * (50 * 1024 * 1024)
        return [kit.span(r, trace="g", span="s", name=str(len(held)), start=0, end=1)]
    return [kit.span(r, trace=group["key"], span=r["id"], name="n", start=0, end=1)]
""",
    "returns 5000 small spans": """
from adapter_kit import kit


def adapt(group):
    r = group["records"]["rows"][0]
    many = 5000 if group["key"] == "g-2" else 1
    return [kit.span(r, trace=group["key"], span=f"{r['id']}-{n}",
                     name="a small span, some forty bytes long", start=0, end=1)
            for n in range(many)]
""",
}
LIMITS = {
    "of 1 second of CPU": {"cpu_seconds": 1},
    "of 256 MiB of memory": {"memory_bytes": 256 * MIB},
    "of 1 MiB of items": {"items_bytes": 1 * MIB},
}


@dataclass
class Ctx:
    source: str = ""
    answer: dict[str, Any] = field(default_factory=dict[str, Any])
    groups: list[str] = field(default_factory=list[str])
    content: bytes = b""
    before: set[str] = field(default_factory=set[str])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _rows(key: str, n: int = 2) -> dict[str, list[dict[str, Any]]]:
    return {
        "rows": [
            {"pointer": f"rows.jsonl#{key}-{i}",
             "record": {"id": f"{key}-{i}", "name": f"step {i}", "kind": "agent", "cost": i}}
            for i in range(n)
        ]
    }  # fmt: skip


def request(source: str, keys: list[str], limits: dict[str, Any] | None = None) -> bytes:
    body = {"source": source, "groups": [[k, _rows(k)] for k in keys], "limits": limits or {}}
    return json.dumps(body).encode()


def worker(payload: bytes) -> dict[str, Any]:
    """The worker as its own isolated process, the request on stdin."""
    done = subprocess.run(
        [sys.executable, "-I", "-m", "habitat_sandbox.worker"],
        input=b"adapter\n" + payload,
        capture_output=True,
        timeout=WALL_S,
        check=False,
    )
    assert done.returncode == 0, done.stderr.decode()[-800:]
    found: dict[str, Any] = json.loads(done.stdout)
    return found


def answer_of(ctx: Ctx, key: str) -> dict[str, Any]:
    return next(a for a in ctx.answer["answers"] if a["key"] == key)


@given(parsers.parse("an adapter whose adapt {reaches}"))
def _(ctx: Ctx, reaches: str) -> None:
    ctx.source = REACHES[reaches]


@given("an adapter that counts its calls in a module-level list and puts the count on its span")
def _(ctx: Ctx) -> None:
    ctx.source = COUNTS


@given("an adapter that makes one span per record")
@given("an adapter that makes one span per record from its id and name only")
def _(ctx: Ctx) -> None:
    ctx.source = ONE_SPAN


@given("an adapter that copies every field of a record into its attributes")
def _(ctx: Ctx) -> None:
    ctx.source = COPIES


@given(parsers.parse('an adapter that {exceeds} on the group "{key}"'))
def _(ctx: Ctx, exceeds: str, key: str) -> None:
    assert key == "g-2"
    ctx.source = EXCEEDS[exceeds]


@when("the worker runs it on one group")
def _(ctx: Ctx) -> None:
    ctx.groups = ["g-1"]
    ctx.answer = worker(request(ctx.source, ctx.groups))


@when("the worker runs it on two groups")
def _(ctx: Ctx) -> None:
    ctx.groups = ["g-1", "g-2"]
    ctx.answer = worker(request(ctx.source, ctx.groups))


@when(parsers.parse("the worker runs it on three groups with the limits {limits}"))
def _(ctx: Ctx, limits: str) -> None:
    ctx.groups = ["g-1", "g-2", "g-3"]
    ctx.answer = worker(request(ctx.source, ctx.groups, LIMITS[limits]))


@when(parsers.parse("the worker runs it on a group of {n:d} records"))
def _(ctx: Ctx, n: int) -> None:
    rows = [{"pointer": f"rows.jsonl#{i}", "record": {"id": str(i), "name": "n"}} for i in range(n)]
    body = {"source": ctx.source, "groups": [["big", {"rows": rows}]], "limits": {}}
    ctx.groups = ["big"]
    ctx.answer = worker(json.dumps(body).encode())


@then("the answer is a violation naming the rule and the line")
def _(ctx: Ctx) -> None:
    violation = ctx.answer["violation"]
    assert violation is not None, ctx.answer
    assert re.fullmatch(r"[a-z_]+", violation["rule"]), violation
    assert violation["line"] >= 1, violation


@then("the answer holds no items")
def _(ctx: Ctx) -> None:
    assert ctx.answer["answers"] == []


@then("determinism fails for both groups, each named by its key")
def _(ctx: Ctx) -> None:
    assert [(a["key"], a["deterministic"]) for a in ctx.answer["answers"]] == [
        ("g-1", False),
        ("g-2", False),
    ]


@then("determinism holds for both groups")
def _(ctx: Ctx) -> None:
    assert [(a["key"], a["deterministic"]) for a in ctx.answer["answers"]] == [
        ("g-1", True),
        ("g-2", True),
    ]
    assert all(len(a["items"]) == 2 for a in ctx.answer["answers"])


@then("the reads of every record are id and name")
def _(ctx: Ctx) -> None:
    reads = answer_of(ctx, "g-1")["reads"]
    assert reads == {"rows.jsonl#g-1-0": ["id", "name"], "rows.jsonl#g-1-1": ["id", "name"]}


@then("the reads of every record are all its fields")
def _(ctx: Ctx) -> None:
    reads = answer_of(ctx, "g-1")["reads"]
    every = ["cost", "id", "kind", "name"]
    assert reads == {"rows.jsonl#g-1-0": every, "rows.jsonl#g-1-1": every}


@then(parsers.parse('the answer names the group "{key}" as over the limit "{limit}"'))
def _(ctx: Ctx, key: str, limit: str) -> None:
    assert ctx.answer["violation"] is None, ctx.answer["violation"]
    assert answer_of(ctx, key)["limit"] == limit
    others = [a for a in ctx.answer["answers"] if a["key"] != key]
    assert all(a["limit"] is None and a["deterministic"] for a in others), others


@then(parsers.parse('no items are returned for the group "{key}"'))
def _(ctx: Ctx, key: str) -> None:
    assert answer_of(ctx, key)["items"] is None


@then(parsers.parse('the answer names the group as over the limit "{limit}"'))
def _(ctx: Ctx, limit: str) -> None:
    assert [(a["key"], a["limit"], a["items"]) for a in ctx.answer["answers"]] == [
        ("big", limit, None)
    ]


# --- under the runtime --------------------------------------------------------------------


def _containers() -> set[str]:
    listed = subprocess.run(
        ["docker", "ps", "-a", "--filter", "name=habitat-sbx-", "-q", "--no-trunc"],
        capture_output=True,
        text=True,
        check=True,
    )
    return set(listed.stdout.split())


@when("it is run through the runner's adapter entry point")
def _(ctx: Ctx, test_image: str) -> None:
    spec = spec_from_environ(os.environ)
    sandbox = DockerSandbox(spec=spec, allow_runc=spec.runtime == "runc")
    client = TestClient(create_app(sandbox, spec.runtime))
    ctx.before = _containers()
    response = client.post("/call/adapter", content=request(ctx.source, ["g-1"]))
    assert response.status_code == 200, response.text
    assert response.headers["habitat-sandbox-runtime"] == spec.runtime
    ctx.answer = json.loads(response.content)


@then("the items come back")
def _(ctx: Ctx) -> None:
    assert ctx.answer["violation"] is None, ctx.answer
    assert [len(a["items"]) for a in ctx.answer["answers"]] == [2]


@then("the container no longer exists")
def _(ctx: Ctx) -> None:
    assert _containers() <= ctx.before


AUDITED = """
import sys

from habitat_sandbox import adapter_host

watch = adapter_host.Watch(adapter_host.limits_of({}))
sys.addaudithook(watch.audit)
adapter_host.tracemalloc.start()
watch.arm()
try:
    open(adapter_host.__file__).close()
except RuntimeError:
    pass
watch.disarm()
open(adapter_host.__file__).close()  # disarmed: the worker's own reads go on
print(watch.violation["rule"], watch.violation["message"].split()[3])
"""


def test_the_audit_hook_ends_what_the_rules_did_not_see() -> None:
    """The second line (design note 163 §6): a file opened while armed is a violation even
    when no rule caught the source, and the worker's own reads are left alone."""
    done = subprocess.run(
        [sys.executable, "-I", "-c", AUDITED], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr[-800:]
    assert done.stdout.split() == ["audit", "open"]
