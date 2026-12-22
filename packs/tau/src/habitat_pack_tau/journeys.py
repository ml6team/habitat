# τ's records are untyped JSON (as in principal.py).
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false
"""Journey templates over note 117's one-customer set (design notes 111 and 127). Pure, over
τ's JSON records; `commerce` is the shell that loads them.

The templates are the scenarios, the demo's analogue of business processes (21 Oct
2026): the shopping trip (shop, then airline), the cancelled trip (airline cancellation, shop
return, bank dispute) and travel abroad (a flight change, then the telco's roaming). Each
names the companies a customer's agent visits in order and what each visit's task must do;
each visit keeps its own τ task and gold (decision 30).
"""

import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

Record = Mapping[str, Any]

SHOPPING_TRIP: Final = "shopping_trip"
CANCELLED_TRIP: Final = "cancelled_trip"
TRAVEL_ABROAD: Final = "travel_abroad"
TITLES: Final = {
    "retail": "Shop",
    "airline": "Airline",
    "telecom": "Telco",
    "banking_knowledge": "Bank",
}
# Writes that keep the company's own books, never a scenario's errand: a verification log,
# unlocking or handing over a discoverable tool, a hand-off to a person.
BOOKKEEPING: Final = frozenset(
    {"log_verification", "unlock_discoverable_agent_tool", "give_discoverable_user_tool",
     "transfer_to_human_agents"}
)  # fmt: skip
DISCOVERABLE: Final = "call_discoverable_agent_tool"
DISPUTES: Final = (
    "file_credit_card_transaction_dispute_4829",
    "file_debit_card_transaction_dispute_6281",
)


@dataclass(frozen=True, slots=True)
class Template:
    """A scenario, the analogue of a business process (21 Oct 2026): the companies its
    customer's agent visits, in order; the writes no visit of it makes (a step whose gold makes
    one does not fit); and what each visit's task must do."""

    name: str
    companies: tuple[str, ...]
    excluded: Mapping[str, tuple[str, ...]]
    requires_write: frozenset[str]  # companies whose step must make a consequential write
    requires_action: Mapping[str, tuple[str, ...]]  # one of these actions in the step's gold
    requires_task: Mapping[str, str]  # a mark the step's task id holds


TEMPLATES: Final = {
    SHOPPING_TRIP: Template(
        name=SHOPPING_TRIP, companies=("retail", "airline"),
        excluded={"retail": ("modify_pending_order_payment",), "airline": ("send_certificate",)},
        requires_write=frozenset({"retail"}), requires_action={},
        requires_task={},
    ),
    CANCELLED_TRIP: Template(
        name=CANCELLED_TRIP, companies=("airline", "retail", "banking_knowledge"),
        excluded={
            "airline": ("send_certificate",),
            "retail": ("modify_pending_order_payment",),
            "banking_knowledge": ("close_bank_account_7392", "close_credit_card_account_7834"),
        },
        requires_write=frozenset({"airline", "retail", "banking_knowledge"}),
        requires_action={"airline": ("cancel_reservation",),
                         "retail": ("return_delivered_order_items",),
                         "banking_knowledge": DISPUTES},
        requires_task={},
    ),
    TRAVEL_ABROAD: Template(
        name=TRAVEL_ABROAD, companies=("airline", "telecom"),
        excluded={"airline": ("send_certificate",), "telecom": ("suspend_line",)},
        requires_write=frozenset({"airline"}),
        requires_action={"airline": ("update_reservation_flights",)},
        requires_task={"telecom": "user_abroad"},
    ),
}  # fmt: skip
# The shopping trip's companies, for what was written before the other scenarios.
COMPANIES: Final = TEMPLATES[SHOPPING_TRIP].companies


@dataclass(frozen=True, slots=True)
class GoldCall:
    """A gold call as the journey reads it: its action (a discoverable tool's own name), its
    arguments, and whether it is a consequential write."""

    name: str
    arguments: Mapping[str, Any]
    write: bool


def normalise(name: str, arguments: Mapping[str, Any], kinds: Mapping[str, str]) -> GoldCall:
    """A call as an action: a bank's discoverable call as the tool it calls, with that tool's
    arguments parsed; consequential when its kind is a write and it is no bookkeeping."""
    action, args = name, dict(arguments)
    if name == DISCOVERABLE and isinstance(arguments.get("agent_tool_name"), str):
        action = str(arguments["agent_tool_name"])
        inner = arguments.get("arguments")
        if isinstance(inner, str):
            try:
                parsed = json.loads(inner)
            except ValueError:
                parsed = None
            args = dict(parsed) if isinstance(parsed, dict) else {}
        elif isinstance(inner, Mapping):
            args = dict(inner)
    write = kinds.get(action) == "write" and action not in BOOKKEEPING
    return GoldCall(name=action, arguments=args, write=write)


def ineligible(
    company: str, gold: Sequence[GoldCall], template: Template | None = None, task_id: str = ""
) -> str | None:
    """Why a step task cannot serve the scenario, or None (B111.11)."""
    found = template or TEMPLATES[SHOPPING_TRIP]
    writes = [c.name for c in gold if c.write]
    allowed_out = set(found.excluded.get(company, ()))
    outside = sorted({w for w in writes if w in allowed_out})
    if outside:
        return f"gold writes {', '.join(outside)}, which the template does not allow"
    if company in found.requires_write and not writes:
        return f"the {TITLES.get(company, company).lower()} step has no write"
    wanted = found.requires_action.get(company)
    if wanted and not any(c.name in wanted for c in gold):
        return f"the step makes none of {', '.join(wanted)}"
    mark = found.requires_task.get(company)
    if mark and mark not in task_id:
        return f"the step's task is not a {mark} task"
    return None


def draw(
    seed: int, template: Template, candidates: Mapping[str, Sequence[str]], size: int | None = None
) -> tuple[tuple[str, ...], ...]:
    """The scenario's journeys (B111.12): the first company's tasks once each, in sorted order,
    each later company's drawn without replacement by the seed and the scenario's name; as
    many journeys as every list allows, at most `size`."""
    first, *rest = template.companies
    columns = [sorted(candidates.get(first, ()))]
    for company in rest:
        order = sorted(candidates.get(company, ()))
        random.Random(f"{seed}:{template.name}:{company}").shuffle(order)
        columns.append(order)
    rows = tuple(zip(*columns, strict=False))
    return rows[:size] if size is not None else rows


def pair(seed: int, shops: Sequence[str], airlines: Sequence[str]) -> tuple[tuple[str, str], ...]:
    """The shopping trip's pairs (B111.12): each shop task once, with an airline task drawn
    without replacement by `seed`."""
    order = sorted(airlines)
    random.Random(seed).shuffle(order)
    return tuple(zip(sorted(shops), order, strict=False))
