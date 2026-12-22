"""The visit API's values and guards (design note 034). Pure.

A visitor's message is checked here before it reaches the env runtime's human seat: the
token, the size, the pace and the count. Clocks are passed in, as wall-clock seconds.
"""

import hmac
from typing import Literal

from habitat_core.domain import Check, CustomerBrief, Turn, Value
from pydantic import Field

MAX_CHARS = 1000
MAX_MESSAGES = 30
MIN_GAP_SECONDS = 2.0
IDLE_TIMEOUT_SECONDS = 600.0
VISIT_HEADER = "X-Habitat-Visit"

VisitState = Literal["waiting", "seated", "ended"]


class VisitCard(Value):
    """A task a visitor may play: a train task, with the customer's brief when the pack has one."""

    department: str
    task_id: str
    brief: CustomerBrief | None = None


class VisitCards(Value):
    department: str
    cards: tuple[VisitCard, ...]


class VisitRequest(Value):
    department: str
    task_id: str


class VisitOpened(Value):
    visit: str
    token: str
    department: str
    task_id: str
    case: str | None = None


class VisitStatus(Value):
    visit: str
    department: str
    task_id: str
    state: VisitState
    case: str | None = None
    agent: str | None = None
    agent_name: str | None = None
    messages: int = 0
    outcome: str | None = None
    checks: tuple[Check, ...] = ()
    termination: str | None = None
    trajectory: str | None = None
    reason: str = ""


class VisitTurns(Value):
    turns: tuple[Turn, ...]
    after: int
    ended: bool
    termination: str | None = None


class VisitSay(Value):
    content: str = Field(min_length=1)


class VisitRefused(Value):
    detail: str


class VisitLedger(Value):
    """What the guards need to know about a visit's messages so far."""

    token: str
    messages: int = 0
    last_message: float | None = None
    opened: float


def token_problem(ledger: VisitLedger, given: str | None) -> str | None:
    if given is None or not hmac.compare_digest(given, ledger.token):
        return "this visit's token is required"
    return None


def message_problem(ledger: VisitLedger, content: str, now: float) -> str | None:
    """Why a message may not be passed on, or None (B034.2)."""
    if not content.strip():
        return "say something"
    if len(content) > MAX_CHARS:
        return f"a message holds at most {MAX_CHARS} characters"
    if ledger.messages >= MAX_MESSAGES:
        return f"a visit sends at most {MAX_MESSAGES} messages"
    if ledger.last_message is not None and now - ledger.last_message < MIN_GAP_SECONDS:
        return f"wait {MIN_GAP_SECONDS:g} seconds between messages"
    return None


def said(ledger: VisitLedger, now: float) -> VisitLedger:
    return ledger.model_copy(update={"messages": ledger.messages + 1, "last_message": now})


def idle_for(ledger: VisitLedger, now: float) -> float:
    return now - (ledger.last_message if ledger.last_message is not None else ledger.opened)
