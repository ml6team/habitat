"""Step definitions for features/second_model.feature (design note 164, B164.4 to B164.6).
Offline: the diagnostic agent on the real `dspy.RLM` and the local interpreter, its models
scripted; the second model's provider says whether an answer ended at the output cap."""

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import dspy
import litellm
import pytest
from habitat_core.domain import ModelEndpoint
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.diagnose import DiagnoseCaps, DiagnoseRequest, DiagnoseResult
from habitat_learn.shell.agent import reading
from habitat_learn.shell.diagnose import LocalInterpreterFactory, run_diagnosis

from .harness_agents import ScriptedLM
from .test_diagnose_feature import SCOPE, VALID, action, diagnosis

scenarios("second_model.feature")

SUBMIT = action("Answer.", f"SUBMIT(diagnoses={[diagnosis(VALID)]!r})")
ASK = action("Read in bulk.", 'print("READ:" + llm_query("Did the agent transfer?"))')
CUT_TEXT = "The agent first asked for the order and then"


class Reader(dspy.BaseLM):  # type: ignore[misc]
    """A second model whose provider is scripted: every call answers `text`, with the finish
    reason `length` when the answer ended at the output cap. An answer takes a few
    milliseconds, so a run's seconds of the second model are more than none."""

    def __init__(self, endpoint: ModelEndpoint, text: str, cut: bool) -> None:
        super().__init__(model=endpoint.model, cache=False)
        self.text, self.cut, self.calls = text, cut, 0

    def forward(self, prompt: Any = None, messages: Any = None, **kwargs: Any) -> Any:
        self.calls += 1
        time.sleep(0.005)
        return litellm.ModelResponse(
            model=self.model,
            choices=[
                {
                    "index": 0,
                    "finish_reason": "length" if self.cut else "stop",
                    "message": {"role": "assistant", "content": self.text},
                }
            ],
            usage=litellm.Usage(prompt_tokens=100, completion_tokens=10, total_tokens=110),
        )


@dataclass
class Ctx:
    cap: int | None = 1024
    text: str = ""
    cut: bool = False
    main: tuple[str, ...] = ()
    clock: Iterator[float] | None = None
    reader: Reader | None = None
    runner: ScriptedLM | None = None
    result: DiagnoseResult | None = None
    seconds: float = 0.0
    outputs: list[str] = field(default_factory=list[str])

    def endpoint(self, role: str) -> ModelEndpoint:
        params: dict[str, Any] = (
            {"max_tokens": self.cap} if role == "read.diagnostic" and self.cap else {}
        )
        return ModelEndpoint(
            role=role, model="openai/scripted", base_url="http://x.invalid", governed=False,
            params=params,
        )  # fmt: skip

    def build(self, found: ModelEndpoint) -> Any:
        if found.role == "lab.runner":
            self.runner = ScriptedLM(found, self.main)
            return self.runner
        self.reader = Reader(found, self.text, self.cut)
        return self.reader

    def run(self) -> None:
        request = DiagnoseRequest(
            scope=SCOPE, question="Where does billing fail?", model=self.endpoint("lab.runner"),
            second_model=self.endpoint("read.diagnostic"), servers=(), caps=DiagnoseCaps(),
        )  # fmt: skip
        self.result = run_diagnosis(
            request, build=self.build, interpreter_factory=LocalInterpreterFactory()
        )

    def shown(self) -> str:
        """What the agent's code printed of the second model's answer, as the main model was
        shown it in its next ask."""
        assert self.runner is not None
        return self.runner.prompts[-1]


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('a second model capped at {cap:d} output tokens that answers "{text}"'))
def answers(ctx: Ctx, cap: int, text: str) -> None:
    ctx.cap, ctx.text, ctx.cut = cap, text, False


@given(parsers.parse("a second model capped at {cap:d} output tokens whose answers end at the cap"))
def cut_at(ctx: Ctx, cap: int) -> None:
    ctx.cap, ctx.text, ctx.cut = cap, CUT_TEXT, True


@given("a second model with no output cap whose answers end at the cap")
def cut_uncapped(ctx: Ctx) -> None:
    ctx.cap, ctx.text, ctx.cut = None, CUT_TEXT, True


@given("a clock that reads 100.0, 104.0, 110.0 and 131.5 as two asks are sent and answered")
def clock(ctx: Ctx) -> None:
    ctx.clock = iter((100.0, 104.0, 110.0, 131.5))


@when("the agent's code asks the second model once")
def asks_once(ctx: Ctx) -> None:
    ctx.main = (ASK, SUBMIT)
    ctx.run()


@when("the agent's code asks the second model nothing")
def asks_nothing(ctx: Ctx) -> None:
    ctx.main = (SUBMIT,)
    ctx.run()


@when("the second model is asked twice")
def asked_twice(ctx: Ctx) -> None:
    assert ctx.clock is not None
    times = ctx.clock
    lm = Reader(ctx.endpoint("read.diagnostic"), ctx.text, ctx.cut)
    reads = reading(lm, ctx.cap, clock=lambda: next(times))
    lm("Did the agent transfer?")
    lm("Did the agent ask first?")
    ctx.seconds = reads.seconds


@then(parsers.parse('the code reads "{text}"'))
def reads_whole(ctx: Ctx, text: str) -> None:
    assert f"READ:{text}" in ctx.shown()
    assert "[cut off" not in ctx.shown().split("READ:")[1]


@then(parsers.parse('the code reads a first line "{line}" and then the answer\'s text'))
def reads_cut(ctx: Ctx, line: str) -> None:
    assert f"READ:{line}\n{CUT_TEXT}" in ctx.shown()


@then(parsers.parse("the second model was called {n:d} time"))
def called(ctx: Ctx, n: int) -> None:
    assert ctx.reader is not None
    assert ctx.reader.calls == n


@then(parsers.parse("the run's use counts {calls:d} call to the second model and {cut:d} cut off"))
@then(parsers.parse("the run's use counts {calls:d} calls to the second model and {cut:d} cut off"))
def use_counts(ctx: Ctx, calls: int, cut: int) -> None:
    assert ctx.result is not None
    assert ctx.result.error is None, ctx.result.error
    assert ctx.result.second_model_calls == calls
    assert ctx.result.second_model_cut_off == cut


@then(parsers.parse("the run's use holds {seconds:f} seconds of the second model"))
def use_seconds(ctx: Ctx, seconds: float) -> None:
    assert ctx.result is not None
    assert ctx.result.second_model_seconds == seconds


@then(parsers.parse("the run's use holds more than {seconds:f} seconds of the second model"))
def use_more(ctx: Ctx, seconds: float) -> None:
    assert ctx.result is not None
    assert ctx.result.second_model_seconds > seconds


@then(parsers.parse("the second model's asks took {seconds:f} seconds"))
def took(ctx: Ctx, seconds: float) -> None:
    assert ctx.seconds == seconds


@then(parsers.parse('the main model\'s first ask says what a first line "{line}" means'))
def told(ctx: Ctx, line: str) -> None:
    assert ctx.runner is not None
    first = ctx.runner.prompts[0]
    assert line in first
    assert "ask a shorter question" in first
