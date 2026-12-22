"""Step definitions for features/diagnose.feature (design note 159 §3 and §4, B159.35). Offline.

The two models are DSPy language models whose provider is scripted, as in the usage feature:
DSPy records each call in the model's history exactly as it does for a real one. The module is
the real `dspy.RLM` and the interpreter the package's own local one (a CPython worker), so a
tool call written in the agent's code crosses the interpreter's boundary to the function the
agent was given. The MCP server is an in-process one, reached through the same client class as
a server over HTTP.
"""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Any

import dspy
import litellm
import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import ModelEndpoint
from mcp import Client
from mcp.server.mcpserver import MCPServer
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.api import create_app
from habitat_learn.core.diagnose import (
    CONTRACT,
    STEP_SECONDS,
    DiagnoseCaps,
    DiagnoseRequest,
    DiagnoseResult,
    Refused,
    ToolServer,
    diagnoses_of,
)
from habitat_learn.core.usage import tokens_of
from habitat_learn.shell.diagnose import LocalInterpreterFactory, ProseAdapter, run_diagnosis
from habitat_learn.shell.rounds import Rounds

scenarios("diagnose.feature")

# DSPy 3.4 marks a model defined by `forward` as its legacy interface, still supported in 3.4;
# here it only stands in for the provider. It also marks `RLM` experimental.
pytestmark = [
    pytest.mark.filterwarnings("ignore:Implementing custom LMs:DeprecationWarning"),
    pytest.mark.filterwarnings("ignore::UserWarning"),
]

VALID = "refunds issued without a lookup"
SCOPE = "department:billing"


def diagnosis(failure_class: str, **changed: Any) -> dict[str, Any]:
    return {
        "department": "billing",
        "failure_class": failure_class,
        "class_query": "SELECT case_id FROM cases WHERE outcome = 'failed'",
        "cases": ["case-1", "case-2"],
        "cause": "the agent refunds before it reads the order",
        "lever": "context",
        "reason": "the instructions never ask for the lookup",
        "covers": 7,
        "refuted_by": "failed cases where the lookup was made first",
        **changed,
    }


def action(reasoning: str, code: str) -> str:
    """One step of the agent, as DSPy's chat adapter reads it."""
    return (
        f"[[ ## note ## ]]\n{reasoning}\n\n"
        f"[[ ## code ## ]]\n```python\n{code}\n```\n\n[[ ## completed ## ]]"
    )


SUBMITTED = [
    diagnosis(VALID),
    diagnosis("writes to the record", class_query="DELETE FROM cases"),
]
SEARCH_ASK_SUBMIT = (
    action("Look first.", 'found = interactions_search(text="refund")\nprint(found)'),
    action("Read in bulk.", 'print(llm_query("Why did these fail? " + str(found)))'),
    action("Answer.", f"SUBMIT(diagnoses={SUBMITTED!r})"),
)
ASK_EVERY_STEP = action("Ask.", 'print(llm_query("Why?"))')
EXTRACTED = "[[ ## diagnoses ## ]]\n[]\n\n[[ ## completed ## ]]"


class ScriptedLM(dspy.BaseLM):  # type: ignore[misc]
    """A model whose provider is scripted: call n answers `replies[n]`, the last one again once
    the script is spent, and reports 100 prompt tokens and 10 completion tokens."""

    def __init__(self, endpoint: ModelEndpoint, replies: tuple[str, ...]) -> None:
        super().__init__(model=endpoint.model, cache=False)
        self.replies = replies
        self.calls = 0

    def forward(self, prompt: Any = None, messages: Any = None, **kwargs: Any) -> Any:
        if not self.replies:
            raise ConnectionError("the model cannot be reached")
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return litellm.ModelResponse(
            model=self.model,
            choices=[
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": reply},
                }
            ],
            usage=litellm.Usage(prompt_tokens=100, completion_tokens=10, total_tokens=110),
        )


