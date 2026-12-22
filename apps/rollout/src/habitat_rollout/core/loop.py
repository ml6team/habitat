"""The agent loop as a pure state machine (design notes 015 and 041).

Each model step yields a `Proposal`; `next_action` decides what the shell does with it:
call tools, say something to the customer, show the model an observation, or stop.
The loop guard, the step budget, the unknown-tool rule and the middlewares that hold back
a reply (`lookup_first`, `follow_plan`, `retry_before_reply`, `end_checklist`) live here, as
settings of the harness profile (`settings_of`).
"""

from collections.abc import Sequence
from typing import Annotated, Literal

from habitat_core.canonical import canonical_json
from habitat_core.domain import Message, ToolCall, ToolResult, Turn, Value
from habitat_core.episodes import HAND_OVER, Termination
from habitat_core.harness import HarnessSettings
from habitat_core.weakness import opening_length
from pydantic import Field, JsonValue

RETRY_NOTE = (
    "Your last tool call returned an error. Read the error, fix the arguments and call the "
    "tool again, or use another tool, before you reply to the customer."
)
LOOKUP_NOTE = (
    "You have not called any tool yet. Before you reply, look up the customer and the facts "
    "you need with the tools, then answer from what they return."
)
# `lookup_first` holds back at most this many replies in an episode (note 041, B041.17).
LOOKUP_HOLDS = 3


def lookup_note(tools: tuple[str, ...]) -> str:
    """`lookup_first`'s note, naming the session's lookup tools when it knows them."""
    if not tools:
        return LOOKUP_NOTE
    return (
        f"You have not called any tool yet. Call {', '.join(tools)} now with what the customer "
        "has already told you; do not ask them for it again."
    )


def plan_note(plan: tuple[str, ...]) -> str:
    """The planner's plan as the agent reads it (note 041, B041.18)."""
    return "Your plan: " + " ".join(f"{i}. {name}" for i, name in enumerate(plan, start=1))


def follow_note(name: str) -> str:
    return (
        f"Your plan calls {name} next and you have not called it yet. Call {name} now with "
        "what you know, before you reply to the customer."
    )


CHECKLIST_NOTE = (
    "Before you close: re-read the policy's steps for this request and check that each one "
    "is done (the customer identified, the facts looked up, the change confirmed and made "
    "with the right arguments). If something is missing, do it now; otherwise send your "
    "closing message."
)
# Phrases that mark a reply as closing the conversation; matched case-insensitively.
CLOSING_PHRASES = (
    "anything else",
    "have a great day",
    "have a nice day",
    "goodbye",
    "good bye",
    "glad i could help",
    "happy to help",
    "take care",
)


class ProposedCall(Value):
    name: str
    arguments: dict[str, JsonValue] = Field(default_factory=dict)


class Proposal(Value):
    """What the model proposed in one step: a reply, tool calls, or both."""

    reply: str = ""
    calls: tuple[ProposedCall, ...] = ()
    # Design note 130 §4: the model refused the prompt as longer than its context window.
    overflow: bool = False


class LoopSettings(Value):
    max_steps: int = Field(default=40, ge=1)
    repeat_limit: int = Field(default=3, ge=2)
    # Middlewares of the harness profile (note 041); the defaults are Phase 1's loop.
    loop_guard: bool = True
    retry_before_reply: bool = False
    end_checklist: bool = False
    lookup_first: bool = False
    follow_plan: bool = False
    # The session's lookup tools (those that do not write), named by `lookup_first`'s note.
    lookup_tools: tuple[str, ...] = ()


class LoopState(Value):
    steps: int = 0
    tool_calls: int = 0
    last_call: str | None = None
    repeats: int = 0
    rejected: int = 0
    # Design note 124 §2: steps with neither a reply nor a call.
    empty: int = 0
    # What the middlewares remember: the last tool batch failed, its reminder was shown,
    # the closing checklist was shown (once per episode).
    tool_error: bool = False
    reminded: bool = False
    checklist_done: bool = False
    # How many replies `lookup_first` has held back (at most LOOKUP_HOLDS per episode).
    lookup_holds: int = 0
    # The planner's plan, the tools called so far, and the planned steps already held once.
    plan: tuple[str, ...] = ()
    called: tuple[str, ...] = ()
    plan_held: tuple[str, ...] = ()


