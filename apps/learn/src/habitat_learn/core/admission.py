"""What a learner asks the job API before each reflection call, and how it knows the gateway
refused one for its key's budget (design note 103). Pure.

A call's size is its prompt's estimated input tokens (characters over 4) and its maximum output
(the endpoint's `max_tokens`, else 8,192). The round's own count of what its reflection used so
far goes with it, which covers the usage stream's lag. The gateway answers a key past its budget
with 429 and a body naming the budget; the error a model call raises carries both, here or in a
cause, as LiteLLM reports them.
"""

from collections.abc import Iterator, Mapping, Sequence
from typing import cast

from habitat_core.episodes import Usage
from habitat_core.gateway import gateway_budget_spent
from habitat_core.learning import DEFAULT_MAX_OUTPUT, AdmitRequest, estimated_tokens
from pydantic import JsonValue

# GEPA's reflection prompt: a text, or chat messages.
Prompt = str | Sequence[Mapping[str, object]]


def _part(part: object) -> str:
    return (
        str(cast(Mapping[str, object], part).get("text", "")) if isinstance(part, Mapping) else ""
    )


def _content(content: object) -> str:
    """A message's text: its content, or the text parts of a content list."""
    if isinstance(content, str):
        return content
    if isinstance(content, Sequence):
        return "".join(_part(part) for part in cast(Sequence[object], content))
    return ""


def prompt_text(prompt: Prompt) -> str:
    """The text a prompt sends: itself, or every message's content in order."""
    if isinstance(prompt, str):
        return prompt
    return "".join(_content(message.get("content")) for message in prompt)


def max_output(params: Mapping[str, JsonValue]) -> int:
    """A call's maximum output: the endpoint's `max_tokens`, else 8,192."""
    found = params.get("max_tokens")
    if isinstance(found, int) and not isinstance(found, bool) and found > 0:
        return found
    return DEFAULT_MAX_OUTPUT


def admit_request(role: str, prompt: str, limit: int, used: Usage | None) -> AdmitRequest:
    """B103.4: the call's role and size, and what the round's calls on that role used so far."""
    return AdmitRequest(
        role=role,
        input_tokens=estimated_tokens(prompt),
        max_output_tokens=limit,
        used_input_tokens=used.input_tokens if used else 0,
        used_cached_input_tokens=used.cached_input_tokens if used else 0,
        used_output_tokens=used.output_tokens if used else 0,
    )


def _causes(error: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    found: BaseException | None = error
    while found is not None and id(found) not in seen:
        seen.add(id(found))
        yield found
        found = found.__cause__ or found.__context__


def budget_refusal(error: BaseException) -> str | None:
    """B103.5: the gateway's answer when `error`, or one of its causes, is a key past its
    budget; none for anything else, throttling (a 429 without the marker) included."""
    for found in _causes(error):
        status = getattr(found, "status_code", None)
        text = str(found)
        if gateway_budget_spent(status if isinstance(status, int) else None, text):
            return text
    return None
