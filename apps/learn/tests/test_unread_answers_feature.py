"""Step definitions for features/unread_answers.feature (design note 159, "An answer of the
lab runner that cannot be read as a step", B159.118 to B159.121). Offline: the diagnostic
agent on the real `dspy.RLM` and the local interpreter, its models scripted."""

from dataclasses import dataclass, field
from typing import Any

import dspy
import litellm
import pytest
from habitat_core.domain import ModelEndpoint
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.diagnose import DiagnoseCaps, DiagnoseRequest, DiagnoseResult
from habitat_learn.core.usage import tokens_of
from habitat_learn.shell.diagnose import LocalInterpreterFactory, ProseAdapter, run_diagnosis

from .test_diagnose_feature import SCOPE, VALID, action, diagnosis

scenarios("unread_answers.feature")

PROSE = "The split column only holds `export`."
CODE = "r = 1 + 1\nprint(r)"
SUBMIT = action("Answer.", f"SUBMIT(diagnoses={[diagnosis(VALID)]!r})")
FIRST = action("Look first.", "print('looked')")
PROSE_ONLY = "I will look at the cases next."
SECOND = action("Then read.", "print('read')")


def invocation(code: str, name: str = "python", parameter: str = "code") -> str:
    """A step's code as the lab runner's harness writes a tool call."""
    return (
        f'<invoke name="{name}">\n<parameter name="{parameter}">\n{code}\n</parameter>\n</invoke>'
    )


class Scripted(dspy.BaseLM):  # type: ignore[misc]
    """A model whose provider is scripted: call n answers `replies[n]`, the last one again
    once the script is spent; a reply that is an exception is raised, as a server's failure
    would be. Each call reports 100 prompt tokens and 10 completion tokens."""

    def __init__(self, endpoint: ModelEndpoint, replies: tuple[str | Exception, ...]) -> None:
        super().__init__(model=endpoint.model, cache=False)
        self.replies = replies
        self.calls = 0

    def forward(self, prompt: Any = None, messages: Any = None, **kwargs: Any) -> Any:
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        if isinstance(reply, Exception):
            raise reply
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


@dataclass
class Ctx:
    main: tuple[str | Exception, ...] = ()
    models: dict[str, Scripted] = field(default_factory=dict[str, Scripted])
    result: DiagnoseResult | None = None
    text: str = ""
    read: Any = None

    def build(self, endpoint: ModelEndpoint) -> Scripted:
        replies = self.main if endpoint.role == "lab.runner" else ("Nothing to add.",)
        self.models[endpoint.role] = Scripted(endpoint, replies)
        return self.models[endpoint.role]


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _endpoint(role: str) -> ModelEndpoint:
    return ModelEndpoint(
        role=role, model="openai/scripted", base_url="http://x.invalid", governed=False
    )


# --- The runs ------------------------------------------------------------------------------------


@given("a main model whose second call fails at its server")
def server_fails(ctx: Ctx) -> None:
    ctx.main = (FIRST, ConnectionError("the harness exited 1: the request was refused"), SUBMIT)


@given(
    parsers.parse("a main model that answers its second step in prose alone, {n:d} times in a row")
)
@given(
    parsers.parse("a main model that answers its second step in prose alone, {n:d} time in a row")
)
def prose_alone(ctx: Ctx, n: int) -> None:
    ctx.main = (FIRST, *([PROSE_ONLY] * n), SECOND, SUBMIT)


@given("a main model that writes its second step as an invocation of the interpreter")
def writes_invocation(ctx: Ctx) -> None:
    ctx.main = (FIRST, f"{PROSE}\n\n{invocation(CODE)}", SUBMIT)


@when("the diagnosis is run")
def run(ctx: Ctx) -> None:
    request = DiagnoseRequest(
        scope=SCOPE, question="Where does billing fail?", model=_endpoint("lab.runner"),
        second_model=_endpoint("lab.reader"), servers=(), caps=DiagnoseCaps(),
    )  # fmt: skip
    ctx.result = run_diagnosis(
        request, build=ctx.build, interpreter_factory=LocalInterpreterFactory()
    )


@then(parsers.parse("the main model was called {n:d} times"))
def called(ctx: Ctx, n: int) -> None:
    assert ctx.models["lab.runner"].calls == n


@then("the result holds no diagnosis and an error that names the server's failure")
def server_error(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.diagnoses == ()
    assert ctx.result.error is not None
    assert "the request was refused" in ctx.result.error


@then(parsers.parse('the result holds no diagnosis and an error that says "{words}"'))
def error_says(ctx: Ctx, words: str) -> None:
    assert ctx.result is not None
    assert ctx.result.diagnoses == ()
    assert ctx.result.error is not None
    assert words in ctx.result.error


@then("the result holds the diagnosis and no error")
def returned(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.error is None, ctx.result.error
    assert [d.failure_class for d in ctx.result.diagnoses] == [VALID]


@then(parsers.parse("the run counts {steps:d} iterations and the tokens of all {calls:d} calls"))
def counts(ctx: Ctx, steps: int, calls: int) -> None:
    assert ctx.result is not None
    assert ctx.result.iterations == steps
    assert tokens_of(ctx.result.usage) == calls * 110


# --- The adapter's reading -----------------------------------------------------------------------


@given("a model's reply that explains its next step and then invokes the interpreter with its code")
def reply_invokes(ctx: Ctx) -> None:
    ctx.text = f"{PROSE}\n\n\n{invocation(CODE)}\n"


@given("a model's reply that explains its next step and then invokes the interpreter twice")
def reply_invokes_twice(ctx: Ctx) -> None:
    ctx.text = f"{PROSE}\n\n{invocation(CODE)}\n\n{invocation('print(later)')}\n"


@given("a model's reply that explains its next step and then invokes a tool with no code parameter")
def reply_other_tool(ctx: Ctx) -> None:
    ctx.text = f"{PROSE}\n\n{invocation('select 1', name='query', parameter='sql')}\n"


@given("a model's reply that explains its next step and ends with one fenced block of Python")
def reply_fenced(ctx: Ctx) -> None:
    ctx.text = f"{PROSE}\n\n```python\n{CODE}\n```\n"


@when("the agent's adapter reads it for a step's reasoning and code")
def adapter_reads(ctx: Ctx) -> None:
    step = dspy.make_signature("question -> reasoning, code")
    try:
        ctx.read = ProseAdapter().parse(step, ctx.text)
    except Exception as refused:
        ctx.read = refused


@then("the adapter refuses it")
def refuses(ctx: Ctx) -> None:
    assert isinstance(ctx.read, Exception)


@then("the reasoning is the prose and the code is the invocation's")
@then("the reasoning is the prose and the code is the first invocation's alone")
@then("the reasoning is the prose and the code is the block's content")
def reads_step(ctx: Ctx) -> None:
    assert ctx.read == {"reasoning": PROSE, "code": CODE}
