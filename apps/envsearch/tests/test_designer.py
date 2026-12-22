"""EnvHarness's real designer agent through Habitat's adapter, with a scripted model."""

import json
from typing import Any

from envharness.infra.llm import ChatResponse, Message, ScriptedClient, ToolCall
from habitat_core.domain import ToolSpec

from habitat_envsearch.core.search import RolloutDigest, Rollouts
from habitat_envsearch.shell.designer import EnvHarnessDesigner, TolerantClient
from habitat_envsearch.shell.ports import TaskView
from habitat_envsearch.shell.prompts import SYSTEM

TOOLS = (
    ToolSpec(name="cancel", description="Cancel an order.", parameters={}, kind="write"),
    ToolSpec(name="confirm", description="Confirm.", parameters={}, kind="write", side="customer"),
)
TASK = TaskView(
    department="shop",
    task_id="t1",
    brief="Please cancel order o1.",
    baseline=Rollouts(
        digests=(RolloutDigest(seed=0, passed=True, gradable=True, actions=("look", "cancel")),)
    ),
)
RULES = "class _Rules(Rules):\n    pass\n"


def designer(responder: Any) -> EnvHarnessDesigner:
    return EnvHarnessDesigner(
        ScriptedClient(responder=responder),
        policy="Cancel pending orders.",
        tools=TOOLS,
        state_schema='{"orders": {"<3 keys>": "str"}}',
        band=(0.3, 0.7),
    )


def test_a_proposal_becomes_a_variant_with_setup_and_rules() -> None:
    seen: list[list[Message]] = []

    def respond(messages: list[Message], tools: list[dict[str, Any]] | None) -> ChatResponse:
        seen.append(messages)
        arguments = {
            "rationale": "Pre-cancel o3 and block cancels once.",
            "rules_code": RULES,
            "in_env_actions": [{"name": "cancel", "kwargs_json": json.dumps({"order": "o3"})}],
        }
        return ChatResponse(content="", tool_calls=[ToolCall("t", "propose_candidate", arguments)])

    made = designer(respond).write(TASK, None)
    assert not isinstance(made, str), made
    assert made.rules == RULES
    assert [(c.name, c.arguments) for c in made.setup] == [("cancel", {"order": "o3"})]
    assert seen[0][0].content == SYSTEM
    assert "Please cancel order o1." in seen[0][1].content


def test_a_setup_action_with_a_customer_tool_is_refused() -> None:
    def respond(messages: list[Message], tools: list[dict[str, Any]] | None) -> ChatResponse:
        arguments = {"rationale": "x", "in_env_actions": [{"name": "confirm", "kwargs_json": "{}"}]}
        return ChatResponse(content="", tool_calls=[ToolCall("t", "propose_candidate", arguments)])

    made = designer(respond).write(TASK, None)
    assert isinstance(made, str)
    assert "confirm" in made


def test_no_tool_call_yields_no_variant() -> None:
    made = designer(lambda messages, tools: ChatResponse(content="I think...")).write(TASK, None)
    assert made == "the candidate changes nothing"


def test_a_forced_call_answered_as_json_text_still_counts() -> None:
    reply = '```json\n{"rationale": "r", "rules_code": "class _Rules(Rules): pass"}\n```'
    client = TolerantClient(ScriptedClient(responder=lambda m, t: ChatResponse(content=reply)))
    forced = {"type": "function", "function": {"name": "propose_candidate"}}
    response = client.chat([], tools=[{"type": "function"}], tool_choice=forced)
    (call,) = response.tool_calls
    assert call.name == "propose_candidate"
    assert call.arguments["rules_code"] == "class _Rules(Rules): pass"