class CallTools(Value):
    kind: Literal["call"] = "call"
    calls: tuple[ProposedCall, ...]
    rejected: tuple[str, ...] = ()


class Say(Value):
    kind: Literal["say"] = "say"
    content: str


class Observe(Value):
    kind: Literal["observe"] = "observe"
    note: str


class Stop(Value):
    kind: Literal["stop"] = "stop"
    reason: Termination


Action = Annotated[CallTools | Say | Observe | Stop, Field(discriminator="kind")]

EMPTY_STEP = "Reply to the customer, or call a tool. Do not answer with nothing."


def settings_of(settings: HarnessSettings) -> LoopSettings:
    """The loop a harness profile asks for (note 041)."""
    return LoopSettings(
        max_steps=settings.max_steps,
        repeat_limit=settings.repeat_limit,
        loop_guard="loop_guard" in settings.middleware,
        retry_before_reply="retry_before_reply" in settings.middleware,
        end_checklist="end_checklist" in settings.middleware,
        lookup_first="lookup_first" in settings.middleware,
        follow_plan="follow_plan" in settings.middleware,
    )


def with_plan(state: LoopState, plan: tuple[str, ...]) -> LoopState:
    return state.model_copy(update={"plan": plan})


def next_planned(state: LoopState) -> str | None:
    """The first planned tool not called yet, if any."""
    return next((name for name in state.plan if name not in state.called), None)


def is_closing(reply: str) -> bool:
    text = reply.lower()
    return any(phrase in text for phrase in CLOSING_PHRASES)


def after_results(state: LoopState, failed: bool, withheld: int = 0) -> LoopState:
    """The state after a tool batch ran: whether any call failed, and calls that were
    withheld (vetoed) not counted as sent. Every new batch may earn a new reminder."""
    return state.model_copy(
        update={
            "tool_error": failed,
            "reminded": False,
            "tool_calls": max(0, state.tool_calls - withheld),
        }
    )


def signature(call: ProposedCall) -> str:
    return canonical_json({"name": call.name, "arguments": call.arguments})


def repeated_note(call: ProposedCall) -> str:
    return (
        f"You already called {call.name} with these arguments and have its result above. "
        "Use that result: do not call it again."
    )


def unknown_note(names: tuple[str, ...]) -> str:
    return f"Error: no tool named {', '.join(names)} in this session. Use only the listed tools."


def seat_start(turns: Sequence[Turn]) -> int:
    """Where the seated role's own loop began in a recorded conversation: after the opening's
    greeting, or after the last successful handover that seated it (design note 133)."""
    start = opening_length(turns)
    handing: set[str] = set()
    for index, turn in enumerate(turns):
        if isinstance(turn, ToolCall) and turn.side == "agent":
            handing = {turn.id} if turn.name == HAND_OVER else handing - {turn.id}
        elif isinstance(turn, ToolResult) and turn.call_id in handing:
            handing = set()
            if not turn.error:
                start = max(start, index + 1)
    return start


