"""Step definitions for features/workshop_server.feature (design note 160, stage B: B160.31 to
B160.34, B160.36 to B160.39).

Offline. The models are scripted (`harness_agents`), the module is the real `dspy.RLM` on the
package's local interpreter, and the `workshop` server is the service's own, reached by an MCP
client in the process or over the service's application with no network. The gateway between
the two is the `docker` feature's of `apps/control`.
"""

import asyncio
import json
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.harness_asks import ImplementAnswer, PlanAnswer, ServerAddress
from habitat_core.harness_records import AgentCaps
from habitat_core.learning import RoundStart
from mcp import Client
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.api import create_app
from habitat_learn.core.performance import configuration
from habitat_learn.core.usage import tokens_of
from habitat_learn.shell.benches import PLAN_TOOLS, TOOLS, Benches
from habitat_learn.shell.models import Models
from habitat_learn.shell.performance import run_implement, run_plan
from habitat_learn.shell.rounds import Rounds
from habitat_learn.shell.workshop_server import GATEWAY_HEADER, workshop_server

from .harness_agents import (
    REFLECT,
    RUNNER,
    Agents,
    action,
    address,
    bench,
    fenced,
    implement_ask,
    plan_ask,
)
from .test_performance_feature import AIM, PLAN, RESOLVE, REWRITE, STEPS, SUMMARY

scenarios("workshop_server.feature")

TOKEN = "the-harness-credential-of-this-test"
HARNESS_HOST = "10.231.9.30"
HEADERS = {
    "content-type": "application/json",
    "accept": "application/json, text/event-stream",
    "mcp-protocol-version": "2025-06-18",
}
SEVEN = [f"workshop_{name}" for name in sorted(TOOLS)]


@dataclass
class Ctx(Agents):
    benches: Benches = field(default_factory=Benches)
    # Every call the benches received: the id it named, the tool, and the ids open then.
    calls: list[tuple[object, str, tuple[str, ...]]] = field(
        default_factory=lambda: list[tuple[object, str, tuple[str, ...]]]()
    )
    # The ids that were open each time a model was built, which is while an agent runs.
    open_while_running: list[tuple[str, ...]] = field(
        default_factory=lambda: list[tuple[str, ...]]()
    )
    learner_asked: int = 0
    no_plan: bool = False
    caps: AgentCaps | None = None
    servers: tuple[ServerAddress, ...] = ()
    bench_id: str = ""
    result: Any = None
    answers: list[Any] = field(default_factory=lambda: list[Any]())
    changes: list[ImplementAnswer] = field(default_factory=lambda: list[ImplementAnswer]())
    plan: PlanAnswer | None = None
    client: TestClient | None = None
    started: list[str] = field(default_factory=lambda: list[str]())
    data: Path | None = None

    def build(self, endpoint: Any) -> Any:
        self.open_while_running.append(self.benches.open_ids())
        return super().build(endpoint)


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    found = Ctx()
    call = found.benches.call

    def noting(bench_id: object, tool: str, arguments: Any) -> Any:
        found.calls.append((bench_id, tool, found.benches.open_ids()))
        return call(bench_id, tool, arguments)

    found.benches.call = noting  # type: ignore[method-assign]
    yield found
    if found.client is not None:
        found.client.__exit__(None, None, None)


def never(ctx: Ctx) -> Any:
    def attempt(*_: Any) -> Any:
        ctx.learner_asked += 1
        raise AssertionError("no learner is asked")

    return attempt


def tool(ctx: Ctx, name: str, arguments: dict[str, Any]) -> Any:
    """One call of the workshop server's tool by an MCP client in the process."""

    async def call() -> Any:
        async with Client(workshop_server(ctx.benches)) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def said(result: Any) -> str:
    return "\n".join(block.text for block in result.content)


# --- B160.31, B160.32 ----------------------------------------------------------------------------


@given("the workshop server and a learner that must not be asked")
def the_server(ctx: Ctx) -> None:
    assert ctx.benches.open_ids() == ()


def open_bench(ctx: Ctx, offers: tuple[str, ...] = TOOLS) -> str:
    return ctx.benches.open(bench(), "retail", Models(build=ctx.build), never(ctx), offers)


