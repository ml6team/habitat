"""Step definitions for features/sandbox_interpreter.feature (design note 159, B159.39,
B159.43, B159.44). Offline.

The module is the real `dspy.RLM` and its models are scripted, as in the diagnose feature. The
sandbox is a stand-in of its HTTP API (`tests/sandbox_api.py`): scripted for the failures, and
backed by the sandbox's own interpreter server for the runs, so the agent's code really runs in
a child process that keeps its namespace and the tools really cross the API.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import dspy
import litellm
import pytest
from dspy.primitives.code_interpreter import (
    CodeExecutionError,
    CodeInterpreter,
    CodeInterpreterError,
    FinalOutput,
)
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.shell.interpreter import SandboxInterpreter, SandboxInterpreterFactory

from .sandbox_api import ScriptedSandbox, ServerSandbox, gone, load_server, result, unreachable

scenarios("sandbox_interpreter.feature")

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implementing custom LMs:DeprecationWarning"),
    pytest.mark.filterwarnings("ignore::UserWarning"),
]

URL = "http://sandbox-pool:8080"
QUESTION = "Where does billing fail?"
ROWS = [{"case": "case-1", "text": "refund without a lookup"}, {"case": "case-2", "text": "ok"}]


def action(reasoning: str, code: str) -> str:
    """One step of the agent, as DSPy's chat adapter reads it."""
    return (
        f"[[ ## reasoning ## ]]\n{reasoning}\n\n"
        f"[[ ## code ## ]]\n```python\n{code}\n```\n\n[[ ## completed ## ]]"
    )


THREE_STEPS = (
    action("Look.", "print(1)"),
    action("Look again.", "print(2)"),
    action("And again.", "print(3)"),
)
LOOK_ASK_SUBMIT = (
    action("Look first.", "rows = lookup(text=question)\nprint(len(rows))"),
    action(
        "Read in bulk.",
        'import json\nkept = json.dumps(rows[0])\nprint(llm_query("Why did this fail? " + kept))',
    ),
    action("Answer.", "SUBMIT(answer=kept)"),
)


SECOND_REPLY = "[[ ## response ## ]]\nNo lookup.\n\n[[ ## completed ## ]]"


class ScriptedLM(dspy.BaseLM):  # type: ignore[misc]
    """A model whose provider is scripted: call n answers `replies[n]`, the last one again once
    the script is spent."""

    def __init__(self, name: str, replies: tuple[str, ...]) -> None:
        super().__init__(model=name, cache=False)
        self.replies = replies
        self.calls = 0
        self.prompts: list[str] = []

    def forward(self, prompt: Any = None, messages: Any = None, **kwargs: Any) -> Any:
        self.prompts.append(str(prompt or messages))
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


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Ctx:
    scripted: ScriptedSandbox | None = None
    server: ServerSandbox | None = None
    interpreters: list[SandboxInterpreter] = field(
        default_factory=lambda: list[SandboxInterpreter]()
    )
    main: ScriptedLM | None = None
    second: ScriptedLM | None = None
    script: tuple[str, ...] = THREE_STEPS
    tools: list[Any] = field(default_factory=lambda: list[Any]())
    looked_up: list[str] = field(default_factory=lambda: list[str]())
    answer: Any = None
    error: BaseException | None = None
    outcomes: list[Any] = field(default_factory=lambda: list[Any]())
    clock: Clock = field(default_factory=Clock)


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    context = Ctx()
    yield context
    for interpreter in context.interpreters:
        interpreter.shutdown()
    if context.server is not None:
        context.server.stop()


def scripted(ctx: Ctx) -> ScriptedSandbox:
    assert ctx.scripted is not None
    return ctx.scripted


def server(ctx: Ctx) -> ServerSandbox:
    assert ctx.server is not None
    return ctx.server


