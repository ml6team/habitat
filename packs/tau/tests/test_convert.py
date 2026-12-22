"""Habitat turns and τ messages, both ways (design note 012). Offline: no τ data needed."""

from typing import Any

from habitat_core.domain import Message, TokenUsage, ToolCall, ToolResult, Turn
from tau2.data_model.message import AssistantMessage, ToolMessage, UserMessage

from habitat_pack_tau.convert import (
    from_tau_call,
    reply_usage,
    to_customer_history,
    to_tau_call,
    to_tau_messages,
)
from habitat_pack_tau.customer import TauCustomer, end_reason

TURNS: tuple[Turn, ...] = (
    Message(role="agent", content="Hi! How can I help you today?"),
    Message(role="customer", content="My data does not work."),
    ToolCall(id="a1", name="get_customer_by_phone", arguments={"phone_number": "555"}),
    ToolResult(call_id="a1", content='{"id": "C1"}'),
    ToolCall(id="u1", name="toggle_airplane_mode", arguments={}, side="customer"),
    ToolResult(call_id="u1", content="Airplane mode is now off."),
    Message(role="customer", content="Done."),
)


def test_each_call_becomes_its_own_message_with_the_right_requestor() -> None:
    messages = to_tau_messages(TURNS)
    assert [type(m).__name__ for m in messages] == [
        "AssistantMessage", "UserMessage", "AssistantMessage", "ToolMessage",
        "UserMessage", "ToolMessage", "UserMessage",
    ]  # fmt: skip
    agent_result, customer_result = messages[3], messages[5]
    assert isinstance(agent_result, ToolMessage)
    assert agent_result.requestor == "assistant"
    assert isinstance(customer_result, ToolMessage)
    assert customer_result.requestor == "user"


def test_the_customer_never_sees_the_agents_tool_use() -> None:
    history = to_customer_history(TURNS)
    calls = [
        c.name
        for m in history
        if isinstance(m, AssistantMessage | UserMessage)
        for c in m.tool_calls or []
    ]
    assert calls == ["toggle_airplane_mode"]
    assert all(m.requestor == "user" for m in history if isinstance(m, ToolMessage))


def test_a_call_survives_the_round_trip() -> None:
    call = ToolCall(id="u1", name="toggle_airplane_mode", arguments={"on": False}, side="customer")
    assert from_tau_call(to_tau_call(call)) == call


def test_stop_markers_map_to_reasons() -> None:
    assert end_reason("Thanks! ###STOP###") == "stop"
    assert end_reason("###TRANSFER###") == "transfer"
    assert end_reason("###OUT-OF-SCOPE###") == "out_of_scope"
    assert end_reason("Thanks!") == ""


# --- B093.6: the customer's reply carries its model call's tokens (design note 093) ---------

# LiteLLM's response as τ keeps it on the reply (`raw_data`), in the OpenAI shape the gateway
# and the stub answer with.
RAW: dict[str, Any] = {
    "usage": {
        "prompt_tokens": 1200,
        "completion_tokens": 40,
        "total_tokens": 1240,
        "prompt_tokens_details": {"cached_tokens": 1000},
    }
}


def test_b093_6_a_reply_carries_its_prompt_cached_and_completion_tokens() -> None:
    message = UserMessage(role="user", content="My data does not work.", raw_data=RAW)
    assert reply_usage(message.raw_data) == TokenUsage(
        input_tokens=1200, cached_input_tokens=1000, output_tokens=40
    )


def test_b119_3_a_reply_names_the_model_version_the_provider_returned() -> None:
    """Design note 119: the customer's returned model is part of the condition's fingerprint."""
    answered = {**RAW, "model": "gemini-3.1-flash-lite-001"}
    message = UserMessage(role="user", content="My data does not work.", raw_data=answered)
    found = reply_usage(message.raw_data)
    assert found is not None
    assert found.model == "gemini-3.1-flash-lite-001"
    assert reply_usage(RAW) == TokenUsage(
        input_tokens=1200, cached_input_tokens=1000, output_tokens=40
    )


def test_b093_6_a_reply_without_usage_carries_none() -> None:
    assert reply_usage(UserMessage(role="user", content="Hi.").raw_data) is None
    assert reply_usage({"usage": None}) is None
    assert reply_usage("not a response") is None
    uncached = {
        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "prompt_tokens_details": None}
    }
    assert reply_usage(uncached) == TokenUsage(
        input_tokens=5, cached_input_tokens=0, output_tokens=1
    )


class FakeSimulator:
    """τ's simulator, answering one message with LiteLLM's usage on it."""

    def get_init_state(self, message_history: object) -> object:
        return object()

    def generate_next_message(self, message: object, state: object) -> tuple[UserMessage, object]:
        return UserMessage(role="user", content="My data does not work.", raw_data=RAW), state


def test_b093_6_the_tau_customer_puts_the_tokens_on_its_reply() -> None:
    customer = TauCustomer.__new__(TauCustomer)
    customer._simulator = FakeSimulator()  # type: ignore[assignment]
    reply = customer.respond(TURNS[:1])
    assert reply.message == "My data does not work."
    assert reply.usage == TokenUsage(input_tokens=1200, cached_input_tokens=1000, output_tokens=40)
