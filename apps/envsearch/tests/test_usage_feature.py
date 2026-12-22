"""Step definitions for features/usage.feature (design note 100). Offline.

EnvHarness's real designer agent runs behind Habitat's adapter, on EnvHarness's scripted client:
every call answers with a candidate and carries a LiteLLM answer that reports its own prompt,
cached and completion tokens, as the production client's answers do. The evaluator is the
search feature's scripted one.
"""

from dataclasses import dataclass, field
from typing import Any

import litellm
import pytest
from envharness.infra.llm import ChatResponse, Message, ScriptedClient, ToolCall
from habitat_core.episodes import Usage
from habitat_core.learning import SearchPolicy, SearchResult
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_envsearch.shell.designer import EnvHarnessDesigner
from habitat_envsearch.shell.run import search

from .test_search_feature import TOOLS, ScriptedEvaluator, request

scenarios("usage.feature")


@dataclass
class Ctx:
    role: str = ""
    reported: list[tuple[int, int, int]] = field(default_factory=list[tuple[int, int, int]])
    designer: EnvHarnessDesigner | None = None
    result: SearchResult | None = None

    def respond(self, messages: list[Message], tools: list[dict[str, Any]] | None) -> ChatResponse:
        """Call n reports 900n + 3 prompt tokens, 64n of them cached, and 40 + n completion
        tokens, and answers with the first tool it is offered."""
        n = len(self.reported) + 1
        prompt_tokens, cached, completion = 900 * n + 3, 64 * n, 40 + n
        self.reported.append((prompt_tokens, cached, completion))
        name = str(tools[0]["function"]["name"]) if tools else ""
        arguments = {
            "rationale": f"call {n}",
            "rules_code": f"class _Rules(Rules):\n    # call {n}\n    pass\n",
            "decision": "refine",
        }
        raw = litellm.ModelResponse(
            model="scripted",
            usage=litellm.Usage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion,
                total_tokens=prompt_tokens + completion,
                prompt_tokens_details={"cached_tokens": cached},
            ),
        )
        calls = [ToolCall(id=f"t{n}", name=name, arguments=arguments)] if name else []
        return ChatResponse(content="", tool_calls=calls, raw=raw)


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('a designer model on "{role}" that reports different tokens on every call'))
def designer_model(ctx: Ctx, role: str) -> None:
    ctx.role = role
    ctx.designer = EnvHarnessDesigner(
        ScriptedClient(responder=ctx.respond),
        policy="Cancel pending orders.",
        tools=TOOLS,
        state_schema="",
        band=(0.3, 0.7),
        role=role,
    )


def run(ctx: Ctx, arms: tuple[SearchPolicy, ...], rollouts: int, designs: int) -> None:
    ctx.result = search(request(arms, rollouts, designs), ctx.designer, ScriptedEvaluator())


@when(parsers.parse("the bandit arm searches alone with a budget of {rollouts:d} rollouts"))
def bandit_alone(ctx: Ctx, rollouts: int) -> None:
    run(ctx, ("bandit",), rollouts, 0)


@when(
    parsers.parse(
        "the designer arm searches with it, with a budget of {rollouts:d} rollouts and "
        "{designs:d} designer calls"
    )
)
def designer_arm(ctx: Ctx, rollouts: int, designs: int) -> None:
    run(ctx, ("designer",), rollouts, designs)


@then("the designer answered no call")
def no_call(ctx: Ctx) -> None:
    assert ctx.reported == []


@then("the designer answered more than one call")
def several_calls(ctx: Ctx) -> None:
    assert len(ctx.reported) > 1


@then("the result holds no usage")
def no_usage(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.usage == ()
    assert "usage" not in ctx.result.model_dump(mode="json")


@then(
    parsers.parse(
        "the result's usage is one entry on \"{role}\" summing every call's input, cached input "
        "and output tokens"
    )
)
def summed(ctx: Ctx, role: str) -> None:
    assert ctx.result is not None
    assert ctx.result.usage == (
        Usage(
            role=role,
            calls=len(ctx.reported),
            input_tokens=sum(p for p, _, _ in ctx.reported),
            cached_input_tokens=sum(c for _, c, _ in ctx.reported),
            output_tokens=sum(o for _, _, o in ctx.reported),
        ),
    )
