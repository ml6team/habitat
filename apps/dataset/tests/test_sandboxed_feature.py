"""Step definitions for features/sandboxed.feature (design note 163 §6 and §8): an agent's
adapter goes to the sandbox's `adapter` entry point a batch of groups at a time. The sandbox is
a stand-in transport that answers as the worker does, with the kit's run loop."""

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from habitat_core import adapter_kit
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.core.report import Group
from habitat_dataset.shell.adapters import Adapter, Either, Sandboxed, runner_of, shipped
from habitat_dataset.shell.db import Refusal

from .adapting import group

scenarios("sandboxed.feature")

ONE_SPAN = """
from adapter_kit import kit


def adapt(group):
    return [kit.span(r, trace=group["key"], span=r["id"], name="n", start=0, end=1)
            for r in group["records"]["rows"]]
"""


def _adapter(source: str) -> Adapter:
    return Adapter(
        manifest=shipped("langfuse").manifest,
        source=source,
        files={"adapter.py": source.encode()},
        digest="sha256:" + "b" * 64,
    )


@dataclass
class Sandbox:
    """Answers `/call/adapter` as the worker would; ends a batch holding `endless` on its wall
    clock, and a batch holding `violating` as a violation."""

    endless: str = ""
    violating: str = ""
    calls: list[list[str]] = field(default_factory=list[list[str]])

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/call/adapter"
        body = json.loads(request.content)
        keys = [key for key, _ in body["groups"]]
        self.calls.append(keys)
        if self.endless in keys:
            return httpx.Response(502, json={"outcome": "timeout", "problems": [], "stderr": ""})
        if self.violating in keys:
            violation = {"rule": "audit", "line": 0, "message": "the adapter reached open"}
            return httpx.Response(200, json={"violation": violation, "answers": []})
        adapt = adapter_kit.instantiate(body["source"])
        groups = [(key, records) for key, records in body["groups"]]
        answers = adapter_kit.run(adapt, groups)
        return httpx.Response(200, json={"violation": None, "answers": answers})


@dataclass
class Ctx:
    adapter: Adapter | None = None
    groups: list[Group] = field(default_factory=list[Group])
    sandbox: Sandbox = field(default_factory=Sandbox)
    answered: dict[str, Any] = field(default_factory=dict[str, Any])
    runner: Either | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _groups(n: int, size: int) -> list[Group]:
    return [
        group([{"id": f"g-{g}-{r}"} for r in range(size)], key=f"g-{g}") for g in range(1, n + 1)
    ]


def _run(ctx: Ctx, batch: int) -> None:
    assert ctx.adapter is not None
    runner = Sandboxed(
        "http://sandbox:8090", batch_records=batch, transport=httpx.MockTransport(ctx.sandbox)
    )
    ctx.answered = runner.run(ctx.adapter, ctx.groups)


@given(parsers.parse("an agent's adapter and five groups of {size:d} records each"))
def _(ctx: Ctx, size: int) -> None:
    ctx.adapter = _adapter(ONE_SPAN)
    ctx.groups = _groups(5, size)


@given("an agent's adapter and three groups, the second of which never ends")
def _(ctx: Ctx) -> None:
    ctx.adapter = _adapter(ONE_SPAN)
    ctx.groups = _groups(3, 3)
    ctx.sandbox.endless = "g-2"


@given("an agent's adapter the sandbox ends as a violation on the second batch")
def _(ctx: Ctx) -> None:
    ctx.adapter = _adapter(ONE_SPAN)
    ctx.groups = _groups(3, 3)
    ctx.sandbox.violating = "g-2"


@when(parsers.parse("the sandbox runner runs it with batches of {batch:d} records"))
def _(ctx: Ctx, batch: int) -> None:
    _run(ctx, batch)


@then(parsers.parse("the sandbox was called {n:d} times, with 2, 2 and 1 groups"))
def _(ctx: Ctx, n: int) -> None:
    assert [len(keys) for keys in ctx.sandbox.calls] == [2, 2, 1]
    assert len(ctx.sandbox.calls) == n


@then("the answers are the five groups' in their order")
def _(ctx: Ctx) -> None:
    assert ctx.answered["violation"] is None
    answers = ctx.answered["answers"]
    assert [a["key"] for a in answers] == ["g-1", "g-2", "g-3", "g-4", "g-5"]
    assert all(len(a["items"]) == 3 and a["deterministic"] for a in answers)


@then(
    parsers.parse('the group "{key}" is over the limit "{limit}" and the others have their items')
)
def _(ctx: Ctx, key: str, limit: str) -> None:
    assert ctx.sandbox.calls == [["g-1", "g-2", "g-3"], ["g-1"], ["g-2"], ["g-3"]]
    answers = {a["key"]: a for a in ctx.answered["answers"]}
    assert list(answers) == ["g-1", "g-2", "g-3"]
    assert (answers[key]["limit"], answers[key]["items"]) == (limit, None)
    assert all(len(answers[k]["items"]) == 3 for k in answers if k != key)


@then("the run holds the violation and no answers")
def _(ctx: Ctx) -> None:
    assert ctx.answered["violation"]["rule"] == "audit"
    assert ctx.answered["answers"] == []


@when("the loader's runner is chosen with no sandbox address")
def _(ctx: Ctx) -> None:
    ctx.runner = runner_of({})


@then("running it is refused: an agent's adapter runs only in the sandbox")
def _(ctx: Ctx) -> None:
    assert ctx.runner is not None
    assert ctx.adapter is not None
    with pytest.raises(Refusal, match="only in the sandbox"):
        ctx.runner.run(ctx.adapter, ctx.groups)


@then("a shipped adapter still runs in the loader's process")
def _(ctx: Ctx) -> None:
    assert ctx.runner is not None
    langfuse = shipped("langfuse")
    answered = ctx.runner.run(langfuse, [])
    assert answered == {"violation": None, "answers": []}
