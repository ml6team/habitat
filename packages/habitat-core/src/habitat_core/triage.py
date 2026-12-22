"""Triage as a classification over a department's processes (design note 044). Pure.

A pack declares its processes, each a label and a one-line description; triage names one
label. The prompt is built here, in the core, so whatever sends it sends the same text, byte
for byte.
"""

import re
from collections.abc import Iterable
from typing import Final, Literal

from pydantic import Field

from .canonical import canonical_json
from .domain import Message, ModelEndpoint, ToolCall, ToolResult, Turn, Value
from .episodes import Usage

INFORM: Final = "inform"
TRANSFER: Final = "transfer"
REQUIRED: Final = (INFORM, TRANSFER)
DESCRIPTION_LIMIT: Final = 300
RAW_LIMIT: Final = 200
RESULT_LIMIT: Final = 2000
LABEL: Final = re.compile(r"^[a-z][a-z0-9_]*$")
ANSWER_RULE: Final = "Answer with exactly one label from the list, and nothing else."
SPEAKERS: Final = {"agent": "Agent", "customer": "Customer", "system": "Note"}
_THINKING: Final = re.compile(r"<think>.*?</think>", re.DOTALL)
_EDGES: Final = " \t\n`'\".,:;!*"


class Process(Value):
    """One process of a department: what triage may answer, and what it means."""

    label: str = Field(min_length=1)
    description: str = Field(min_length=1)


Processes = tuple[Process, ...]


def labels(processes: Iterable[Process]) -> tuple[str, ...]:
    return tuple(p.label for p in processes)


def process_problems(processes: Processes) -> tuple[str, ...]:
    """What makes a catalogue unusable, one message per problem; empty when it is sound."""
    found = labels(processes)
    duplicates = sorted({label for label in found if found.count(label) > 1})
    return (
        *(f"the label {label!r} is declared more than once" for label in duplicates),
        *(
            f"the label {label!r} is not an identifier (lower case, digits, underscores)"
            for label in dict.fromkeys(found)
            if not LABEL.fullmatch(label)
        ),
        *(
            f"the description of {p.label!r} is longer than {DESCRIPTION_LIMIT} characters"
            for p in processes
            if len(p.description) > DESCRIPTION_LIMIT
        ),
        *(f"no {required!r} process" for required in REQUIRED if required not in found),
    )


def intent_of(processes: Processes, label: str | None) -> str:
    """What resolve receives from triage (note 132 §6): for a write process, a hypothesis
    worded as one; for `inform`, `transfer` or no label, nothing, so whether to hand over
    stays the policy's decision in resolve (B132.6)."""
    found = next((p for p in processes if p.label == label), None)
    if found is None or found.label in REQUIRED:
        return ""
    return f"The customer's first message suggests: {found.label} ({found.description})"


# --- The prompt ------------------------------------------------------------------------------


class ChatMessage(Value):
    role: Literal["system", "user", "assistant"]
    content: str


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]} [... {len(text) - limit} more]"


def opening_text(opening: Iterable[Turn]) -> str:
    """The opening as the agent sees it: messages and the customer's own actions, never the
    results of the customer's tools (the agent cannot see those, note 015)."""
    turns = tuple(opening)
    customer_calls = {t.id for t in turns if isinstance(t, ToolCall) and t.side == "customer"}
    lines: list[str] = []
    for turn in turns:
        match turn:
            case Message(role=role, content=content):
                lines.append(f"{SPEAKERS[role]}: {content}")
            case ToolCall(side="customer", name=name):
                lines.append(f"(The customer used {name} on their side.)")
            case ToolCall(name=name, arguments=arguments):
                lines.append(f"Agent called {name}({canonical_json(arguments)})")
            case ToolResult(call_id=call_id) if call_id in customer_calls:
                continue
            case ToolResult(content=content, error=error):
                label = "Tool error" if error else "Tool result"
                lines.append(f"{label}: {_clip(content, RESULT_LIMIT)}")
    return "\n".join(lines)


def triage_messages(
    instructions: str, processes: Processes, opening: Iterable[Turn]
) -> tuple[ChatMessage, ChatMessage]:
    """The triage prompt: the context's instructions, the processes, the answer rule; then
    the opening. The context learner changes `instructions`; nothing else varies."""
    catalogue = "\n".join(f"- {p.label}: {p.description}" for p in processes)
    system = f"{instructions.strip()}\n\nProcesses:\n{catalogue}\n\n{ANSWER_RULE}"
    return (
        ChatMessage(role="system", content=system),
        ChatMessage(role="user", content=f"Conversation:\n{opening_text(opening)}"),
    )


def _named(label: str, text: str) -> bool:
    return re.search(rf"(?<![a-z0-9_]){re.escape(label)}(?![a-z0-9_])", text) is not None


def parse_label(answer: str, processes: Processes) -> str | None:
    """The label an answer names: an exact label, or the only label it mentions; else none."""
    known = labels(processes)
    text = _THINKING.sub("", answer).strip().lower()
    bare = text.strip(_EDGES)
    if bare in known:
        return bare
    named = [label for label in known if _named(label, text)]
    return named[0] if len(named) == 1 else None


# --- What apps exchange about triage ---------------------------------------------------------


class TriageRequest(Value):
    """`POST /triage` on the rollout: one decision, no session, no tools."""

    agent: str
    instructions: str | None = None
    processes: Processes = Field(min_length=1)
    opening: tuple[Turn, ...]
    model: ModelEndpoint


class TriageReply(Value):
    label: str | None
    raw: str = Field(max_length=RAW_LIMIT + 40)
    usage: tuple[Usage, ...] = ()


def clipped_raw(answer: str) -> str:
    return _clip(answer.strip(), RAW_LIMIT)


class TriageCheck(Value):
    """`POST /triage/check` on the grader: is this the task's process? Open splits only."""

    department: str
    task_id: str
    label: str


class TriageVerdict(Value):
    """The grader's whole answer: correct or not, never the process itself (B044.2)."""

    correct: bool


class TriageArm(Value):
    """One arm of a sealed triage comparison: its model and the instructions it reads."""

    model: ModelEndpoint
    instructions: str | None = None


class TriageArms(Value):
    candidate: TriageArm
    incumbent: TriageArm


class SealedTriageRequest(Value):
    """`POST /gate/sealed/triage` on the grader. Repeats, seeds and sample are its own."""

    purpose: Literal["gate", "measure"] = "gate"
    agent: str
    departments: tuple[str, ...] = Field(min_length=1)
    arms: TriageArms
    customers: dict[str, ModelEndpoint | None]
    env_url: str
    rollout_url: str