@when(parsers.parse('"{name}" is called with a bench that was never opened'))
def never_opened(ctx: Ctx, name: str) -> None:
    # Another bench is open, so the refusal is this id's and not an empty workshop's.
    open_bench(ctx)
    ctx.result = tool(ctx, name, {"bench": "0" * 32})


@when(parsers.parse('a bench is opened and closed, and "{name}" is called with its id'))
def closed_bench(ctx: Ctx, name: str) -> None:
    bench_id = open_bench(ctx)
    assert not tool(ctx, "configuration", {"bench": bench_id}).is_error
    ctx.benches.close(bench_id)
    ctx.result = tool(ctx, name, {"bench": bench_id, "aim": AIM})
    assert bench_id not in said(ctx.result)


@when(parsers.parse('"{name}" is called with no bench'))
def no_bench(ctx: Ctx, name: str) -> None:
    ctx.result = tool(ctx, name, {"change_set": [RESOLVE]})


@then(parsers.parse('the call is a tool error that says "{text}"'))
def tool_error(ctx: Ctx, text: str) -> None:
    assert ctx.result.is_error
    assert text in said(ctx.result)
    assert ctx.result.structured_content is None


@then("no model was built and no learner was asked")
def nothing_ran(ctx: Ctx) -> None:
    assert ctx.models == {}
    assert ctx.learner_asked == 0


@given("a bench opened for a plan")
def plan_bench(ctx: Ctx) -> None:
    ctx.bench_id = open_bench(ctx, PLAN_TOOLS)


@when(parsers.parse('"{name}" is called with its id'))
def call_with_id(ctx: Ctx, name: str) -> None:
    ctx.result = tool(ctx, name, {"bench": ctx.bench_id})


@then("the call answers the agent's configuration")
def answers_configuration(ctx: Ctx) -> None:
    assert not ctx.result.is_error
    assert ctx.result.structured_content == configuration(bench())
    assert json.loads(said(ctx.result)) == configuration(bench())


@when("each of the other six tools is called with its id")
def the_other_six(ctx: Ctx) -> None:
    arguments: dict[str, dict[str, Any]] = {
        "screen": {"change": RESOLVE},
        "check": {"change_set": [RESOLVE]},
    }
    others = [name for name in TOOLS if name != "configuration"]
    assert len(others) == 6
    ctx.answers = [
        tool(ctx, name, {"bench": ctx.bench_id, **arguments.get(name, {"aim": AIM})})
        for name in others
    ]


@then(parsers.parse('each call is a tool error that says "{text}"'))
def each_tool_error(ctx: Ctx, text: str) -> None:
    assert len(ctx.answers) == 6
    for answer in ctx.answers:
        assert answer.is_error
        assert text in said(answer)


# --- B160.33, B160.34 ----------------------------------------------------------------------------


def start(ctx: Ctx, tmp_path: Path, token: str | None, host: str | None = None) -> None:
    def started(name: str) -> Any:
        def run(_ask: Any) -> Any:
            ctx.started.append(name)
            return ImplementAnswer(error="a stand-in")

        return run

    ctx.data = tmp_path / "rounds"
    app = create_app(
        rounds=Rounds(root=ctx.data),
        diagnose=started("diagnose"),
        plan=started("plan"),
        implement=started("implement"),
        benches=ctx.benches,
        token=token,
        harness_host=host,
    )
    ctx.client = TestClient(app, base_url=f"http://{host or 'learn'}:8080")
    ctx.client.__enter__()


@given("the learn service started with the harness's credential")
def started_locked(ctx: Ctx, tmp_path: Path) -> None:
    start(ctx, tmp_path, TOKEN)


@given("the learn service started with no credential")
def started_open(ctx: Ctx, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="habitat.learn")
    start(ctx, tmp_path, None)


@given(
    "the learn service started with the harness's credential and told its address on the "
    "gateway's network"
)
def started_at(ctx: Ctx, tmp_path: Path) -> None:
    start(ctx, tmp_path, TOKEN, HARNESS_HOST)


def rpc(ctx: Ctx, path: str, extra: dict[str, str], base: str | None = None) -> Any:
    assert ctx.client is not None
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    url = f"{base}{path}" if base else path
    return ctx.client.post(url, json=body, headers={**HEADERS, **extra})


