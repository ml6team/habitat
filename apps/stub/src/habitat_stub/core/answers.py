"""What each persona answers (design note 068). Pure.

An answer is a function of the request alone: the transcript travels in the prompt, so
concurrent episodes cannot disturb each other and a repeated request gets the same answer.
"""

import json
from collections.abc import Sequence

from habitat_stub.core.prompts import (
    CONVERSATION,
    Message,
    agent_actions,
    customer_turns,
    input_field,
    last_user_text,
    listed_tools,
    output_fields,
    processes,
    system_text,
)
from habitat_stub.core.script import Persona

# Design note 127 §4: how a journey's visit asks its customer for the handover note (the τ
# pack's NOTE_REQUEST opens with it), sent as the company's last turn.
HANDOVER = "[Handover]"


def dspy_answer(values: Sequence[tuple[str, str]]) -> str:
    """Output fields in DSPy's chat-adapter shape, ending with the completion marker."""
    body = "".join(f"[[ ## {name} ## ]]\n{value}\n\n" for name, value in values)
    return f"{body}[[ ## completed ## ]]\n"


def neutral(kind: str, line: str) -> str:
    """A field's neutral value by its type: approving, empty, or the persona's line."""
    found = kind.strip()
    if found == "bool":
        return "True"
    if found in ("int", "float"):
        return "0"
    if found.startswith(("list", "tuple")):
        return "[]"
    if found.startswith("dict"):
        return "{}"
    if found == "ToolCalls":
        return json.dumps({"tool_calls": []})
    if found.startswith("Literal["):
        return found.removeprefix("Literal[").split(",")[0].strip(" ]'\"")
    return line


def resolve_step(persona: Persona, step: int, tools: Sequence[str]) -> tuple[str, str | None]:
    """The plan's step: (reply, tool) where exactly one is set. A call names the listed
    tools in turn; past the plan, or with no tools, the agent replies."""
    planned = persona.plan[step] if step < len(persona.plan) else "say"
    if planned == "call" and tools:
        calls = persona.plan[:step].count("call")
        return "", tools[calls % len(tools)]
    says = persona.plan[:step].count("say")
    return (persona.lines[says] if says < len(persona.lines) else persona.closing), None


def answer(persona: Persona, messages: Sequence[Message]) -> str:
    """The persona's answer to one request."""
    if persona.kind == "customer":
        if last_user_text(messages).startswith(HANDOVER):
            return persona.handover
        turn = customer_turns(messages)
        return persona.lines[turn] if turn < len(persona.lines) else persona.closing
    system = system_text(messages)
    fields = output_fields(system)
    names = {name for name, _ in fields}
    if persona.kind == "agent" and {"reply", "tool_calls"} <= names:
        user = last_user_text(messages)
        step = agent_actions(input_field(user, CONVERSATION))
        reply, tool = resolve_step(persona, step, listed_tools(input_field(user, "tools")))
        calls: list[dict[str, object]] = [{"name": tool, "args": {}}] if tool is not None else []
        values = {"reply": reply, "tool_calls": json.dumps({"tool_calls": calls})}
        return dspy_answer(
            [
                (name, values[name] if name in values else neutral(kind, persona.lines[0]))
                for name, kind in fields
            ]
        )
    if fields:
        return dspy_answer([(name, neutral(kind, persona.lines[0])) for name, kind in fields])
    labels = processes(system)
    if persona.kind == "agent" and labels:
        return labels[0]
    return persona.lines[0]