def interpreter(ctx: Ctx, **options: Any) -> SandboxInterpreter:
    sandbox = ctx.scripted or ctx.server
    assert sandbox is not None
    made = SandboxInterpreter(URL, transport=sandbox.transport(), **options)
    ctx.interpreters.append(made)
    return made


# --- Given -----------------------------------------------------------------------------------


@given("a sandbox whose interpreter workers are all held")
def all_held(ctx: Ctx) -> None:
    ctx.scripted = ScriptedSandbox(held=True)


@given(parsers.parse("a sandbox that loses its session at step {step:d}"))
def loses_session(ctx: Ctx, step: int) -> None:
    ctx.scripted = ScriptedSandbox(steps=[*(result(f"{n}\n") for n in range(1, step)), gone])


@given(parsers.parse("a sandbox that stops answering at step {step:d}"))
def stops_answering(ctx: Ctx, step: int) -> None:
    before = [result(f"{n}\n") for n in range(1, step)]
    ctx.scripted = ScriptedSandbox(steps=[*before, unreachable])


@given("a sandbox whose step asks for a tool that takes longer than the step limit")
def slow_tool(ctx: Ctx) -> None:
    ask = {"broker": {"tool": "slow", "arguments": {"n": 1}, "positional": []}}
    ctx.scripted = ScriptedSandbox(steps=[ask, result("never reached\n")])


@given(
    "a sandbox scripted to answer a result, nothing printed, a final, a syntax error, an error "
    "and a restart"
)
def every_end(ctx: Ctx) -> None:
    def done(kind: str, **more: Any) -> dict[str, Any]:
        return {"done": {"kind": kind, "seconds": 0.0, **more}}

    ctx.scripted = ScriptedSandbox(
        steps=[
            done("result", output="42\n"),
            done("result", output=""),
            done("final", fields={"answer": "x"}, output=""),
            done("syntax", error="SyntaxError: invalid syntax"),
            done("error", error="ZeroDivisionError: division by zero", output="so far\n"),
            done("restarted", error="the step computed for more than 120 s", output=""),
        ]
    )


@given("the sandbox's own interpreter server behind a stand-in of its API")
def own_server(ctx: Ctx) -> None:
    module = load_server()
    if module is None:
        pytest.skip("the sandbox's source is not beside this project")
    ctx.server = ServerSandbox(module)


@given(parsers.parse('a tool "{name}" given as a Python function'))
def a_tool(ctx: Ctx, name: str) -> None:
    def lookup(text: str) -> list[dict[str, str]]:
        """Cases whose text matches."""
        ctx.looked_up.append(text)
        return ROWS

    def failing(text: str) -> str:
        """Always fails."""
        raise LookupError(f"nothing for {text}")

    def opaque() -> object:
        """Returns something that is not JSON."""
        return {1, 2}

    lookup.__name__ = name
    ctx.tools = [lookup, failing, opaque]


# --- When ------------------------------------------------------------------------------------


def run_module(ctx: Ctx, script: tuple[str, ...]) -> None:
    sandbox = ctx.scripted or ctx.server
    assert sandbox is not None
    factory = SandboxInterpreterFactory(URL, transport=sandbox.transport())
    made: list[SandboxInterpreter] = []

    def recording() -> SandboxInterpreter:
        made.append(factory())
        return made[-1]

    recording.execution_instructions = factory.execution_instructions  # type: ignore[attr-defined]
    ctx.main = ScriptedLM("main", script)
    ctx.second = ScriptedLM("second", (SECOND_REPLY,))
    agent = dspy.RLM(
        "question -> answer",
        max_iters=5,
        tools=ctx.tools[:1],
        sub_lm=ctx.second,  # type: ignore[arg-type]
        interpreter_factory=recording,
    )
    try:
        with dspy.context(lm=ctx.main, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)):
            ctx.answer = agent(question=QUESTION)
    except Exception as error:
        ctx.error = error
    ctx.interpreters.extend(made)


