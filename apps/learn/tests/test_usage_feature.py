"""Step definitions for features/usage.feature (design note 100). Offline.

The reflection model is a DSPy language model whose provider is scripted: every call answers
with the round's scripted reply and reports its own prompt, cached and completion tokens, as
LiteLLM reports them, and DSPy records each call in the model's history exactly as it does for
a real one. The rounds run the real GEPA and `optimize_anything` engines and DSPy's predictor.
"""

from pathlib import Path
from typing import Any

import dspy
import litellm
import pytest
from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import HarnessEnvelope
from habitat_core.episodes import Usage
from habitat_core.harness import HarnessProfile, HarnessSettings, settings_text
from habitat_core.learning import (
    ContextRequest,
    HarnessRequest,
    JobResult,
    LearnTask,
)
from pydantic import BaseModel
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.shell.gepa_round import run_round
from habitat_learn.shell.harness_round import run_harness_round
from habitat_learn.shell.models import Models

from .archives import ACTIVE, HARNESS, job

scenarios("usage.feature")

# DSPy 3.4 marks a model defined by `forward` as its legacy interface, still supported in 3.4;
# here it only stands in for the provider.
pytestmark = pytest.mark.filterwarnings("ignore:Implementing custom LMs:DeprecationWarning")


class ScriptedLM(dspy.BaseLM):  # type: ignore[misc]
    """A reflection model whose provider is scripted: call n reports 1000n + 7 prompt tokens,
    100n of them cached, and 50 + n completion tokens."""

    def __init__(self, endpoint: ModelEndpoint, reply: str) -> None:
        super().__init__(model=endpoint.model, cache=False)
        self.reply = reply
        self.reported: list[tuple[int, int, int]] = []

    def forward(self, prompt: Any = None, messages: Any = None, **kwargs: Any) -> Any:
        n = len(self.reported) + 1
        prompt_tokens, cached, completion = 1000 * n + 7, 100 * n, 50 + n
        self.reported.append((prompt_tokens, cached, completion))
        return litellm.ModelResponse(
            model=self.model,
            choices=[
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": self.reply},
                }
            ],
            usage=litellm.Usage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion,
                total_tokens=prompt_tokens + completion,
                prompt_tokens_details={"cached_tokens": cached},
            ),
        )


class FailingJobs:
    """Every episode fails, so every iteration asks the reflection model again."""

    def episode(
        self,
        task: LearnTask,
        context: AgentContext | None = None,
        seed: int = 0,
        profile: HarnessProfile | None = None,
    ) -> JobResult:
        return job(task.task_id, task.split, "fail")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.role = ""
        self.built: list[ScriptedLM] = []
        self.result: BaseModel | None = None

    def endpoint(self) -> ModelEndpoint:
        return ModelEndpoint(
            role=self.role, model="openai/scripted", base_url="http://x.invalid", governed=False
        )

    def models(self, reply: str) -> Models:
        def build(endpoint: ModelEndpoint) -> ScriptedLM:
            found = ScriptedLM(endpoint, reply)
            self.built.append(found)
            return found

        return Models(build=build)

    def reported(self) -> list[tuple[int, int, int]]:
        return [call for lm in self.built for call in lm.reported]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def tasks(split: str, ids: range) -> tuple[LearnTask, ...]:
    return tuple(LearnTask(department="retail", task_id=str(i), split=split) for i in ids)  # type: ignore[arg-type]


@given(parsers.parse('a reflection model on "{role}" that reports different tokens on every call'))
def reflection_model(ctx: Ctx, role: str) -> None:
    ctx.role = role


@when(parsers.parse("a context round runs with a budget of {budget:d}"))
def context_round(ctx: Ctx, budget: int) -> None:
    request = ContextRequest(
        agent="ava", round="r1", active=ACTIVE, modules=("resolve",),
        train=tasks("train", range(4)), validation=tasks("validation", range(7, 9)),
        budget=budget, minibatch=2, reflection=ctx.endpoint(), jobs_url="http://jobs.invalid",
        run_dir=str(ctx.tmp / "context"),
    )  # fmt: skip
    reply = "```\nFollow the policy. Order ids start with '#': always include it.\n```"
    ctx.result = run_round(request, FailingJobs(), log=lambda _: None, models=ctx.models(reply))  # type: ignore[arg-type]


@when(parsers.parse("a harness round runs with a budget of {budget:d}"))
def harness_round(ctx: Ctx, budget: int) -> None:
    active = HarnessProfile(agent="ava", harness=HARNESS)
    request = HarnessRequest(
        agent="ava", round="h1", active=active, envelope=HarnessEnvelope(),
        train=tasks("train", range(4)), validation=tasks("validation", range(10, 12)),
        budget=budget, minibatch=2, reflection=ctx.endpoint(), jobs_url="http://jobs.invalid",
        run_dir=str(ctx.tmp / "harness"),
    )  # fmt: skip
    better = HarnessSettings.model_validate({"middleware": ["argument_repair"]})
    reply = f"```json\n{settings_text(better)}\n```"
    ctx.result = run_harness_round(
        request, FailingJobs(), log=lambda _: None, models=ctx.models(reply)
    )


@then("the model answered more than one call")
def several_calls(ctx: Ctx) -> None:
    assert len(ctx.reported()) > 1


@then(
    parsers.parse(
        "the result's usage is one entry on \"{role}\" summing every call's input, cached input "
        "and output tokens"
    )
)
def summed(ctx: Ctx, role: str) -> None:
    assert ctx.result is not None
    calls = ctx.reported()
    assert getattr(ctx.result, "usage") == (  # noqa: B009
        Usage(
            role=role,
            calls=len(calls),
            input_tokens=sum(p for p, _, _ in calls),
            cached_input_tokens=sum(c for _, c, _ in calls),
            output_tokens=sum(o for _, _, o in calls),
        ),
    )
    assert len(ctx.built) == 1, "one model per round, built through the round's models"
    assert len(ctx.built[0].history) == len(calls), "DSPy recorded every call"