@when(
    parsers.parse(
        '"{path}" is asked for its tools with no credential, with another value and with a '
        "key as its bearer"
    )
)
def strangers(ctx: Ctx, path: str) -> None:
    ctx.answers = [
        rpc(ctx, path, {}),
        rpc(ctx, path, {GATEWAY_HEADER: TOKEN[:-1]}),
        rpc(ctx, path, {GATEWAY_HEADER: "another"}),
        rpc(ctx, path, {"authorization": f"Bearer {TOKEN}"}),
    ]


@then("each is answered 403 and no tool is listed")
def each_403(ctx: Ctx) -> None:
    assert [answer.status_code for answer in ctx.answers] == [403, 403, 403, 403]
    for answer in ctx.answers:
        assert "result" not in answer.json()
        assert not any(name in answer.text for name in TOOLS)
    assert ctx.calls == []


@then(parsers.parse('"/healthz" answers 200'))
def healthy(ctx: Ctx) -> None:
    assert ctx.client is not None
    assert ctx.client.get("/healthz").json()["name"] == "habitat-learn"


@when(parsers.parse('"{path}" is asked for its tools with no credential'))
def no_credential(ctx: Ctx, path: str) -> None:
    ctx.answers = [rpc(ctx, path, {}), rpc(ctx, path, {})]


@when(parsers.parse('"{path}" is asked for its tools with the credential in the gateway\'s header'))
def with_credential(ctx: Ctx, path: str) -> None:
    ctx.answers = [rpc(ctx, path, {GATEWAY_HEADER: TOKEN})]


@then(parsers.parse('the seven tools of the workshop are listed, each taking "{first}" first'))
def seven_listed(ctx: Ctx, first: str) -> None:
    for answer in ctx.answers:
        assert answer.status_code == 200, answer.text
        tools = answer.json()["result"]["tools"]
        assert [found["name"] for found in tools] == list(TOOLS)
        assert len(tools) == 7
        for found in tools:
            schema = found["inputSchema"]
            assert next(iter(schema["properties"])) == first
            assert schema["required"][0] == first
            assert found["description"]
    by_name = {
        found["name"]: found["inputSchema"] for found in ctx.answers[0].json()["result"]["tools"]
    }
    assert list(by_name["check"]["properties"]) == ["bench", "change_set"]
    assert list(by_name["optimise_instructions"]["properties"]) == ["bench", "aim"]
    assert list(by_name["configuration"]["properties"]) == ["bench"]


@then("the log says once that the workshop is not locked")
def said_once(caplog: pytest.LogCaptureFixture) -> None:
    found = [r.getMessage() for r in caplog.records if "not locked" in r.getMessage()]
    assert len(found) == 1
    assert "answers every caller" in found[0]


@when(
    "a plan, an implement, a diagnose and a round are posted to that address, and its API "
    "document is asked for"
)
def other_paths(ctx: Ctx) -> None:
    assert ctx.client is not None
    asks = {
        "/plan": plan_ask().model_dump(mode="json"),
        "/implement": implement_ask().model_dump(mode="json"),
        "/diagnose": {},
        "/rounds/r1": {},
    }
    # With the credential too: it opens the workshop and nothing else.
    ctx.answers = [
        ctx.client.post(path, json=body, headers=extra)
        for path, body in asks.items()
        for extra in ({}, {GATEWAY_HEADER: TOKEN})
    ]
    ctx.answers += [
        ctx.client.get("/openapi.json"),
        ctx.client.get("/rounds/r1"),
        ctx.client.delete("/rounds/r1"),
        ctx.client.get("/"),
    ]


@then("each is answered 404 and no agent and no round was started")
def each_404(ctx: Ctx) -> None:
    assert len(ctx.answers) == 12
    assert {answer.status_code for answer in ctx.answers} == {404}
    assert ctx.started == []
    assert ctx.data is not None
    assert not ctx.data.exists() or not any(ctx.data.iterdir())


@then(parsers.parse('"/healthz" answers 200 at that address'))
def healthy_there(ctx: Ctx) -> None:
    assert ctx.client is not None
    assert ctx.client.get("/healthz").status_code == 200


