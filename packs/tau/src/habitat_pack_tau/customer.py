# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""τ's own user simulator as a Habitat `Counterpart` (design note 012).

It rebuilds the simulator's state from the transcript on every call, so its reply is a
function of the transcript, the task and the model. Its model is the gateway's
`customer.<department>` role, passed in as a `ModelEndpoint`.
"""

import re
from typing import Final, Literal

from habitat_core.domain import CounterpartReply, Message, ModelEndpoint, Turn
from pydantic import JsonValue
from tau2.user.user_simulator import UserSimulator

from habitat_pack_tau.convert import from_tau_call, reply_usage, to_customer_history
from habitat_pack_tau.pack import TauEnvironment

Reason = Literal["", "stop", "transfer", "out_of_scope"]


def llm_args(model: ModelEndpoint) -> dict[str, JsonValue]:
    args: dict[str, JsonValue] = {"api_base": model.base_url, **model.params}
    if model.api_key:
        args["api_key"] = model.api_key
    return args


# Design note 130 §1: a marker as small simulators write it, the closing hashes optional,
# case and spacing ignored (`###STOP`, `### stop ###`, `###OUT_OF_SCOPE`).
WRITTEN: Final[tuple[tuple[re.Pattern[str], Reason], ...]] = (
    (re.compile(r"###\s*STOP\b\s*(?:###)?", re.IGNORECASE), "stop"),
    (re.compile(r"###\s*TRANSFER\b\s*(?:###)?", re.IGNORECASE), "transfer"),
    (re.compile(r"###\s*OUT[-_ ]OF[-_ ]SCOPE\b\s*(?:###)?", re.IGNORECASE), "out_of_scope"),
)


def end_reason(content: str) -> Reason:
    for pattern, reason in WRITTEN:
        if pattern.search(content):
            return reason
    return ""


def without_markers(content: str) -> str:
    """The message with every end marker removed."""
    for pattern, _ in WRITTEN:
        content = pattern.sub("", content)
    return content.strip()


# Design note 132 §1: a message closes the conversation when, without its markers, it asks
# nothing, agrees to nothing and is short. The words are those the first runs' customers
# agreed or asked with in the message they stopped in ("Yes, please go ahead").
CLOSING_WORDS: Final = 12
ASKING: Final = re.compile(
    r"\b(?:yes|yeah|please|go ahead|proceed|confirm|can you|could you|would you|i want|"
    r"i'd like|i would like|i need)\b",
    re.IGNORECASE,
)


def closing(content: str) -> bool:
    """Whether the message only closes the conversation: no question mark, no word that asks
    or agrees, and at most `CLOSING_WORDS` words once its markers are removed."""
    plain = without_markers(content)
    return "?" not in plain and ASKING.search(plain) is None and len(plain.split()) <= CLOSING_WORDS


def first_message(transcript: tuple[Turn, ...]) -> bool:
    """Whether the customer is about to speak for the first time: nothing it said yet."""
    return not any(isinstance(t, Message) and t.role == "customer" for t in transcript)


# Design note 127 §3: a journey's visit is played by the customer's personal agent, which may
# decide for its customer; the company sees only what it says.
AGENT_FRAMING: Final = (
    "You are the customer's personal AI agent, visiting this company for them as one errand of "
    "several. Speak for the customer in the first person, as they would. You may decide for them "
    "within the instructions below; you need no one's approval."
)
# Design note 127 §4: asked after the conversation ended, so the company never sees it.
NOTE_REQUEST: Final = (
    "[Handover] The conversation with the company has ended. Write a short note for your later "
    "errands: what was done, the ids, amounts and dates you were given, and what is still open. "
    "Plain text, at most five lines."
)


# Design note 132 §2: τ's text guidelines name no channel, and the simulator wrote "over the
# phone"; the demo's companies talk to customers in their websites' chat.
# Design note 143 (B143.5): a colleague taking over in a team's chat is not τ's transfer, which
# the simulator's guidelines answer with `###TRANSFER###`; the channel line says so.
COLLEAGUES: Final = (
    "The company may pass your chat from one colleague to another; that is not a transfer to a "
    "human, so keep going with your requests."
)
CHANNEL: Final = (
    f"You are writing to the company in its website's chat. You are not on the phone. {COLLEAGUES}"
)
# Design note 130 §1: τ's voice guideline's clause, which its text guideline lacks, and the
# one thing the first runs' transcripts showed small simulators doing: stopping in the message
# that asks for something.
STAY: Final = (
    "Do not end the conversation prematurely. Agreeing to an action is not the same as the "
    "action being completed: if the agent offers to do something, wait for the agent to confirm "
    "it is done before ending the conversation. Before ending, make sure every request in your "
    "instructions has been addressed. Never end the conversation in the same message in which "
    "you ask for something, answer a question or agree to an action."
)


def simulator_instructions(scenario: str, style: str | None, notes: str | None = None) -> str:
    """The user simulator's instructions: the channel (note 132 §2) and its line on colleagues
    (note 143, B143.5), τ's scenario and the stay clause (note 130 §1), then a variant's
    customer style after a blank line (note 122 §4); on a journey's visit (note 127), the
    agent's framing first and the handover notes so far last."""
    parts = [
        AGENT_FRAMING if notes is not None else "",
        CHANNEL,
        scenario,
        STAY,
        style.strip() if style else "",
        notes.strip() if notes else "",
    ]
    return "\n\n".join(p for p in parts if p)


