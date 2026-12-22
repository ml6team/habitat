"""Step definitions for features/agent_runner.feature (design note 159, B159.39 and the grants
of "How step 3 is built"). Offline: the models are scripted and the server is in-process."""

import inspect
from typing import Any

import pytest
from habitat_core.harness_asks import ServerAddress
from mcp.server.mcpserver import MCPServer
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.diagnose import DiagnoseRequest
from habitat_learn.shell.agent import AgentRan, run_agent, sandbox_factory
from habitat_learn.shell.diagnose import run_diagnosis
from habitat_learn.shell.interpreter import SANDBOX_URL_ENV, SandboxInterpreterFactory
from habitat_learn.shell.performance import run_implement, run_plan
from habitat_learn.shell.tracker import run_track

from .harness_agents import READER, RUNNER, Agents, Memory, action, address, plan_ask

scenarios("agent_runner.feature")

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implementing custom LMs:DeprecationWarning"),
    pytest.mark.filterwarnings("ignore::UserWarning"),
]


GATEWAY = "http://agentgateway.invalid:3000/mcp"
KEY = "hab-test-a-key-that-is-never-printed"


class Ctx(Agents):
    ran: AgentRan | None = None
    error: str | None = None
    servers: tuple[Any, ...] = ()
    # The tools of the in-process gateway that were called, by the names it lists.
    called: list[str]
    probe: str = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("no sandbox address in the service's environment")
def no_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SANDBOX_URL_ENV, raising=False)