class Ctx:
    def __init__(self) -> None:
        self.answer: object = None
        self.kept: tuple[Any, ...] = ()
        self.refused: tuple[Refused, ...] = ()
        self.main: tuple[str, ...] = ()
        self.second: tuple[str, ...] = ("They were refunded before the order was read.",)
        self.caps = DiagnoseCaps()
        self.functions: list[Callable[..., Any]] = []
        self.searched: list[str] = []
        self.servers: tuple[ToolServer, ...] = ()
        self.served: dict[str, MCPServer] = {}
        self.built: dict[str, Any] = {}
        self.models: dict[str, ScriptedLM] = {}
        self.module: Any = None
        self.result: DiagnoseResult | None = None
        self.status = 0
        self.body: Any = None

    def request(self, question: str = "Where does billing fail?") -> DiagnoseRequest:
        def endpoint(role: str) -> ModelEndpoint:
            return ModelEndpoint(
                role=role, model="openai/scripted", base_url="http://x.invalid", governed=False
            )

        return DiagnoseRequest(
            scope=SCOPE,
            question=question,
            model=endpoint("lab.runner"),
            second_model=endpoint("lab.reader"),
            servers=self.servers,
            caps=self.caps,
        )

    def build(self, endpoint: ModelEndpoint) -> ScriptedLM:
        replies = self.main if endpoint.role == "lab.runner" else self.second
        self.models[endpoint.role] = ScriptedLM(endpoint, replies)
        return self.models[endpoint.role]

    def recorded(self, *args: Any, **kwargs: Any) -> Any:
        """The real module, with what it was built from kept for the scenario to read."""
        self.built = kwargs
        self.module = dspy.RLM(*args, **kwargs)
        return self.module

    @asynccontextmanager
    async def connect(self, server: ToolServer) -> AsyncGenerator[Any]:
        async with Client(self.served[server.name]) as client:
            yield client

    def run(self) -> Callable[[DiagnoseRequest], DiagnoseResult]:
        return partial(
            run_diagnosis,
            tools=tuple(self.functions),
            build=self.build,
            module=self.recorded,
            connect=self.connect,
            # Named, never the default: without one an agent runs in the sandbox (B159.39).
            interpreter_factory=LocalInterpreterFactory(),
        )


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# The checks on an answer.


@given(parsers.parse('an agent\'s answer with a valid diagnosis of "{name}"'))
def answer_with(ctx: Ctx, name: str) -> None:
    ctx.answer = [diagnosis(name)]


@given(parsers.parse('a diagnosis of "{name}" whose class query is "{query}"'))
def with_query(ctx: Ctx, name: str, query: str) -> None:
    assert isinstance(ctx.answer, list)
    ctx.answer.append(diagnosis(name, class_query=query))


@given(parsers.parse('a diagnosis of "{name}" whose lever is "{lever}"'))
def with_lever(ctx: Ctx, name: str, lever: str) -> None:
    assert isinstance(ctx.answer, list)
    ctx.answer.append(diagnosis(name, lever=lever))


@given(parsers.parse('a diagnosis of "{name}" that names no case'))
def with_no_case(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.answer, list)
    ctx.answer.append(diagnosis(name, cases=[]))


@given(parsers.parse('an agent\'s answer that is the text "{text}"'))
def answer_text(ctx: Ctx, text: str) -> None:
    ctx.answer = text


@when(parsers.parse('the answer is checked for the scope "{scope}"'))
def checked(ctx: Ctx, scope: str) -> None:
    ctx.kept, ctx.refused = diagnoses_of(ctx.answer, scope)


@then(parsers.parse('the diagnoses kept are "{name}"'))
def kept(ctx: Ctx, name: str) -> None:
    assert [d.failure_class for d in ctx.kept] == [name]
    assert ctx.kept[0].scope == SCOPE, "an item with no scope takes the request's"


@then("no diagnosis is kept")
def none_kept(ctx: Ctx) -> None:
    assert ctx.kept == ()


@then(parsers.parse('item {item:d} is refused because "{reason}"'))
def refused(ctx: Ctx, item: int, reason: str) -> None:
    found = [r for r in ctx.refused if r.item == item]
    assert len(found) == 1, ctx.refused
    assert reason in found[0].reason


# The agent.


@given("a main model that cannot be reached")
def unreachable(ctx: Ctx) -> None:
    ctx.main = ()


@given(
    "a main model scripted to search the interactions, ask the second model, and submit one "
    "valid and one refused diagnosis"
)
def scripted(ctx: Ctx) -> None:
    ctx.main = SEARCH_ASK_SUBMIT


@given("a main model scripted to ask the second model in every step and never submit")
def never_submits(ctx: Ctx) -> None:
    # Two steps, then the module's forced extraction of an answer.
    ctx.main = (ASK_EVERY_STEP, ASK_EVERY_STEP, EXTRACTED)


@given("a second model that answers every call")
def second_model(ctx: Ctx) -> None:
    assert ctx.second


@given(parsers.parse('a tool "{name}" given as a Python function'))
def function_tool(ctx: Ctx, name: str) -> None:
    def search(text: str) -> list[dict[str, str]]:
        """Interactions that match the text, each with its case and trace id."""
        ctx.searched.append(text)
        return [{"case_id": "case-1", "trace_id": "t-1", "passage": f"a {text} was issued"}]

    search.__name__ = name
    ctx.functions.append(search)