@when("a recursive language model runs on the sandbox interpreter")
def runs(ctx: Ctx) -> None:
    run_module(ctx, THREE_STEPS)


@when("a recursive language model looks up, asks the second model about what it kept, and submits")
def runs_whole(ctx: Ctx) -> None:
    run_module(ctx, LOOK_ASK_SUBMIT)


@when("the interpreter runs the step")
def runs_slow_step(ctx: Ctx) -> None:
    def slow(n: int) -> int:
        ctx.clock.now += 31.0
        return n

    made = interpreter(ctx, tools={"slow": slow}, step_seconds=30.0, clock=ctx.clock)
    with pytest.raises(CodeInterpreterError) as raised:
        made.execute("print(slow(n=1))")
    ctx.error = raised.value


@when("the interpreter runs six steps")
def runs_six(ctx: Ctx) -> None:
    made = interpreter(
        ctx,
        tools={"lookup": lambda: None},
        output_fields=[{"name": "answer", "type": "str"}],
    )
    assert isinstance(made, CodeInterpreter)
    for number in range(6):
        try:
            ctx.outcomes.append(made.execute(f"step_{number}()", {"question": QUESTION}))
        except (SyntaxError, CodeExecutionError) as error:
            ctx.outcomes.append(error)


@when(
    "the interpreter runs a syntax error, a failing tool, a tool whose result is not JSON and a "
    "tool it was not given"
)
def runs_failures(ctx: Ctx) -> None:
    lookup, failing, opaque = ctx.tools
    made = interpreter(ctx, tools={"lookup": lookup, "failing": failing, "opaque": opaque})
    assert made.execute("kept = [row['case'] for row in lookup(text='refund')]") is None
    for code in (
        "def broken(:",
        "failing('refund')",
        "opaque()",
        "ungiven_tool(text='refund')",
    ):
        try:
            ctx.outcomes.append(made.execute(code))
        except (SyntaxError, CodeExecutionError) as error:
            ctx.outcomes.append(error)
    ctx.outcomes.append(made.execute("print(kept)"))


@when("two interpreters hold its two workers and a third starts")
def three_at_once(ctx: Ctx) -> None:
    first, second, third = (interpreter(ctx) for _ in range(3))
    assert first.execute("mine = 1\nprint(mine)") == "1\n"
    assert second.execute("print('mine' in globals())") == "False\n"
    with pytest.raises(CodeInterpreterError) as raised:
        third.start()
    ctx.error = raised.value


# --- Then ------------------------------------------------------------------------------------


@then(parsers.parse('the run ends with an interpreter error saying "{text}"'))
@then(parsers.parse('the step ends with an interpreter error saying "{text}"'))
@then(parsers.parse('the third ends with an interpreter error saying "{text}"'))
def ends_with(ctx: Ctx, text: str) -> None:
    assert ctx.answer is None
    assert isinstance(ctx.error, CodeInterpreterError), repr(ctx.error)
    assert not isinstance(ctx.error, CodeExecutionError), "not an error the model may repair"
    assert text in str(ctx.error)


@then(parsers.parse("the main model was called {count:d} times"))
def main_calls(ctx: Ctx, count: int) -> None:
    assert ctx.main is not None
    assert ctx.second is not None
    assert ctx.main.calls == count
    assert ctx.second.calls == 0


@then("no step's code was run anywhere")
def nothing_ran(ctx: Ctx) -> None:
    assert scripted(ctx).posted("call") == []
    assert [method for method, _, _ in scripted(ctx).requests] == ["POST"]


@then("the interpreter refuses another step without asking the sandbox")
def refuses_more(ctx: Ctx) -> None:
    (made,) = ctx.interpreters
    # Every step's code went to the sandbox, the lost one included; the session was closed.
    assert [body["code"] for body in scripted(ctx).posted("call")] == ["print(1)", "print(2)"]
    assert scripted(ctx).closed()
    asked = len(scripted(ctx).requests)
    with pytest.raises(CodeInterpreterError, match="has ended"):
        made.execute("print(3)")
    assert len(scripted(ctx).requests) == asked


