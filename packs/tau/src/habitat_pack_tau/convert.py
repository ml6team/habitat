# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""Habitat's turns and τ's messages, both ways (design note 012).

Each Habitat tool call becomes its own τ message followed by its result, which is how
τ's live path records calls one at a time; τ's evaluators read calls in order.
"""

from collections.abc import Sequence
from typing import Literal, cast

from habitat_core.domain import Message, TokenUsage, ToolCall, ToolResult, Turn
from pydantic import JsonValue
from tau2.data_model.message import AssistantMessage, ToolMessage, UserMessage
from tau2.data_model.message import Message as TauMessage
from tau2.data_model.message import ToolCall as TauCall

Requestor = Literal["user", "assistant"]


def requestor(call: ToolCall) -> Requestor:
    return "user" if call.side == "customer" else "assistant"


def to_tau_call(call: ToolCall) -> TauCall:
    return TauCall(
        id=call.id, name=call.name, arguments=dict(call.arguments), requestor=requestor(call)
    )


def from_tau_call(call: TauCall) -> ToolCall:
    return ToolCall(
        id=call.id,
        name=call.name,
        arguments=cast(dict[str, JsonValue], dict(call.arguments)),
        side="customer" if call.requestor == "user" else "agent",
    )


def to_tau_messages(turns: Sequence[Turn]) -> list[TauMessage]:
    """The whole conversation as τ records it: what τ's evaluators read."""
    sides: dict[str, Requestor] = {}
    messages: list[TauMessage] = []
    for turn in turns:
        match turn:
            case Message(role="agent", content=content):
                messages.append(AssistantMessage(role="assistant", content=content))
            case Message(role="customer", content=content):
                messages.append(UserMessage(role="user", content=content))
            case Message():
                pass
            case ToolCall() as call:
                sides[call.id] = requestor(call)
                tau_call = to_tau_call(call)
                messages.append(
                    UserMessage(role="user", content=None, tool_calls=[tau_call])
                    if call.side == "customer"
                    else AssistantMessage(role="assistant", content=None, tool_calls=[tau_call])
                )
            case ToolResult() as result:
                messages.append(
                    ToolMessage(
                        id=result.call_id,
                        role="tool",
                        content=result.content,
                        requestor=sides.get(result.call_id, "assistant"),
                        error=result.error,
                    )
                )
    return messages


def to_customer_history(turns: Sequence[Turn]) -> list[TauMessage]:
    """What τ's user simulator may see: messages, and its own calls and their results."""
    customer_calls = {t.id for t in turns if isinstance(t, ToolCall) and t.side == "customer"}
    kept = [
        t
        for t in turns
        if isinstance(t, Message)
        or (isinstance(t, ToolCall) and t.side == "customer")
        or (isinstance(t, ToolResult) and t.call_id in customer_calls)
    ]
    return to_tau_messages(kept)


def from_tau_result(call: ToolCall, message: ToolMessage) -> ToolResult:
    return ToolResult(call_id=call.id, content=message.content or "", error=message.error)


def _count(value: object) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def reply_usage(raw: object) -> TokenUsage | None:
    """The tokens of the model call behind a τ reply (design note 093), from LiteLLM's response
    as τ keeps it (`raw_data`): prompt tokens, their cached part, and completion tokens. τ's
    own `usage` drops the cached part. None when the response reports no usage."""
    if not isinstance(raw, dict):
        return None
    usage = cast(dict[str, object], raw).get("usage")
    if not isinstance(usage, dict):
        return None
    found = cast(dict[str, object], usage)
    details = found.get("prompt_tokens_details")
    cached = (
        cast(dict[str, object], details).get("cached_tokens") if isinstance(details, dict) else 0
    )
    model = cast(dict[str, object], raw).get("model")
    return TokenUsage(
        input_tokens=_count(found.get("prompt_tokens")),
        cached_input_tokens=_count(cached),
        output_tokens=_count(found.get("completion_tokens")),
        # Design note 119: the model version the provider answered with, for the fingerprint.
        model=model if isinstance(model, str) and model else None,
    )