@then(
    parsers.parse(
        '"{path}" lists its tools at that address with the credential, and answers 403 without it'
    )
)
def workshop_there(ctx: Ctx, path: str) -> None:
    answered = rpc(ctx, path, {GATEWAY_HEADER: TOKEN})
    assert answered.status_code == 200, answered.text
    assert [t["name"] for t in answered.json()["result"]["tools"]] == list(TOOLS)
    assert rpc(ctx, path, {}).status_code == 403


@when("an implement is posted to another address of the service")
def elsewhere(ctx: Ctx) -> None:
    assert ctx.client is not None
    ctx.answers = [
        ctx.client.post(
            "http://10.231.5.30:8080/implement", json=implement_ask().model_dump(mode="json")
        ),
        ctx.client.post("http://10.231.5.30:8080/rounds/r1", json={}),
    ]


@then("it is answered as before")
def as_before(ctx: Ctx) -> None:
    implemented, round_ = ctx.answers
    assert implemented.status_code == 200, implemented.text
    assert ctx.started == ["implement"]
    # The round's own check of its body, which only the round's handler makes.
    assert round_.status_code == 422
    assert RoundStart.model_fields
    # And the workshop is locked there as everywhere.
    assert rpc(ctx, "/mcp/workshop", {}, "http://10.231.5.30:8080").status_code == 403


# --- B160.36, B160.39 ----------------------------------------------------------------------------

READS_AND_SUBMITS = (
    action("Read first.", 'cfg = workshop_configuration()\nprint(cfg["instructions"])'),
    action(
        "Check.",
        f"cs = {[RESOLVE, STEPS]!r}\nfound = workshop_check(change_set=cs)\nprint(found)",
    ),
    action("Answer.", f"SUBMIT(change_set=cs, summary={SUMMARY!r})"),
)


