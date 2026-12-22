"""Step definitions for features/step_asks.feature (design note 159, "A step asks for its code
and one line on what it does", B159.122 to B159.125). Offline: the diagnostic agent on the
real `dspy.RLM` and the local interpreter, its models scripted and their asks kept."""

from dataclasses import dataclass, field
from typing import Any

import dspy
import pytest
from habitat_core.domain import ModelEndpoint
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.diagnose import DiagnoseCaps, DiagnoseRequest, DiagnoseResult
from habitat_learn.shell.agent import wire_signature
from habitat_learn.shell.diagnose import LocalInterpreterFactory, ProseAdapter, run_diagnosis

from .harness_agents import ScriptedLM, endpoint
from .test_diagnose_feature import SCOPE, VALID, diagnosis
from .test_unread_answers_feature import CODE, PROSE, invocation

scenarios("step_asks.feature")


def step(note: str, code: str) -> str:
    """One step as the runner asks for it: a line on what it does, and its code."""
    return (
        f"[[ ## note ## ]]\n{note}\n\n"
        f"[[ ## code ## ]]\n```python\n{code}\n```\n\n[[ ## completed ## ]]"
    )


REPLIES = (
    step("Look first.", "print('looked')"),
    step("Then read.", "print('read')"),
    step("Answer.", f"SUBMIT(diagnoses={[diagnosis(VALID)]!r})"),
)


@dataclass
class Ctx:
    main: tuple[str, ...] = ()
    models: dict[str, ScriptedLM] = field(default_factory=dict[str, ScriptedLM])
    result: DiagnoseResult | None = None
    text: str = ""
    read: Any = None

    def build(self, found: ModelEndpoint) -> ScriptedLM:
        replies = self.main if found.role == "lab.runner" else ("Nothing to add.",)
        self.models[found.role] = ScriptedLM(found, replies)
        return self.models[found.role]

    @property
    def asks(self) -> list[str]:
        return self.models["lab.runner"].prompts


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a main model that looks, reads and then submits")
def three_steps(ctx: Ctx) -> None:
    ctx.main = REPLIES


@when("the diagnosis is run")
def run(ctx: Ctx) -> None:
    request = DiagnoseRequest(
        scope=SCOPE, question="Where does billing fail?", model=endpoint("lab.runner"),
        second_model=endpoint("lab.reader"), servers=(), caps=DiagnoseCaps(),
    )  # fmt: skip
    ctx.result = run_diagnosis(
        request, build=ctx.build, interpreter_factory=LocalInterpreterFactory()
    )


@then(parsers.parse("the main model was asked {n:d} times"))
def asked(ctx: Ctx, n: int) -> None:
    assert len(ctx.asks) == n


@then(parsers.parse('no ask of the main model holds "{words}"'))
def no_ask_holds(ctx: Ctx, words: str) -> None:
    assert ctx.asks
    for number, ask in enumerate(ctx.asks, start=1):
        assert words.lower() not in ask.lower(), f"ask {number} holds {words!r}"


@then(parsers.parse('every ask of the main model holds "{words}"'))
def every_ask_holds(ctx: Ctx, words: str) -> None:
    assert ctx.asks
    for number, ask in enumerate(ctx.asks, start=1):
        assert words in ask, f"ask {number} does not hold {words!r}"


@then(parsers.parse('every ask of the main model names the output fields "{first}" and "{second}"'))
def names_fields(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.asks
    for ask in ctx.asks:
        assert f"1. `{first}` (str)" in ask
        assert f"2. `{second}` (str)" in ask
        assert f"[[ ## {first} ## ]]" in ask


@then(parsers.parse('ask {n:d} of the main model holds "{words}"'))
def ask_holds(ctx: Ctx, n: int, words: str) -> None:
    assert words in ctx.asks[n - 1]


@then(parsers.parse('ask {n:d} of the main model does not hold "{words}"'))
def ask_lacks(ctx: Ctx, n: int, words: str) -> None:
    assert words not in ctx.asks[n - 1]


@then("the result holds the diagnosis and no error")
def returned(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.error is None, ctx.result.error
    assert [d.failure_class for d in ctx.result.diagnoses] == [VALID]


@then(parsers.parse("the run counts {steps:d} iterations"))
def counts(ctx: Ctx, steps: int) -> None:
    assert ctx.result is not None
    assert ctx.result.iterations == steps


# --- The adapter's reading -----------------------------------------------------------------------


@given("a model's reply that explains its next step and ends with one fenced block of Python")
def reply_fenced(ctx: Ctx) -> None:
    ctx.text = f"{PROSE}\n\n```python\n{CODE}\n```\n"


@given("a model's reply that explains its next step and then invokes the interpreter with its code")
def reply_invokes(ctx: Ctx) -> None:
    ctx.text = f"{PROSE}\n\n\n{invocation(CODE)}\n"


@when("the agent's adapter reads it for a step's line and code")
def adapter_reads(ctx: Ctx) -> None:
    asked_for = wire_signature(dspy.make_signature("question -> reasoning, code"))
    ctx.read = ProseAdapter().parse(asked_for, ctx.text)


@then("the line is the prose and the code is the block's content")
@then("the line is the prose and the code is the invocation's")
def reads_step(ctx: Ctx) -> None:
    assert ctx.read == {"note": PROSE, "code": CODE}
