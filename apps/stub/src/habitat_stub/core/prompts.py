"""Reading the prompts the stub is sent (design note 068). Pure.

DSPy's chat adapter lists a signature's output fields in its system message and each input
field under a `[[ ## name ## ]]` marker; Habitat's triage prompt lists its processes; τ's
user simulator sends the customer's own turns as `assistant` messages.
"""

import re
from collections.abc import Mapping, Sequence
from typing import cast

OUTPUT_HEADER = "Your output fields are:"
FIELD = re.compile(r"^\d+\. `(\w+)` \((.*?)\)(?::|$)")
TOOL = re.compile(r"(?:^|[\[\s\"',])(\w+), whose description is")
PROCESS = re.compile(r"^- ([a-z0-9_]+):", re.MULTILINE)
PROCESSES_HEADER = "\nProcesses:\n"
CONVERSATION = "conversation"

Message = Mapping[str, object]


def content(message: Message) -> str:
    """A message's text: a string, or the text parts of a list of parts."""
    value = message.get("content")
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = cast(list[object], value)
        return "".join(
            str(cast(Mapping[str, object], p).get("text", ""))
            for p in parts
            if isinstance(p, Mapping)
        )
    return ""


def text_of(messages: Sequence[Message]) -> str:
    """The prompt as one text, in order: what tokens and caching are counted on."""
    return "".join(f"{m.get('role', '')}\n{content(m)}\n\n" for m in messages)


def system_text(messages: Sequence[Message]) -> str:
    return "\n".join(content(m) for m in messages if m.get("role") == "system")


def last_user_text(messages: Sequence[Message]) -> str:
    users = [content(m) for m in messages if m.get("role") == "user"]
    return users[-1] if users else ""


def output_fields(system: str) -> tuple[tuple[str, str], ...]:
    """DSPy's output fields and their types, in order; none for other prompts."""
    if OUTPUT_HEADER not in system:
        return ()
    found: list[tuple[str, str]] = []
    for line in system.split(OUTPUT_HEADER, 1)[1].splitlines()[1:]:
        match = FIELD.match(line)
        if match is not None:
            found.append((match.group(1), match.group(2)))
        elif not line.startswith(" "):
            break
    return tuple(found)


def input_field(user: str, name: str) -> str:
    """The value of one input field in DSPy's user message."""
    marker = f"[[ ## {name} ## ]]\n"
    if marker not in user:
        return ""
    return user.split(marker, 1)[1].split("\n\n[[ ## ", 1)[0]


def listed_tools(tools: str) -> tuple[str, ...]:
    """The tool names DSPy's rendering of a tools field lists, in order: each item reads
    `<name>, whose description is ...`."""
    return tuple(TOOL.findall(tools))


def agent_actions(conversation: str) -> int:
    """Agent replies and tool calls after the customer first spoke: the resolve step."""
    lines = conversation.splitlines()
    first = next((i for i, line in enumerate(lines) if line.startswith("Customer:")), len(lines))
    return sum(1 for line in lines[first:] if line.startswith(("Agent: ", "Agent called ")))


def processes(system: str) -> tuple[str, ...]:
    """The process labels a triage prompt lists, in order."""
    if PROCESSES_HEADER not in system:
        return ()
    return tuple(PROCESS.findall(system.split(PROCESSES_HEADER, 1)[1]))


def customer_turns(messages: Sequence[Message]) -> int:
    """How many times the customer has spoken: τ sends its turns as `assistant` messages."""
    return sum(1 for m in messages if m.get("role") == "assistant")
