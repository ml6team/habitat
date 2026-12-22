"""Small τ-like episode records for the located turn's tests (design note 141 §1): a builder
that writes a transcript turn by turn, and the shop's tools as the grader holds them."""

import json
from dataclasses import dataclass, field

from pydantic import JsonValue

from habitat_core.domain import Message, TaskRef, ToolCall, ToolResult, Turn
from habitat_core.episodes import HAND_OVER, EpisodeRecord, Termination

GREETING = "Hi! How can I help you today?"
WRITES = frozenset(
    {"cancel_pending_order", "return_delivered_order_items", "modify_pending_order_address"}
)
TRANSFERS = frozenset({"transfer_to_human_agents"})
CANCEL = ToolCall(
    id="gold-0",
    name="cancel_pending_order",
    arguments={"order_id": "#W1", "reason": "no longer needed"},
)
RETURN = ToolCall(
    id="gold-0",
    name="return_delivered_order_items",
    arguments={"order_id": "#W1", "item_ids": ["i1", "i2"], "payment_method_id": "pm1"},
)
TRANSFER = ToolCall(
    id="gold-0", name="transfer_to_human_agents", arguments={"summary": "needs a person"}
)
ADDRESS = ToolCall(
    id="gold-0",
    name="modify_pending_order_address",
    arguments={"order_id": "#W1", "address1": "1 Elm Street", "city": "Houston"},
)
ORDER = json.dumps({"order_id": "#W1", "items": ["i1", "i2"], "payment_method_id": "pm1"})
READS = ("find_user_id_by_email", "get_order_details", "transfer_to_human_agents", HAND_OVER)
# Design note 143: what each seat of the Shop's team holds, as a team session's record says.
SEAT_TOOLS = {
    "gus": (*READS, "cancel_pending_order"),
    "jun": (*READS, "modify_pending_order_address"),
    "lena": (*READS, "return_delivered_order_items"),
}
# Design note 144 §10.1 (B144.36): an airline visit's expected flight change, its ids a
# reservation and a payment method the user's details name.
AIRLINE_WRITES = frozenset({"update_reservation_flights", "cancel_reservation", "book_reservation"})
UPDATE_FLIGHTS = ToolCall(
    id="gold-0",
    name="update_reservation_flights",
    arguments={
        "reservation_id": "ZFA04Y",
        "cabin": "economy",
        "flights": [{"flight_number": "HAT045", "date": "2024-05-22"}],
        "payment_method_id": "credit_card_4421",
    },
)


@dataclass
class Script:
    """A transcript written in order: the greeting first, then the turns each method adds."""

    turns: list[Turn] = field(default_factory=lambda: [Message(role="agent", content=GREETING)])
    seats: tuple[str, ...] = ()
    seat_tools: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    # How the visit ended: the customer's own message closes it unless a test says otherwise.
    termination: Termination = "customer_stop"

    def customer(self, text: str) -> "Script":
        self.turns.append(Message(role="customer", content=text))
        return self

    def reply(self, text: str) -> "Script":
        self.turns.append(Message(role="agent", content=text))
        return self

    def call(
        self, name: str, arguments: dict[str, JsonValue], result: str = "ok", error: bool = False
    ) -> "Script":
        call_id = f"a{len(self.turns)}"
        self.turns.append(ToolCall(id=call_id, name=name, arguments=arguments))
        self.turns.append(ToolResult(call_id=call_id, content=result, error=error))
        return self

    def hand_over(self, giver: str, taker: str) -> "Script":
        self.call(HAND_OVER, {"to": taker, "note": "the customer's request"}, "Handed over.")
        self.turns.append(
            Message(role="system", content=f"[Handover] {giver.title()} to {taker.title()}: ok")
        )
        return self

    def record(self) -> EpisodeRecord:
        return EpisodeRecord(
            session_id="s1",
            task=TaskRef(id="1", department="retail", split="train"),
            pack="tau",
            domain="retail",
            seed=0,
            counterpart="simulator",
            transcript=tuple(self.turns),
            calls=(),
            initial="d0",
            final="d0",
            termination=self.termination,
            seats=self.seats,
            seat_tools=self.seat_tools,
        )


def returned(items: tuple[str, ...], order: str = "#W1") -> dict[str, JsonValue]:
    return {"order_id": order, "item_ids": [*items], "payment_method_id": "pm1"}


def items(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in text.split(","))