@given(parsers.parse('an MCP server "{server}" that serves the tool "{tool}"'))
def mcp_server(ctx: Ctx, server: str, tool: str) -> None:
    served = MCPServer(server)

    def search(text: str) -> str:
        """Interactions that match the text."""
        ctx.searched.append(text)
        return f"case-1: a {text} was issued"

    served.add_tool(search, name=tool)
    ctx.served[server] = served
    ctx.servers = (ToolServer(name=server, url="http://tools.invalid/mcp"),)


@given(
    parsers.parse(
        "caps of {iterations:d} iterations, {calls:d} calls to the second model and "
        "{chars:d} output characters"
    )
)
def caps(ctx: Ctx, iterations: int, calls: int, chars: int) -> None:
    ctx.caps = DiagnoseCaps(iterations=iterations, second_model_calls=calls, output_chars=chars)


@given(parsers.parse("a token cap of {tokens:d} tokens"))
def token_cap(ctx: Ctx, tokens: int) -> None:
    ctx.caps = DiagnoseCaps(tokens=tokens)


@given("caps that name no token cap")
def no_token_cap(ctx: Ctx) -> None:
    ctx.caps = DiagnoseCaps(iterations=3)


@then(parsers.parse("the token cap is {tokens:d}"))
def default_cap(ctx: Ctx, tokens: int) -> None:
    assert ctx.caps.tokens == tokens


@then(parsers.parse("a token cap of {tokens:d} is refused"))
def cap_refused(tokens: int) -> None:
    with pytest.raises(ValidationError):
        DiagnoseCaps(tokens=tokens)


@then(parsers.parse('the result\'s error is "{text}"'))
def error_is(ctx: Ctx, text: str) -> None:
    assert result(ctx).error == text


@then(parsers.parse("the main model answered {main:d} calls and the second model {second:d}"))
def answered_calls(ctx: Ctx, main: int, second: int) -> None:
    assert (ctx.models["lab.runner"].calls, ctx.models["lab.reader"].calls) == (main, second)


@then(parsers.parse("the result's usage counts {tokens:d} tokens"))
def usage_counts(ctx: Ctx, tokens: int) -> None:
    assert tokens_of(result(ctx).usage) == tokens


@when(parsers.parse('the diagnostic agent is asked "{question}" for the scope "{scope}"'))
def asked(ctx: Ctx, question: str, scope: str) -> None:
    assert scope == SCOPE
    ctx.result = ctx.run()(ctx.request(question))


@when(parsers.parse('the request is posted to the service\'s "{path}"'))
def posted(ctx: Ctx, path: str, tmp_path: Any) -> None:
    app = create_app(Rounds(root=tmp_path), diagnose=ctx.run())
    with TestClient(app) as client:
        response = client.post(path, json=ctx.request().model_dump(mode="json"))
    ctx.status, ctx.body = response.status_code, response.json()
    # The same request, asked of the agent directly: the models are scripted, so it is equal.
    ctx.searched.clear()
    ctx.result = ctx.run()(ctx.request())


def result(ctx: Ctx) -> DiagnoseResult:
    assert ctx.result is not None
    return ctx.result


@then("the result holds no diagnosis")
def no_diagnosis(ctx: Ctx) -> None:
    assert result(ctx).diagnoses == ()


@then("the result's error names the failure")
def error_named(ctx: Ctx) -> None:
    error = result(ctx).error
    assert error is not None
    assert "cannot be reached" in error


@then("the result has no error")
def no_error(ctx: Ctx) -> None:
    assert result(ctx).error is None


@then(parsers.parse('the tool "{name}" was called from the interpreter with the text "{text}"'))
def tool_called(ctx: Ctx, name: str, text: str) -> None:
    assert ctx.searched == [text]
    assert name in ctx.module.tools
    assert ctx.built["tools"] == ctx.functions, "built with the tools the agent was given"


@then(parsers.parse('the result holds the diagnosis "{name}" with the scope "{scope}"'))
def holds(ctx: Ctx, name: str, scope: str) -> None:
    found = result(ctx).diagnoses
    assert [(d.failure_class, d.scope) for d in found] == [(name, scope)]
    assert found[0].cases == ("case-1", "case-2")


@then(parsers.parse('the result refuses item {item:d} because "{reason}"'))
def result_refuses(ctx: Ctx, item: int, reason: str) -> None:
    found = [r for r in result(ctx).refused if r.item == item]
    assert len(found) == 1, result(ctx).refused
    assert reason in found[0].reason


@then(
    parsers.parse(
        "the result reports {iterations:d} iterations, {calls:d} call to the second model and "
        "a trajectory of {steps:d} steps"
    )
)
@then(
    parsers.parse(
        "the result reports {iterations:d} iterations, {calls:d} calls to the second model and "
        "a trajectory of {steps:d} steps"
    )
)
def reports(ctx: Ctx, iterations: int, calls: int, steps: int) -> None:
    found = result(ctx)
    assert (found.iterations, found.second_model_calls, found.trajectory) == (
        iterations,
        calls,
        steps,
    )