class TauCustomer:
    kind: Literal["simulator"] = "simulator"

    def __init__(
        self,
        pack: TauEnvironment,
        task_id: str,
        model: ModelEndpoint,
        style: str | None = None,
        notes: str | None = None,
    ) -> None:
        task = pack.task(task_id)
        tools = pack.user_tools(task_id)
        self._simulator = UserSimulator(
            llm=model.model,
            instructions=simulator_instructions(str(task.user_scenario), style, notes),
            tools=tools or None,
            llm_args=llm_args(model),
        )
        # Design note 132 §1: whether this conversation already went on after a marker.
        self._deferred = False

    def respond(self, transcript: tuple[Turn, ...]) -> CounterpartReply:
        history = to_customer_history(transcript)
        if not history:
            raise ValueError("the customer answers a transcript that has at least one turn")
        state = self._simulator.get_init_state(message_history=history[:-1])
        reply, _ = self._simulator.generate_next_message(history[-1], state)  # type: ignore[arg-type]
        # Design note 093: the model call's tokens, cached ones included, ride on the reply.
        usage = reply_usage(reply.raw_data)
        if reply.tool_calls:
            return CounterpartReply(
                calls=tuple(from_tau_call(c) for c in reply.tool_calls), usage=usage
            )
        content = reply.content or ""
        reason = end_reason(content)
        if reason == "transfer":
            # B132.2: the agent's successful transfer ends the conversation before the customer
            # is asked (the env runtime), so a transfer the customer writes is only a stop.
            reason = "stop"
        if not reason:
            return CounterpartReply(message=content, usage=usage)
        if reason == "stop" and first_message(transcript):
            # B130.1: before the agent has answered anything, the customer cannot be done.
            return CounterpartReply(message=without_markers(content), deferred=True, usage=usage)
        if not closing(content) and not self._deferred:
            # B132.1: a marker in a message that asks or agrees is removed, once; the next
            # marker ends the conversation whatever comes with it.
            self._deferred = True
            return CounterpartReply(message=without_markers(content), deferred=True, usage=usage)
        return CounterpartReply(message=content, ends=True, reason=reason, usage=usage)

    def handover_note(self, transcript: tuple[Turn, ...]) -> CounterpartReply:
        """B127.3: the note for the journey's later visits, one more turn of the same simulator
        after the conversation ended; the marker of its ending is not part of the note."""
        asked = (*transcript, Message(role="agent", content=NOTE_REQUEST))
        reply = self.respond(asked)
        return reply.model_copy(
            update={
                "message": without_markers(reply.message or ""),
                "ends": True,
                "deferred": False,
            }
        )


def counterpart(
    pack: TauEnvironment,
    task_id: str,
    model: ModelEndpoint | None,
    style: str | None = None,
    notes: str | None = None,
) -> TauCustomer:
    if model is None:
        raise ValueError("τ's simulated customer needs a model endpoint for its role")
    return TauCustomer(pack, task_id, model, style, notes)
