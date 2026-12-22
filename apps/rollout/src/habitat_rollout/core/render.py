"""The conversation as the model reads it, and token usage per role (note 015). Pure."""

from collections.abc import Iterable, Mapping
from typing import cast

from habitat_core.canonical import canonical_json
from habitat_core.context import Lesson
from habitat_core.domain import Message, ToolCall, ToolResult, Turn, Value
from habitat_core.episodes import Usage
from pydantic import Field, JsonValue

RESULT_LIMIT = 4000
SPEAKERS = {"agent": "Agent", "customer": "Customer", "system": "Note"}


def _clip(text: str, limit: int) -> str:
    return (
        text if len(text) <= limit else f"{text[:limit]} [... {len(text) - limit} more characters]"
    )


def render(turns: Iterable[Turn], result_limit: int = RESULT_LIMIT) -> str:
    """One line per turn. Customer-side tool use is shown as the customer's action."""
    lines: list[str] = []
    for turn in turns:
        match turn:
            case Message(role=role, content=content):
                lines.append(f"{SPEAKERS[role]}: {content}")
            case ToolCall(side="customer", name=name):
                lines.append(f"(The customer used {name} on their side.)")
            case ToolCall(name=name, arguments=arguments):
                lines.append(f"Agent called {name}({canonical_json(arguments)})")
            case ToolResult(content=content, error=error):
                label = "Tool error" if error else "Tool result"
                lines.append(f"{label}: {_clip(content, result_limit)}")
    return "\n".join(lines)


def customer_result(turns: tuple[Turn, ...], result: ToolResult) -> bool:
    """Whether a result answers a customer-side call; the agent does not see those."""
    sides = {t.id: t.side for t in turns if isinstance(t, ToolCall)}
    return sides.get(result.call_id) == "customer"


def visible(turns: tuple[Turn, ...]) -> tuple[Turn, ...]:
    """What the agent can know: everything except the results of the customer's own calls."""
    return tuple(t for t in turns if not (isinstance(t, ToolResult) and customer_result(turns, t)))


def _count(value: object) -> int:
    return int(value) if isinstance(value, int | float) else 0


class CallTiming(Value):
    """One model call's time (design notes 069 and 071): the answered attempt's latency, the
    throttled answers before it, and the seconds waited in backoff."""

    seconds: float = Field(ge=0)
    throttled: int = Field(default=0, ge=0)
    waited: float = Field(default=0.0, ge=0)


def _timed(current: Usage, timing: CallTiming | None, prompt: int) -> dict[str, object]:
    if timing is None:
        return {}
    throttled = (current.throttled or 0) + timing.throttled
    waited = (current.waited or 0.0) + timing.waited
    return {
        "latencies": (*current.latencies, round(timing.seconds, 6)),
        "prompts": (*current.prompts, prompt),
        "throttled": throttled or None,
        "waited": round(waited, 6) if waited else None,
    }


def _first_seen(names: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(names))


def returned_models(history: Iterable[Mapping[str, object]]) -> tuple[str, ...]:
    """The model versions the provider returned on these model calls, distinct, in first-seen
    order (design note 119). DSPy's LM history keeps each answer's `model` field as
    `response_model`; LiteLLM passes it through, and through agentgateway it is the provider's
    model version."""
    found = (entry.get("response_model") for entry in history)
    return _first_seen(name for name in found if isinstance(name, str) and name)


def add_usage(
    totals: Mapping[str, Usage],
    role: str,
    reported: Mapping[str, object],
    timing: CallTiming | None = None,
    returned: Iterable[str] = (),
) -> dict[str, Usage]:
    """Fold one DSPy usage report ({model: {prompt_tokens, ...}}) into the per-role totals,
    with the call's timing when it was measured and the model versions that answered it
    (design note 119)."""
    current = totals.get(role, Usage(role=role, calls=0, input_tokens=0, output_tokens=0))
    prompt = completion = cached = 0
    for entry in reported.values():
        if isinstance(entry, dict):
            fields = cast(dict[str, object], entry)
            prompt += _count(fields.get("prompt_tokens"))
            completion += _count(fields.get("completion_tokens"))
            details = fields.get("prompt_tokens_details")
            if isinstance(details, dict):
                cached += _count(cast(dict[str, object], details).get("cached_tokens"))
    return {
        **totals,
        role: Usage.model_validate(
            {
                **current.model_dump(),
                "calls": current.calls + 1,
                "input_tokens": current.input_tokens + prompt,
                "output_tokens": current.output_tokens + completion,
                "cached_input_tokens": current.cached_input_tokens + cached,
                **_timed(current, timing, prompt),
                "returned_models": _first_seen((*current.returned_models, *returned)),
            }
        ),
    }


def prompt_schema(schema: JsonValue) -> JsonValue:
    """A tool's argument schema as the model should read it: without the `title` annotations
    that pydantic and MCP servers add. A small model copied `{"title": "Query", "type":
    "string"}` into the argument instead of a value. Property names are never touched, so an
    argument that is itself called `title` stays."""
    if isinstance(schema, list):
        return [prompt_schema(v) for v in cast(list[JsonValue], schema)]
    if not isinstance(schema, dict):
        return schema
    node = cast(dict[str, JsonValue], schema)
    cleaned: dict[str, JsonValue] = {}
    for key, value in node.items():
        if key == "title" and isinstance(value, str):
            continue
        if key in ("properties", "$defs", "definitions") and isinstance(value, dict):
            named = cast(dict[str, JsonValue], value)
            cleaned[key] = {name: prompt_schema(sub) for name, sub in named.items()}
        else:
            cleaned[key] = prompt_schema(value)
    return cleaned


def lessons_text(lessons: Iterable[Lesson]) -> str:
    """The context's lessons as resolve reads them: a numbered list, or "none" (note 020)."""
    lines = [f"{i}. {lesson.text}" for i, lesson in enumerate(lessons, start=1)]
    return "\n".join(lines) if lines else "none"