@given(parsers.parse('the sandbox address "{url}" in the service\'s environment'))
def sandbox_at(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv(SANDBOX_URL_ENV, url)


@when("an agent is run with no interpreter named")
def run_unnamed(ctx: Ctx) -> None:
    request = DiagnoseRequest(
        scope="department:retail", question="Where does it fail?", model=RUNNER, second_model=READER
    )
    found = run_diagnosis(request, build=ctx.build)
    ctx.error = found.error
    assert found.diagnoses == ()
    # The same runner, asked directly, and the performance agent through it.
    ctx.ran = run_agent("question: str -> answer: str", "Answer.", {"question": "?"}, request)
    assert run_plan(plan_ask(), build=ctx.build).error == ctx.error


@then(parsers.parse('the run\'s error says "{text}"'))
def error_says(ctx: Ctx, text: str) -> None:
    assert ctx.error is not None
    assert text in ctx.error
    assert SANDBOX_URL_ENV in ctx.error


@then("it returned no answer")
def no_answer(ctx: Ctx) -> None:
    assert ctx.ran is not None
    assert ctx.ran.answer is None
    assert ctx.ran.use.error == ctx.error
    assert ctx.ran.use.usage == ()


@then("no model was built or called")
def no_model(ctx: Ctx) -> None:
    assert ctx.endpoints == []
    assert ctx.models == {}


@then(parsers.parse('the default interpreter is the sandbox\'s at "{url}"'))
def default_is_sandbox(url: str) -> None:
    found = sandbox_factory()
    assert isinstance(found, SandboxInterpreterFactory)
    assert found.url == url


@then("the local interpreter is used only when it is named")
def local_only_named() -> None:
    for run in (run_agent, run_diagnosis, run_plan, run_implement, run_track):
        assert inspect.signature(run).parameters["interpreter_factory"].default is None


@given(parsers.parse('an MCP server "{name}" that serves the tools "{tools}"'))
def memory_server(ctx: Ctx, name: str, tools: str) -> None:
    ctx.served[name] = Memory().server()
    ctx.servers = (address(name),)
    assert tools.split(", ") == ["read", "remember", "edit", "index", "report"]


@given(parsers.parse('the agent\'s address of "{name}" names the tool "{tool}"'))
def narrowed(ctx: Ctx, name: str, tool: str) -> None:
    ctx.servers = (address(name, tool),)


@when("an agent is run on the local interpreter")
def run_local(ctx: Ctx) -> None:
    code = f'{ctx.probe}()\nSUBMIT(answer="done")' if ctx.probe else 'SUBMIT(answer="done")'
    ctx.scripts[RUNNER.role] = (action("Answer.", code),)
    ask = plan_ask(servers=ctx.servers)
    ctx.ran = run_agent(
        "question: str -> answer: str", "Answer.", {"question": "?"}, ask, **ctx.options()
    )
    assert ctx.ran.use.error is None, ctx.ran.use.error
    assert ctx.ran.answer == {"answer": "done"}


@then(parsers.parse('the agent\'s tools of "{name}" are "{tools}"'))
def tools_are(ctx: Ctx, name: str, tools: str) -> None:
    assert [tool for tool in ctx.tools() if tool.startswith(f"{name}_")] == tools.split(", ")


# --- B160.12: a gateway address ------------------------------------------------------------------


def listing(ctx: Ctx, names: str) -> MCPServer:
    """An in-process server that lists `names` and notes which of them is called."""
    served = MCPServer("listing")
    ctx.called = []

    def offered(listed: str) -> None:
        def tool() -> str:
            ctx.called.append(listed)
            return listed

        served.add_tool(tool, name=listed, description=f"The tool {listed}.")

    for name in names.split(", "):
        offered(name)
    return served


@given(parsers.parse('a gateway that lists "{names}"'))
def gateway(ctx: Ctx, names: str) -> None:
    ctx.served["gateway"] = listing(ctx, names)


@given(parsers.parse('the agent\'s gateway addresses "{names}"'))
def gateway_addresses(ctx: Ctx, names: str) -> None:
    ctx.servers = tuple(ServerAddress(name=n, url=GATEWAY, key=KEY) for n in names.split(", "))
    for server in ctx.servers:
        ctx.served[server.name] = ctx.served["gateway"]


@given(parsers.parse('the agent\'s gateway address of "{name}" names the target "{target}"'))
def gateway_target(ctx: Ctx, name: str, target: str) -> None:
    ctx.servers = (ServerAddress(name=name, url=GATEWAY, key=KEY, prefix=target),)
    ctx.served[name] = ctx.served["gateway"]


@given(
    parsers.parse(
        'the agent\'s gateway address of "{name}" names the target "{target}" and the tool "{tool}"'
    )
)
def gateway_narrowed(ctx: Ctx, name: str, target: str, tool: str) -> None:
    ctx.servers = (ServerAddress(name=name, url=GATEWAY, key=KEY, prefix=target, tools=(tool,)),)
    ctx.served[name] = ctx.served["gateway"]


@given(parsers.parse('a server "{name}" at its own address that lists "{names}"'))
def own_address(ctx: Ctx, name: str, names: str) -> None:
    ctx.served[name] = listing(ctx, names)
    ctx.servers = (address(name),)


@then(parsers.parse('the agent\'s tools are "{tools}"'))
def all_tools_are(ctx: Ctx, tools: str) -> None:
    served = {s.name for s in ctx.servers}
    assert [t for t in ctx.tools() if t.split("_")[0] in served] == tools.split(", ")


@given(parsers.parse('the agent\'s code calls "{tool}"'))
def code_calls(ctx: Ctx, tool: str) -> None:
    ctx.probe = tool


@then(parsers.parse('the gateway\'s "{listed}" was called and no other'))
def calls_listed(ctx: Ctx, listed: str) -> None:
    assert ctx.called == [listed]


@then("a gateway address's key is the bearer of its client's requests")
def bearer(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from habitat_learn.shell import agent as runner

    seen: list[dict[str, str]] = []

    class StopError(Exception):
        pass

    def client(headers: dict[str, str] | None = None, **_kwargs: Any) -> Any:
        seen.append(dict(headers or {}))
        raise StopError

    monkeypatch.setattr(runner, "create_mcp_http_client", client)

    async def opened(server: Any) -> None:
        async with runner.connect_http(server):
            pass

    for server, wanted in (
        (ServerAddress(name="memory", url=GATEWAY, key=KEY, prefix="memory-lab"),
         {"authorization": f"Bearer {KEY}"}),
        (address("memory"), {}),
    ):  # fmt: skip
        with pytest.raises(StopError):
            asyncio.run(opened(server))
        assert seen.pop() == wanted


@then("the address's text does not hold the key")
def never_named() -> None:
    found = ServerAddress(name="memory", url=GATEWAY, key=KEY, prefix="memory-lab")
    assert KEY not in repr(found)
    assert KEY not in str(found)
    # The ask holds it, for the learn service alone; the prefix is omitted when empty.
    assert found.model_dump(mode="json")["key"] == KEY
    assert "prefix" not in ServerAddress(name="memory", url=GATEWAY).model_dump(mode="json")
    assert found.model_dump(mode="json")["prefix"] == "memory-lab"