@then("the session was closed")
def session_closed(ctx: Ctx) -> None:
    assert scripted(ctx).closed()
    assert scripted(ctx).posted("answer") == [], "the late result was not sent"


@then(
    "they are the printed text, nothing, the final output, a syntax error and two execution errors"
)
def six_outcomes(ctx: Ctx) -> None:
    printed, nothing, final, syntax, failed, restarted = ctx.outcomes
    assert printed == "42\n"
    assert nothing is None
    assert final == FinalOutput({"answer": "x"})
    assert isinstance(syntax, SyntaxError)
    assert "invalid syntax" in str(syntax)
    assert isinstance(failed, CodeExecutionError)
    assert "ZeroDivisionError" in str(failed)
    assert "so far" in str(failed)
    assert isinstance(restarted, CodeExecutionError)
    assert "computed for more than 120 s" in str(restarted)


@then("each step named the interpreter's tools and the fields of SUBMIT")
def steps_named(ctx: Ctx) -> None:
    calls = scripted(ctx).posted("call")
    assert len(calls) == 6
    assert calls[0] == {
        "code": "step_0()",
        "variables": {"question": QUESTION},
        "tools": ["lookup"],
        "fields": ["answer"],
    }


@then("the tool ran in this process with the question")
def tool_ran_here(ctx: Ctx) -> None:
    assert ctx.error is None, repr(ctx.error)
    assert ctx.looked_up == [QUESTION]
    assert ctx.answer.trajectory[0]["output"].strip() == "2"


@then("the second model was asked about the first step's variable")
def second_asked(ctx: Ctx) -> None:
    assert ctx.second is not None
    assert ctx.second.calls == 1
    assert "Why did this fail?" in ctx.second.prompts[0]
    assert "case-1" in ctx.second.prompts[0]
    assert "No lookup." in ctx.answer.trajectory[1]["output"]


@then("the answer is what SUBMIT was given")
def answer_submitted(ctx: Ctx) -> None:
    assert ctx.main is not None
    assert ctx.main.calls == 3
    assert ctx.answer.answer == '{"case": "case-1", "text": "refund without a lookup"}'
    assert len(ctx.answer.trajectory) == 3
    # The model was told where its code runs.
    assert "standard library only" in ctx.main.prompts[0]


@then("the session was closed and its worker freed")
def worker_freed(ctx: Ctx) -> None:
    assert server(ctx).sessions == {}
    assert server(ctx).log[0] == ("POST", "/interpreters")
    assert server(ctx).log[-1] == ("DELETE", "/interpreters/s1")
    assert server(ctx).opened == 1


@then("each is an error for the model to read, none ends the session")
def failures_return(ctx: Ctx) -> None:
    syntax, failing, opaque, ungiven, _ = ctx.outcomes
    assert isinstance(syntax, SyntaxError)
    assert isinstance(failing, CodeExecutionError)
    assert "RuntimeError: LookupError: nothing for refund" in str(failing)
    assert isinstance(opaque, CodeExecutionError)
    assert "the result of opaque is not JSON" in str(opaque)
    assert isinstance(ungiven, CodeExecutionError)
    assert "NameError: name 'ungiven_tool' is not defined" in str(ungiven)
    assert server(ctx).opened == 1
    assert len(server(ctx).sessions) == 1


@then("a variable set before them is still there")
def variable_kept(ctx: Ctx) -> None:
    assert ctx.outcomes[-1] == "['case-1', 'case-2']\n"
    assert ctx.looked_up == ["refund"]


@then("after one is shut down another starts")
def another_starts(ctx: Ctx) -> None:
    ctx.interpreters[0].shutdown()
    fourth = interpreter(ctx)
    assert fourth.execute("print('mine' in globals())") == "False\n"
    assert server(ctx).opened == 3
