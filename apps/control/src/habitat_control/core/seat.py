"""Parsing what a person types in a seat (design note 016). Pure."""

import json
from typing import Literal, cast

from habitat_core.domain import Message, ToolCall, ToolResult, Turn, Value
from pydantic import Field, JsonValue


class Typed(Value):
    kind: Literal["say", "call", "tools", "end", "help", "invalid"]
    text: str = ""
    tool: str = ""
    arguments: dict[str, JsonValue] = Field(default_factory=dict)


HELP = (
    "Type a message and press enter. Commands: /tools lists your tools, "
    "/call <tool> <json arguments> calls one, /end (or /stop) ends the conversation."
)


def parse(line: str) -> Typed:
    stripped = line.strip()
    if not stripped:
        return Typed(kind="invalid", text="say something, or /help")
    if not stripped.startswith("/"):
        return Typed(kind="say", text=stripped)
    command, _, rest = stripped.partition(" ")
    match command:
        case "/tools":
            return Typed(kind="tools")
        case "/end" | "/stop":
            return Typed(kind="end")
        case "/help":
            return Typed(kind="help", text=HELP)
        case "/call":
            tool, _, raw = rest.strip().partition(" ")
            if not tool:
                return Typed(kind="invalid", text="usage: /call <tool> <json arguments>")
            try:
                arguments: object = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError as error:
                return Typed(kind="invalid", text=f"arguments are not JSON: {error.msg}")
            if not isinstance(arguments, dict):
                return Typed(kind="invalid", text="arguments must be a JSON object")
            return Typed(kind="call", tool=tool, arguments=cast(dict[str, JsonValue], arguments))
        case _:
            return Typed(kind="invalid", text=f"unknown command {command}; /help lists them")


def show(turn: Turn) -> str:
    match turn:
        case Message(role=role, content=content):
            return f"{role:>8}: {content}"
        case ToolCall(side=side, name=name, arguments=arguments):
            return f"{side:>8}  -> {name}({json.dumps(arguments)})"
        case ToolResult(content=content, error=error):
            clipped = content if len(content) <= 600 else content[:600] + " ..."
            return f"{'error' if error else 'result':>8}  <- {clipped}"