@given(
    "an implement ask and a performance agent scripted to read the configuration and submit a "
    "change set"
)
def scripted(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = READS_AND_SUBMITS


def ask_change(ctx: Ctx) -> ImplementAnswer:
    ask = implement_ask(servers=ctx.servers, caps=ctx.caps)
    if ctx.no_plan:
        ask = ask.model_copy(update={"plan": None, "plan_record": None})
    found = run_implement(ask, **ctx.options(), benches=ctx.benches)
    ctx.changes.append(found)
    return found


@when("the performance agent is asked for a change set twice")
def asked_twice(ctx: Ctx, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HABITAT_LEARN_DATA", str(tmp_path / "data"))
    ctx.data = tmp_path
    for _ in range(2):
        assert ask_change(ctx).error is None


@when("the performance agent is asked for a change set")
def asked_once(ctx: Ctx) -> None:
    ask_change(ctx)


def run_ids(ctx: Ctx) -> list[str]:
    """The id that was open in each run, in order: one a run, and one alone at a time."""
    found: list[str] = []
    for open_ids in ctx.open_while_running:
        assert len(open_ids) == 1
        if not found or found[-1] != open_ids[0]:
            found.append(open_ids[0])
    return found


@then("a bench was open during each run, with an id of 32 hexadecimal characters")
def open_during(ctx: Ctx) -> None:
    ids = run_ids(ctx)
    assert len(ids) == 2
    assert all(re.fullmatch(r"[0-9a-f]{32}", one) for one in ids)


@then("the two ids differ")
def ids_differ(ctx: Ctx) -> None:
    first, second = run_ids(ctx)
    assert first != second


@then("no bench is open afterwards")
def none_open(ctx: Ctx) -> None:
    assert ctx.benches.open_ids() == ()


@then("nothing of a bench was written to the service's data directory")
def nothing_written(ctx: Ctx) -> None:
    assert ctx.data is not None
    written = [path for path in ctx.data.rglob("*") if path.is_file()]
    ids = run_ids(ctx)
    for path in written:
        assert not any(one in path.read_text(errors="replace") for one in ids), path
    assert not any("bench" in path.name for path in written)


@given("an implement ask and a performance agent whose model cannot be reached")
def unreachable(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = ()


@then("the answer holds an error and no bench is open afterwards")
def failed_and_closed(ctx: Ctx) -> None:
    assert ctx.changes[-1].error
    assert ctx.changes[-1].changes == ()
    assert len(run_ids(ctx)) == 1, "a bench was open while the agent ran"
    assert ctx.benches.open_ids() == ()


@given("an implement ask with no plan and nothing to start from")
def unrunnable(ctx: Ctx) -> None:
    ctx.no_plan = True
    ctx.open_while_running.clear()
    opened = ctx.benches.open

    def noting(*args: Any, **kwargs: Any) -> str:
        ctx.started.append("bench")
        return opened(*args, **kwargs)

    ctx.benches.open = noting  # type: ignore[method-assign]


@then("the answer holds an error and no bench was opened")
def never_opened_one(ctx: Ctx) -> None:
    assert ctx.changes[-1].error
    assert ctx.started == []
    assert ctx.benches.open_ids() == ()


@then("the agent's workshop tools are the seven, from the process")
def seven_in_process(ctx: Ctx) -> None:
    assert [name for name in ctx.tools() if name.startswith("workshop_")] == SEVEN
    assert ctx.calls == [], "no call went through the server's way in"
    assert ctx.changes[-1].error is None
    assert [change.surface for change in ctx.changes[-1].changes] == ["resolve", "settings"]


@then("a bench was open during the run and is closed afterwards")
def open_then_closed(ctx: Ctx) -> None:
    assert len(run_ids(ctx)) == 1
    assert ctx.benches.open_ids() == ()


# --- B160.37, B160.38 ----------------------------------------------------------------------------


@given(parsers.parse('an implement ask whose servers hold "{name}"'))
def with_server(ctx: Ctx, name: str) -> None:
    ctx.served[name] = workshop_server(ctx.benches)  # type: ignore[assignment]
    ctx.servers = (address(name),)


@given(parsers.parse('a plan ask whose servers hold "{name}", narrowed to "{tool}"'))
def plan_with_server(ctx: Ctx, name: str, tool: str) -> None:
    ctx.served[name] = workshop_server(ctx.benches)  # type: ignore[assignment]
    ctx.servers = (address(name, tool),)


@given("a performance agent scripted to read the configuration, check a change set and submit it")
def scripted_through(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = READS_AND_SUBMITS


@then(
    parsers.parse(
        'the agent\'s workshop tools are the seven, from the server, and none shows a "{hidden}" '
        "argument"
    )
)
def seven_from_server(ctx: Ctx, hidden: str) -> None:
    tools = {
        name: found for name, found in ctx.module.tools.items() if name.startswith("workshop_")
    }
    assert sorted(tools) == SEVEN
    for name, found in tools.items():
        assert hidden not in found.args, name
        assert hidden not in (found.arg_types or {}), name
        assert found.desc, name
    assert list(tools["workshop_check"].args) == ["change_set"]
    assert list(tools["workshop_optimise_instructions"].args) == ["aim"]
    assert list(tools["workshop_configuration"].args) == []
    assert ctx.calls, "the calls went through the server"


@then("every call the server received carried the run's bench id")
def carried_the_id(ctx: Ctx) -> None:
    (bench_id,) = run_ids(ctx)
    assert [(named, name) for named, name, _ in ctx.calls] == [
        (bench_id, "configuration"),
        (bench_id, "check"),
    ]
    assert all(open_ids == (bench_id,) for *_, open_ids in ctx.calls)
    # The agent never saw it: no prompt of its model holds the id.
    assert not any(bench_id in prompt for prompt in ctx.main().prompts)
    assert ctx.benches.open_ids() == ()


@then("the configuration the agent read is the one the function answers")
def same_configuration(ctx: Ctx) -> None:
    assert str(configuration(bench())["instructions"]) in ctx.main().prompts[1]


@then("the workshop's check answered the agent with no problem, as the function does")
def same_check(ctx: Ctx) -> None:
    assert "{'problems': [], 'surfaces': ['resolve', 'settings']}" in ctx.main().prompts[2]


@then("the change set is the one submitted")
def submitted(ctx: Ctx) -> None:
    found = ctx.changes[-1]
    assert found.error is None, found.error
    assert [change.surface for change in found.changes] == ["resolve", "settings"]
    assert found.changes[0].instructions == {"resolve": REWRITE}
    assert found.summary == SUMMARY


@given("a performance agent scripted to read the configuration and submit a plan")
def plan_script(ctx: Ctx) -> None:
    ctx.scripts[RUNNER.role] = (
        action("Read first.", 'cfg = workshop_configuration()\nprint(cfg["agent"], cfg["model"])'),
        action("Answer.", f"SUBMIT(plan={PLAN!r})"),
    )


@when("the performance agent is asked for a plan")
def asked_plan(ctx: Ctx) -> None:
    offered: list[tuple[str, ...]] = []
    call = ctx.benches.call

    def noting(bench_id: object, name: str, arguments: Any) -> Any:
        offered.append(ctx.benches.offers(str(bench_id)))
        return call(bench_id, name, arguments)

    ctx.benches.call = noting  # type: ignore[method-assign]
    ctx.plan = run_plan(plan_ask(servers=ctx.servers), **ctx.options(), benches=ctx.benches)
    ctx.answers = offered


@then(parsers.parse('the agent\'s workshop tools are "{name}" alone'))
def one_tool(ctx: Ctx, name: str) -> None:
    assert [found for found in ctx.tools() if found.startswith("workshop_")] == [name]
    assert "bench" not in ctx.module.tools[name].args


@then(parsers.parse('the bench that was open offered "{name}" alone'))
def offered_one(ctx: Ctx, name: str) -> None:
    assert ctx.answers == [(name,)]
    assert [(tool_name) for _, tool_name, _ in ctx.calls] == [name]
    assert ctx.benches.open_ids() == ()


@then("the plan is returned")
def plan_returned(ctx: Ctx) -> None:
    assert ctx.plan is not None
    assert ctx.plan.error is None, ctx.plan.error
    assert ctx.plan.plan is not None
    assert "ava a small open-weight model served locally" in ctx.main().prompts[1]


@given(parsers.parse("a token cap of {tokens:d} tokens on the performance agent"))
def capped(ctx: Ctx, tokens: int) -> None:
    ctx.caps = AgentCaps(tokens=tokens)


@given("a context learner and a performance agent scripted to ask it through the workshop")
def learner_through(ctx: Ctx) -> None:
    analysis = fenced(
        json.dumps(
            {
                "pattern": "the agent changes an order before it reads it",
                "evidence": ["e-t1"],
                "surface": "resolve",
                "aim": "read the order before any change",
            }
        ),
        "json",
    )
    ctx.scripts[REFLECT.role] = (analysis, fenced(REWRITE))
    ctx.scripts[RUNNER.role] = (
        action("Ask the learner.", f"r = workshop_optimise_instructions(aim={AIM!r})\nprint(r)"),
        action("Answer.", f'SUBMIT(change_set=[r["change"]], summary={SUMMARY!r})'),
    )


@then(parsers.parse('the implement answer\'s error is "{text}"'))
def error_is(ctx: Ctx, text: str) -> None:
    assert ctx.changes[-1].error == text
    assert ctx.changes[-1].changes == ()


@then("the answer's usage counts the learner's calls beside the agent's")
def usage_counts(ctx: Ctx) -> None:
    found = ctx.changes[-1]
    roles = {use.role for use in found.usage}
    assert {RUNNER.role, REFLECT.role} <= roles
    # One step of the agent (110 tokens) and the learner's two calls (220): past the cap of
    # 300, so the agent's next step was refused before it was sent.
    assert tokens_of(found.usage) == 330
    assert [(named is not None, name) for named, name, _ in ctx.calls] == [
        (True, "optimise_instructions")
    ]
    assert len(ctx.models[REFLECT.role].prompts) == 2


def test_a_workshop_call_may_wait_as_long_as_one_step_of_the_agents_code() -> None:
    """Note 160, "How stage B is built", decision 3: a learner runs inside one tool call."""
    from habitat_learn.core.diagnose import STEP_SECONDS
    from habitat_learn.shell.agent import TOOL_SECONDS, tool_seconds

    assert tool_seconds("workshop") == STEP_SECONDS > TOOL_SECONDS
    assert tool_seconds("memory") == tool_seconds("interactions") == TOOL_SECONDS
