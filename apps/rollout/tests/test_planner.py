"""The planner sub-agent through DSPy's own adapter, offline (design note 041, B041.18)."""

import asyncio

import dspy
from habitat_core.domain import ModelEndpoint, ToolSpec

from habitat_rollout.core.harness import plan_steps
from habitat_rollout.shell.modules import Usages, make_planner

ENDPOINT = ModelEndpoint(
    role="agent.ava.resolve", model="dummy", base_url="http://x", governed=False
)
TOOLS = (
    ToolSpec(name="find_member", description="Find a member.", parameters={}, kind="read"),
    ToolSpec(name="renew_loan", description="Renew a loan.", parameters={}, kind="write"),
)


def planned(lm: dspy.utils.DummyLM) -> tuple[str, ...]:
    plan = make_planner(ENDPOINT, lm=lm)

    async def run() -> tuple[tuple[str, ...], Usages]:
        return await plan("Be kind.", "Customer: renew my loan, ada@example.org", TOOLS, {})

    names, _ = asyncio.run(run())
    return names


def test_the_planner_returns_the_tool_names_in_order() -> None:
    lm = dspy.utils.DummyLM([{"calls": '["find_member", "teleport", "renew_loan"]'}])
    names = planned(lm)
    assert names == ("find_member", "teleport", "renew_loan")
    assert plan_steps(names, TOOLS) == ("find_member", "renew_loan")


def test_an_answer_the_planner_cannot_parse_is_no_plan() -> None:
    lm = dspy.utils.DummyLM([{"nonsense": "?"}] * 4)
    assert planned(lm) == ()


def test_plan_steps_keep_the_first_mention_of_each_offered_tool() -> None:
    names = ("find_member", " find_member ", "renew_loan", "find_member")
    assert plan_steps(names, TOOLS) == ("find_member", "renew_loan")
    assert plan_steps((), TOOLS) == ()