def seeded_state(turns: Sequence[Turn]) -> LoopState:
    """Design note 141 §2: the loop's state at the end of a recorded prefix, as far as the
    record shows it, for one decision asked again: the seated role's steps and calls, the
    tools it called, the loop guard's last call and repeats, whether its last tool batch
    failed and whether it replied since (then a reminder had its turn), and whether it already
    wrote a closing reply (then the checklist had its turn). What only the episode's own notes
    held (`lookup_first`'s and `follow_plan`'s holds, the planner's plan) starts empty."""
    state = LoopState()
    customer_calls = {t.id for t in turns if isinstance(t, ToolCall) and t.side == "customer"}
    batch = False
    for turn in turns[seat_start(turns) :]:
        match turn:
            case ToolCall(side="agent", name=name, arguments=arguments):
                called = state.called if name in state.called else (*state.called, name)
                update: dict[str, object] = {"tool_calls": state.tool_calls + 1, "called": called}
                if not batch:
                    first = signature(ProposedCall(name=name, arguments=arguments))
                    repeats = state.repeats + 1 if first == state.last_call else 1
                    update |= {
                        "steps": state.steps + 1,
                        "last_call": first,
                        "repeats": repeats,
                        "tool_error": False,
                        "reminded": False,
                    }
                state = state.model_copy(update=update)
                batch = True
            case ToolResult(call_id=call_id, error=True) if call_id not in customer_calls:
                state = state.model_copy(update={"tool_error": True})
            case Message(role="agent", content=content):
                state = state.model_copy(
                    update={
                        "steps": state.steps + 1,
                        "last_call": None,
                        "repeats": 0,
                        "reminded": state.reminded or state.tool_error,
                        "checklist_done": state.checklist_done or is_closing(content),
                    }
                )
                batch = False
            case Message():
                batch = False
            case _:
                pass
    return state


def next_action(
    state: LoopState, proposal: Proposal, tool_names: frozenset[str], settings: LoopSettings
) -> tuple[LoopState, Action]:
    if proposal.overflow:
        return state, Stop(reason="context_window")
    if state.steps >= settings.max_steps:
        return state, Stop(reason="max_steps")
    stepped = state.model_copy(update={"steps": state.steps + 1})
    if proposal.calls:
        known = tuple(c for c in proposal.calls if c.name in tool_names)
        rejected = tuple(c.name for c in proposal.calls if c.name not in tool_names)
        if not known:
            return (
                stepped.model_copy(update={"rejected": state.rejected + len(rejected)}),
                Observe(note=unknown_note(rejected)),
            )
        called = (*state.called, *(c.name for c in known if c.name not in state.called))
        if not settings.loop_guard:
            return (
                stepped.model_copy(
                    update={
                        "rejected": state.rejected + len(rejected),
                        "tool_calls": state.tool_calls + len(known),
                        "called": called,
                    }
                ),
                CallTools(calls=known, rejected=rejected),
            )
        first = signature(known[0])
        repeats = state.repeats + 1 if first == state.last_call else 1
        if repeats >= settings.repeat_limit:
            return stepped, Stop(reason="loop_guard")
        guarded = stepped.model_copy(
            update={
                "last_call": first,
                "repeats": repeats,
                "rejected": state.rejected + len(rejected),
            }
        )
        if 1 < repeats == settings.repeat_limit - 1:
            return guarded, Observe(note=repeated_note(known[0]))
        return (
            guarded.model_copy(
                update={"tool_calls": state.tool_calls + len(known), "called": called}
            ),
            CallTools(calls=known, rejected=rejected),
        )
    reset = stepped.model_copy(update={"last_call": None, "repeats": 0})
    reply = proposal.reply.strip()
    if not reply:
        return reset.model_copy(update={"empty": state.empty + 1}), Observe(note=EMPTY_STEP)
    if settings.lookup_first and state.tool_calls == 0 and state.lookup_holds < LOOKUP_HOLDS:
        # No tool called yet: hold the reply, at most LOOKUP_HOLDS times (note 041, B041.17).
        return (
            reset.model_copy(update={"lookup_holds": state.lookup_holds + 1}),
            Observe(note=lookup_note(settings.lookup_tools)),
        )
    planned = next_planned(state) if settings.follow_plan else None
    if planned is not None and planned not in state.plan_held:
        # The plan's next tool is not called yet: hold once per planned step (B041.19).
        return (
            reset.model_copy(update={"plan_held": (*state.plan_held, planned)}),
            Observe(note=follow_note(planned)),
        )
    if settings.retry_before_reply and state.tool_error and not state.reminded:
        return reset.model_copy(update={"reminded": True}), Observe(note=RETRY_NOTE)
    if settings.end_checklist and not state.checklist_done and is_closing(reply):
        return reset.model_copy(update={"checklist_done": True}), Observe(note=CHECKLIST_NOTE)
    return reset, Say(content=reply)