@then(
    parsers.parse('the result\'s usage has an entry for the role "{main}" and one for "{second}"')
)
def usage(ctx: Ctx, main: str, second: str) -> None:
    by_role = {u.role: u for u in result(ctx).usage}
    assert set(by_role) == {main, second}
    # B159.126: the answer with a refused item was returned once: one more call.
    assert (by_role[main].calls, by_role[main].input_tokens) == (4, 400)
    assert (by_role[second].calls, by_role[second].output_tokens) == (1, 10)


@then(
    parsers.parse(
        "the module was built with {iterations:d} iterations, {calls:d} calls to the second "
        "model and {chars:d} output characters"
    )
)
def built_with(ctx: Ctx, iterations: int, calls: int, chars: int) -> None:
    assert (
        ctx.built["max_iters"],
        ctx.built["max_llm_calls"],
        ctx.built["max_output_chars"],
    ) == (iterations, calls, chars)
    assert isinstance(ctx.built["sub_lm"], ScriptedLM), "the second model is the module's own"
    assert type(ctx.module).__name__ == "RLM", "the module is the package's own"


@then(parsers.parse('the agent\'s tools include "{name}"'))
def tools_include(ctx: Ctx, name: str) -> None:
    assert name in ctx.module.tools
    assert ctx.module.tools[name].desc == "Interactions that match the text."


@then(parsers.parse('the server\'s tool "{tool}" was called with the text "{text}"'))
def server_called(ctx: Ctx, tool: str, text: str) -> None:
    assert ctx.searched == [text]


@then(parsers.parse("the answer is {status:d}"))
def answered(ctx: Ctx, status: int) -> None:
    assert ctx.status == status, ctx.body


@then("the answer's body is the result the agent returned")
def same_result(ctx: Ctx) -> None:
    assert ctx.body == result(ctx).model_dump(mode="json")
    assert ctx.body["diagnoses"][0]["failure_class"] == VALID
    assert ctx.body["refused"][0]["item"] == 2


class _Reply:
    text: str = ""
    read: Any = None


@pytest.fixture
def reply() -> _Reply:
    return _Reply()


@given("a model's reply that explains its next step and ends with one fenced block of Python")
def _(reply: _Reply) -> None:
    reply.text = (
        "The split column only holds `export`.\n\n```python\nr = q('select 1')\nprint(r)\n```\n"
    )


@given("a model's reply that is prose only")
def _(reply: _Reply) -> None:
    reply.text = "I will look at the cases next."


@when("the agent's adapter reads it for a step's reasoning and code")
def _(reply: _Reply) -> None:
    step = dspy.make_signature("question -> reasoning, code")
    try:
        reply.read = ProseAdapter().parse(step, reply.text)
    except Exception as refused:
        reply.read = refused


@then("the reasoning is the prose and the code is the block's content")
def _(reply: _Reply) -> None:
    assert reply.read == {
        "reasoning": "The split column only holds `export`.",
        "code": "r = q('select 1')\nprint(r)",
    }


@then("the adapter refuses it")
def _(reply: _Reply) -> None:
    assert isinstance(reply.read, Exception)


@given("the limit on one step of the agent's code", target_fixture="limit")
def _() -> float:
    return STEP_SECONDS


@then("the limit is 30 minutes, the interpreter is made with it, and the contract states it")
def _(limit: float) -> None:
    assert limit == 1800
    assert LocalInterpreterFactory()().execution_timeout == limit
    assert "30 minutes" in CONTRACT


# --- B159.57: the loop's ask narrows the memory server to `read` ------------------------------


@given(
    "a diagnose request whose memory server names the tool read alone",
    target_fixture="narrowed_body",
)
def narrowed_body() -> dict[str, object]:
    endpoint = {"role": "lab", "model": "m", "base_url": "http://gateway/v1", "governed": True}
    return {
        "scope": "an agent",
        "question": "why",
        "model": endpoint,
        "second_model": endpoint,
        "servers": [{"name": "memory", "url": "http://memory/mcp", "tools": ["read"]}],
        "caps": {"tokens": 1000, "iterations": 2, "second_model_calls": 1},
    }


@then("the request is read, and the server gives the agent that tool alone")
def narrowed_read(narrowed_body: dict[str, object]) -> None:
    from habitat_learn.core.diagnose import DiagnoseRequest

    request = DiagnoseRequest.model_validate(narrowed_body)
    assert request.servers[0].tools == ("read",)
