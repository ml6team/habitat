# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false, reportMissingTypeStubs=false
"""The triage module: one label from the department's processes (design note 044).

The prompt is `habitat_core.triage.triage_messages`, a pure function in the core, so every
caller sends the same words. The call goes through DSPy's LM (LiteLLM, pointed at the
gateway or a backend) as resolve's does; DSPy's adapter formatting is not used, so the prompt
stays reproducible byte for byte outside DSPy (owned model training relied on that until
note 121 removed it).
"""

import warnings
from collections.abc import Awaitable, Callable, Mapping
from typing import cast

import dspy
from habitat_core.domain import ModelEndpoint, Turn
from habitat_core.triage import (
    ChatMessage,
    Process,
    TriageReply,
    TriageRequest,
    clipped_raw,
    parse_label,
    triage_messages,
)

from habitat_rollout.core.render import add_usage, returned_models
from habitat_rollout.shell.calls import timed
from habitat_rollout.shell.modules import TRIAGE_INSTRUCTIONS, Usages

# One model call: (endpoint, messages) -> (the answer's text, a DSPy usage report, the model
# versions the provider returned (design note 119)).
Complete = Callable[
    [ModelEndpoint, tuple[ChatMessage, ...]],
    tuple[str, Mapping[str, object], tuple[str, ...]],
]
LmFactory = Callable[[ModelEndpoint], dspy.BaseLM]
TriageFn = Callable[[tuple[Turn, ...], Usages], Awaitable[tuple[str | None, str, Usages]]]


def _text(output: object) -> str:
    if isinstance(output, str):
        return output
    if isinstance(output, dict):
        return str(cast(dict[str, object], output).get("text") or "")
    return str(output or "")


def dspy_complete(lm_for: LmFactory) -> Complete:
    """A completion through DSPy's LM, with the call's usage and the model version that
    answered it from the LM's history (design note 119)."""

    def complete(
        endpoint: ModelEndpoint, messages: tuple[ChatMessage, ...]
    ) -> tuple[str, Mapping[str, object], tuple[str, ...]]:
        lm = lm_for(endpoint)
        with warnings.catch_warnings():
            # DSPy 3.4 warns that dictionaries in `messages=` go away in 3.5; its own
            # adapters call the LM the same way. Pinned at 3.4.0; migrate with the pin.
            warnings.simplefilter("ignore", DeprecationWarning)
            outputs = lm(messages=[m.model_dump() for m in messages])
        history = cast(list[dict[str, object]], getattr(lm, "history", None) or [])
        usage = history[-1].get("usage") if history else None
        first = outputs[0] if isinstance(outputs, list) and outputs else ""
        reported = {endpoint.model: usage if isinstance(usage, dict) else {}}
        return _text(first), reported, returned_models(history[-1:])

    return complete


def make_triage(
    endpoint: ModelEndpoint,
    instructions: str | None,
    processes: tuple[Process, ...],
    complete: Complete,
) -> TriageFn:
    async def triage(opening: tuple[Turn, ...], usage: Usages) -> tuple[str | None, str, Usages]:
        messages = triage_messages(instructions or TRIAGE_INSTRUCTIONS, processes, opening)
        (answer, reported, returned), timing = await timed(
            lambda: complete(endpoint, messages), endpoint.retry, role=endpoint.role
        )
        return (
            parse_label(answer, processes),
            answer,
            add_usage(usage, endpoint.role, reported, timing, returned),
        )

    return triage


async def triage_once(request: TriageRequest, complete: Complete) -> TriageReply:
    """`POST /triage`: one decision on an opening; no session, no tools (B044.9)."""
    triage = make_triage(request.model, request.instructions, request.processes, complete)
    label, answer, usage = await triage(request.opening, {})
    return TriageReply(
        label=label, raw=clipped_raw(answer), usage=tuple(usage[r] for r in sorted(usage))
    )
