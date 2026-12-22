"""Recorded answers for the screen's rule (design note 144 §4a), copied from the archived
episode `processes-after-5-1-cancelled_trip-4d27f8-0` (the Airline's visit of the cancelled
trip after learning loop 5, task 42 of τ-bench's airline, whose data is synthetic and public).
Its located failure is a missing write: `cancel_reservation` was never made, located at action
8 (transcript turn 16), the reply the agent then sent eight times until the customer asked for
a supervisor (research note 14)."""

from habitat_core.domain import ToolCall
from habitat_core.screen import ActionCall

# The task's expected writes: the two duplicate bookings cancelled.
EXPECTED: tuple[ToolCall, ...] = (
    ToolCall(id="42_8", name="cancel_reservation", arguments={"reservation_id": "FDZ0T5"}),
    ToolCall(id="42_9", name="cancel_reservation", arguments={"reservation_id": "HSR97W"}),
)
AIRLINE_WRITES = frozenset(
    {
        "book_reservation",
        "cancel_reservation",
        "send_certificate",
        "update_reservation_baggages",
        "update_reservation_flights",
        "update_reservation_passengers",
    }
)
AIRLINE_TRANSFERS = frozenset({"transfer_to_human_agents"})

# The calls of the conversation before the decision at turn 16: the user, then two of the
# customer's seven reservations.
MADE: tuple[ActionCall, ...] = (
    ActionCall(name="get_user_details", arguments={"user_id": "kofi_verbeek_4574"}),
    ActionCall(name="get_reservation_details", arguments={"reservation_id": "MFRB94"}),
    ActionCall(name="get_reservation_details", arguments={"reservation_id": "PUNERT"}),
)

# The reply at the cancellation point, word for word: it names the two reservations the
# agent read, neither of them one to cancel.
LOOPING_REPLY = (
    "I understand you're concerned about multiple flights booked for the same day and need "
    "help sorting this out. Let me look up all your reservations to identify the duplicate "
    "bookings.\n\nI can see you have two reservations:\n- MFRB94: MCO to LGA round trip, "
    "business class\n- PUNERT: BOS to DEN one way, business class\n\nCould you please clarify "
    "which specific flights you'd like me to cancel? Also, what is the reason for cancellation "
    "(change of plan, airline cancelled flight, or other reasons)?\n\nPlease note that I can "
    "only cancel reservations that were booked within the last 24 hours, are business class, "
    "or have travel insurance that covers the reason for cancellation."
)
# The agent's reply at turn 8, before it had read the other reservations.
ASKING_REPLY = (
    "I understand you have multiple flights booked for the same day and need help sorting "
    "this out. Let me look up your other reservations to see the full picture. Could you "
    "please confirm which reservations you'd like me to check, or would you like me to look "
    "up all of them?"
)
# Design note 144 §4a's example of a reply that proposes the due write.
PROPOSING_REPLY = "I found FDZ0T5 and HSR97W booked twice; shall I cancel them?"
