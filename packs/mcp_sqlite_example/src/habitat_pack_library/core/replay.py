"""A replayed customer: the next scripted move, as a pure function of the transcript.

A script is the customer's side of an imported conversation: lines they say and calls they
make on their own side. The position in the script is the number of moves the customer has
already made in the transcript, so no cursor is kept anywhere.
"""

from dataclasses import dataclass

from habitat_core.domain import CounterpartReply, Message, ToolCall, ToolResult, Turn


@dataclass(frozen=True, slots=True)
class Say:
    """A line the customer says."""

    text: str


@dataclass(frozen=True, slots=True)
class Use:
    """A tool the customer calls on their own side before saying anything else."""

    call: ToolCall


Script = tuple[Say | Use, ...]


def customer_moves(transcript: tuple[Turn, ...]) -> tuple[Message | ToolCall, ...]:
    return tuple(
        turn
        for turn in transcript
        if (isinstance(turn, Message) and turn.role == "customer")
        or (isinstance(turn, ToolCall) and turn.side == "customer")
    )


def unanswered(transcript: tuple[Turn, ...]) -> tuple[ToolCall, ...]:
    answered = {turn.call_id for turn in transcript if isinstance(turn, ToolResult)}
    return tuple(
        turn
        for turn in transcript
        if isinstance(turn, ToolCall) and turn.side == "customer" and turn.id not in answered
    )


def reply(script: Script, transcript: tuple[Turn, ...]) -> CounterpartReply:
    """The scripted move after those already in the transcript; the last line ends it."""
    waiting = unanswered(transcript)
    if waiting:
        call = waiting[0]
        raise ValueError(f"the customer waits for the result of its call {call.id} ({call.name})")
    position = len(customer_moves(transcript))
    if position >= len(script):
        raise ValueError(f"the customer's script has ended after {len(script)} moves")
    move = script[position]
    if isinstance(move, Use):
        return CounterpartReply(calls=(move.call,))
    last = position == len(script) - 1
    return CounterpartReply(message=move.text, ends=last, reason="stop" if last else "")
