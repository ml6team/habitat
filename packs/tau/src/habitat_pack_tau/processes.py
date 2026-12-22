"""τ's processes per domain and the rule that labels a task from its gold calls (note 044).

Pure: names and arguments of calls only, no τ import, so the grader's labels can be checked
without τ's data. The process of a task is that of its first gold call that defines one;
reads, `calculate` and procedural writes (banking's `log_verification`, the unlocking and
offering of discoverable tools) define none. No defining call is `inform`; a handoff first
is `transfer`. Telecom's gold is mostly the customer's own device fixes in no telling order,
so telecom takes the most specific stage present anywhere: MMS, then mobile data, then no
service, then a handoff.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Final

from habitat_core.domain import ToolCall, ToolSpec
from habitat_core.triage import INFORM, TRANSFER, Process

_INFORM = Process(label=INFORM, description="Answer a question or explain a policy; change nothing")
_TRANSFER = Process(label=TRANSFER, description="Hand the customer over to a human agent")

CATALOGUES: Final[Mapping[str, tuple[Process, ...]]] = {
    "retail": (
        Process(label="cancel_order", description="Cancel a pending order"),
        Process(label="modify_order_items", description="Change the items of a pending order"),
        Process(label="modify_order_address", description="Change a pending order's address"),
        Process(label="modify_order_payment", description="Change a pending order's payment"),
        Process(label="return_items", description="Return items of a delivered order"),
        Process(label="exchange_items", description="Exchange items of a delivered order"),
        Process(label="modify_user_address", description="Change the address on the account"),
        _TRANSFER,
        _INFORM,
    ),
    "airline": (
        Process(label="book_flight", description="Book a new reservation"),
        Process(label="cancel_reservation", description="Cancel a reservation"),
        Process(label="change_flights", description="Change the flights or cabin of a booking"),
        Process(label="change_baggage", description="Change the checked bags of a booking"),
        Process(label="change_passengers", description="Change the passengers of a booking"),
        Process(label="send_compensation", description="Compensate with a travel certificate"),
        _TRANSFER,
        _INFORM,
    ),
    "telecom": (
        Process(label="fix_mms", description="Get picture messages (MMS) working again"),
        Process(label="fix_mobile_data", description="Get mobile data working, at home or abroad"),
        Process(label="fix_no_service", description="Restore service: no signal or line suspended"),
        _TRANSFER,
        _INFORM,
    ),
    "banking_knowledge": (
        Process(label="apply_for_credit_card", description="Apply for a new credit card"),
        Process(label="refer_a_friend", description="Refer someone or share a referral link"),
        Process(label="submit_payment", description="Make a payment or a transfer"),
        Process(label="change_email", description="Change the email on the account"),
        Process(label="cash_back_dispute", description="Dispute missing cash back or rewards"),
        Process(label="credit_card_dispute", description="Dispute a credit card transaction"),
        Process(label="replace_credit_card", description="Replace a lost or damaged credit card"),
        Process(label="close_credit_card", description="Close a credit card account"),
        Process(label="credit_limit_increase", description="Ask for a higher credit limit"),
        Process(label="bank_account", description="Open, close or move money between accounts"),
        Process(label="account_credit", description="Credit a checking account for a fee or error"),
        Process(label="savings_interest", description="Fix missing or wrong savings interest"),
        Process(label="debit_card", description="Freeze, unfreeze, replace or reset a debit card"),
        Process(label="debit_card_dispute", description="Dispute a debit card transaction"),
        _TRANSFER,
        _INFORM,
    ),
}

_HANDOFFS: Final = frozenset(
    {
        "transfer_to_human_agents",
        "request_human_agent_transfer",
        "initial_transfer_to_human_agent",
        "emergency_credit_bureau_incident_transfer",
    }
)

DEFINING: Final[Mapping[str, Mapping[str, str]]] = {
    "retail": {
        "cancel_pending_order": "cancel_order",
        "modify_pending_order_items": "modify_order_items",
        "modify_pending_order_address": "modify_order_address",
        "modify_pending_order_payment": "modify_order_payment",
        "return_delivered_order_items": "return_items",
        "exchange_delivered_order_items": "exchange_items",
        "modify_user_address": "modify_user_address",
    },
    "airline": {
        "book_reservation": "book_flight",
        "cancel_reservation": "cancel_reservation",
        "update_reservation_flights": "change_flights",
        "update_reservation_baggages": "change_baggage",
        "update_reservation_passengers": "change_passengers",
        "send_certificate": "send_compensation",
    },
    "banking_knowledge": {
        "apply_for_credit_card": "apply_for_credit_card",
        "submit_referral": "refer_a_friend",
        "get_referral_link": "refer_a_friend",
        "submit_transaction": "submit_payment",
        "change_user_email": "change_email",
        "submit_cash_back_dispute": "cash_back_dispute",
        "update_transaction_rewards": "cash_back_dispute",
        "file_credit_card_transaction_dispute": "credit_card_dispute",
        "order_replacement_credit_card": "replace_credit_card",
        "close_credit_card_account": "close_credit_card",
        "log_credit_card_closure_reason": "close_credit_card",
        "apply_credit_card_account_flag": "close_credit_card",
        "apply_statement_credit": "close_credit_card",
        "pay_credit_card_from_checking": "close_credit_card",
        "submit_credit_limit_increase_request": "credit_limit_increase",
        "approve_credit_limit_increase": "credit_limit_increase",
        "deny_credit_limit_increase": "credit_limit_increase",
        "open_bank_account": "bank_account",
        "close_bank_account": "bank_account",
        "deposit_check": "bank_account",
        "transfer_funds_between_bank_accounts": "bank_account",
        "apply_checking_account_credit": "account_credit",
        "apply_savings_account_credit": "savings_interest",
        "submit_interest_discrepancy_report": "savings_interest",
        "freeze_debit_card": "debit_card",
        "unfreeze_debit_card": "debit_card",
        "close_debit_card": "debit_card",
        "order_debit_card": "debit_card",
        "activate_debit_card": "debit_card",
        "reset_debit_card_pin": "debit_card",
        "clear_debit_card_fraud_alert": "debit_card",
        "request_temporary_debit_card_limit_increase": "debit_card",
        "file_debit_card_transaction_dispute": "debit_card_dispute",
    },
}

# Telecom's stages, most specific first (the order the rule checks them in).
TELECOM_STAGES: Final[tuple[tuple[str, frozenset[str]], ...]] = (
    ("fix_mms", frozenset({"grant_app_permission", "toggle_wifi_calling", "set_apn_settings"})),
    (
        "fix_mobile_data",
        frozenset(
            {
                "toggle_data",
                "toggle_data_saver_mode",
                "toggle_roaming",
                "enable_roaming",
                "disable_roaming",
                "refuel_data",
                "set_network_mode_preference",
                "connect_vpn",
                "disconnect_vpn",
            }
        ),
    ),
    (
        "fix_no_service",
        frozenset(
            {
                "toggle_airplane_mode",
                "reseat_sim_card",
                "reset_apn_settings",
                "reboot_device",
                "toggle_wifi",
                "send_payment_request",
                "make_payment",
                "resume_line",
                "suspend_line",
            }
        ),
    ),
)

# Discoverable tools carry their real name in an argument, with a numeric suffix.
_DISCOVERABLE: Final = frozenset({"call_discoverable_agent_tool", "call_discoverable_user_tool"})
_NAME_ARGUMENTS: Final = ("agent_tool_name", "discoverable_tool_name", "user_tool_name")
_SUFFIX: Final = re.compile(r"_\d+$")


def processes(domain: str) -> tuple[Process, ...]:
    found = CATALOGUES.get(domain)
    if found is None:
        raise ValueError(f"unknown τ domain {domain!r}")
    return found


def tool_name(call: ToolCall) -> str:
    """The name a call acts under: a discoverable tool's own name, without its suffix."""
    if call.name not in _DISCOVERABLE:
        return call.name
    named = next((call.arguments.get(k) for k in _NAME_ARGUMENTS if call.arguments.get(k)), None)
    return _SUFFIX.sub("", str(named)) if named else call.name


def _telecom(names: tuple[str, ...]) -> str:
    present = frozenset(names)
    stage = next((label for label, tools in TELECOM_STAGES if tools & present), None)
    if stage is not None:
        return stage
    return TRANSFER if present & _HANDOFFS else INFORM


def process_of(domain: str, gold: tuple[ToolCall, ...]) -> str:
    """The task's process, from its gold calls in order (design note 044)."""
    processes(domain)
    names = tuple(tool_name(call) for call in gold)
    if domain == "telecom":
        return _telecom(names)
    defining = DEFINING[domain]
    for name in names:
        if name in _HANDOFFS:
            return TRANSFER
        if name in defining:
            return defining[name]
    return INFORM


# --- What an agent can and cannot do (design note 143, B143.3) -------------------------------

ABILITIES_HEADING: Final = "## What you can and cannot do"
# The reads every agent of a domain holds, in words: verifying and looking up.
READS: Final[Mapping[str, str]] = {
    "retail": (
        "verify a customer; look up their account, orders and products; answer their "
        "questions about them"
    ),
    "airline": (
        "verify a customer; look up their profile, reservations and flights; answer their "
        "questions about them"
    ),
    "telecom": (
        "identify a customer; look up their account, lines, plans and bills; answer their "
        "questions about them"
    ),
    "banking_knowledge": (
        "verify a customer; look up their accounts and transactions; search the knowledge base "
        "and answer from it"
    ),
}
# Telecom's processes are defined by the customer's own fixes; its agent's writes, in words.
TELECOM_WRITES: Final[tuple[tuple[str, frozenset[str]], ...]] = (
    ("guide the customer through checks and fixes on their own phone", frozenset()),
    ("turn data roaming on or off for a line", frozenset({"enable_roaming", "disable_roaming"})),
    ("add data to a line that ran out", frozenset({"refuel_data"})),
    ("send a payment request for an overdue bill", frozenset({"send_payment_request"})),
    ("suspend a line or lift its suspension", frozenset({"suspend_line", "resume_line"})),
)
# The bank acts through tools its knowledge base names, called through this one.
DISCOVERABLE_CALL: Final = "call_discoverable_agent_tool"
HAND_OVER_TOOL: Final = "hand_over"
_ORDER_CHANGES: Final = frozenset(
    {"modify_order_items", "modify_order_address", "modify_order_payment"}
)
# Each store's limits as τ's own policy states them, and the processes each concerns (none:
# every agent of the store). A seat reads its own processes' limits only (B143.4).
LIMITS: Final[Mapping[str, tuple[tuple[str, frozenset[str]], ...]]] = {
    "retail": (
        ("help anyone but the customer you verified in this conversation", frozenset()),
        (
            "make any change before listing its details and getting the customer's explicit yes",
            frozenset(),
        ),
        (
            'cancel an order that is not pending, or for a reason other than "no longer needed" '
            'or "ordered by mistake"',
            frozenset({"cancel_order"}),
        ),
        ("change an order that is not pending", _ORDER_CHANGES),
        (
            "change a pending order's items more than once, so collect every item first",
            frozenset({"modify_order_items"}),
        ),
        (
            "change or exchange an item for one of a different product type",
            frozenset({"modify_order_items", "exchange_items"}),
        ),
        (
            "use a gift card that cannot cover the amount, or more than one payment method",
            frozenset({"modify_order_payment", "modify_order_items", "exchange_items"}),
        ),
        (
            "return or exchange items of an order that is not delivered",
            frozenset({"return_items", "exchange_items"}),
        ),
        (
            "refund a return to anything but the original payment method or an existing gift card",
            frozenset({"return_items"}),
        ),
        (
            "exchange a delivered order's items more than once, so collect every item first",
            frozenset({"exchange_items"}),
        ),
    ),
    "airline": (
        (
            "make any change before listing its details and getting the customer's explicit yes",
            frozenset(),
        ),
        (
            "book with a payment method that is not in the customer's profile, or with more than "
            "one travel certificate, one credit card or three gift cards",
            frozenset({"book_flight"}),
        ),
        ("change the flights of a basic economy reservation", frozenset({"change_flights"})),
        ("change a reservation's origin, destination or trip type", frozenset({"change_flights"})),
        (
            "change the cabin once any flight of the reservation has been flown",
            frozenset({"change_flights"}),
        ),
        (
            "remove checked bags, or add travel insurance after booking",
            frozenset({"change_baggage"}),
        ),
        ("change the number of passengers", frozenset({"change_passengers"})),
        (
            "cancel a reservation unless it was booked in the last 24 hours, the airline "
            "cancelled the flight, it is in business class, or its insurance covers the reason",
            frozenset({"cancel_reservation"}),
        ),
        (
            "cancel a reservation any flight of which has been flown: transfer it to a person",
            frozenset({"cancel_reservation"}),
        ),
        (
            "offer compensation the customer did not ask for, or compensate a regular member "
            "without insurance flying (basic) economy",
            frozenset({"send_compensation"}),
        ),
    ),
    "telecom": (
        (
            "make a fix on the customer's phone yourself: the customer makes each fix there",
            frozenset(),
        ),
        (
            "lift a line's suspension while a bill is overdue or after the line's contract end "
            "date",
            frozenset({"fix_no_service"}),
        ),
        (
            "send a payment request for a bill that is not overdue, or while another awaits "
            "payment",
            frozenset({"fix_no_service"}),
        ),
        ("add more than 2 GB of data to a line", frozenset({"fix_mobile_data"})),
        ("transfer the customer before trying your best to resolve the issue", frozenset()),
    ),
    "banking_knowledge": (
        (
            "look up or change an account before verifying the customer with two of their date "
            "of birth, email, phone number and address",
            frozenset(),
        ),
        ("use a tool, a procedure or a policy the knowledge base does not name", frozenset()),
        ("unlock or give a tool you do not plan to use", frozenset()),
        ("ask for documents or receipts the knowledge base does not ask for", frozenset()),
        ("transfer the customer to a person without asking them first", frozenset()),
    ),
}
COLLEAGUE_RULE: Final = (
    "For what a colleague does, verify the customer if you can, say what they need in your "
    "note, and hand over; do not collect the change's details, and do not tell the customer "
    "you are transferring them."
)


def _words(process: Process) -> str:
    """A process's description as a clause: "cancel a pending order"."""
    return process.description[0].lower() + process.description[1:]


def _holds(domain: str, process: str, tools: frozenset[str]) -> bool:
    """Whether an agent holding `tools` can carry out `process`: one of its defining tools,
    or, at the bank, the call of the knowledge base's tools."""
    defining = [tool for tool, label in DEFINING.get(domain, {}).items() if label == process]
    if any(tool in tools for tool in defining):
        return True
    return domain == "banking_knowledge" and bool(defining) and DISCOVERABLE_CALL in tools


def _can(domain: str, tools: frozenset[str]) -> list[str]:
    found = [READS[domain]]
    if domain == "telecom":
        found += [words for words, needs in TELECOM_WRITES if not needs or needs & tools]
    else:
        found += [
            _words(p)
            for p in processes(domain)
            if p.label not in (INFORM, TRANSFER) and _holds(domain, p.label, tools)
        ]
    if HAND_OVER_TOOL in tools:
        found.append("hand the conversation to a colleague who owns the request")
    if tools & _HANDOFFS:
        found.append("transfer the conversation to a person when the policy says so")
    return found


def _listed(clauses: Sequence[str]) -> str:
    return clauses[0] if len(clauses) == 1 else f"{', '.join(clauses[:-1])} or {clauses[-1]}"


def abilities(
    domain: str,
    tools: Sequence[str],
    owned: Sequence[str] | None = None,
    colleagues: Mapping[str, Sequence[str]] | None = None,
) -> str:
    """B143.3: the section "What you can and cannot do", in words. "You can" names what the
    tools held do (the store's reads, each process whose defining tool is held, a hand-over,
    the transfer to a person); "You cannot" names, for a seat of a team (`colleagues`, each
    colleague's processes), each colleague's processes with the colleague who does them, then
    the store's limits on the processes the agent owns (`owned`; every process when none)."""
    held = frozenset(tools)
    mine = frozenset(owned) if owned is not None else frozenset(p.label for p in processes(domain))
    cannot: list[str] = []
    for colleague, theirs in (colleagues or {}).items():
        clauses = [
            _words(p)
            for p in processes(domain)
            if p.label in theirs and p.label not in mine and p.label not in (INFORM, TRANSFER)
        ]
        if clauses:
            cannot.append(f"{_listed(clauses)} ({colleague.title()} does)")
    cannot += [words for words, about in LIMITS.get(domain, ()) if not about or about & mine]
    lines = [
        ABILITIES_HEADING,
        "",
        f"You can: {'; '.join(_can(domain, held))}.",
        "",
        f"You cannot: {'; '.join(cannot)}.",
    ]
    if colleagues:
        lines += ["", COLLEAGUE_RULE]
    return "\n".join(lines) + "\n"


# --- A team's roles (design notes 133 and 143) -------------------------------------------------

# The policy sections (its `## ` headings) every role of a team reads besides the preamble,
# and each process's own. A process with none is covered by the preamble and the shared part
# (retail's `inform` and `transfer`); `modify_user_address` has a section Habitat adds.
SHARED_SECTIONS: Final[Mapping[str, tuple[str, ...]]] = {
    "retail": ("Domain basic", "Generic action rules"),
}
SECTIONS: Final[Mapping[str, Mapping[str, tuple[str, ...]]]] = {
    "retail": {
        "cancel_order": ("Cancel pending order",),
        "modify_order_items": ("Modify pending order",),
        "modify_order_address": ("Modify pending order",),
        "modify_order_payment": ("Modify pending order",),
        "modify_user_address": (),
        "return_items": ("Return delivered order",),
        "exchange_items": ("Exchange delivered order",),
    },
}
# B143.4: a shared section's paragraphs by what they begin with, and the processes each is a
# rule of; a seat keeps a paragraph when it owns one of them. Paragraphs not named stay.
SHARED_RULES: Final[Mapping[str, tuple[tuple[str, frozenset[str]], ...]]] = {
    "retail": (
        (
            "Generally, you can only take action on pending or delivered orders.",
            frozenset({"cancel_order", "return_items", "exchange_items", *_ORDER_CHANGES}),
        ),
        (
            "Exchange or modify order tools can only be called once per order.",
            frozenset({"exchange_items", *_ORDER_CHANGES}),
        ),
    ),
}
# Decision 15: what follows a shared rule for a seat owning a process the rule does not limit.
QUALIFIED: Final[Mapping[str, tuple[tuple[str, str, str], ...]]] = {
    "retail": (
        (
            "modify_user_address",
            "Generally, you can only take action on pending or delivered orders.",
            "This does not limit the account's default address, which can be changed at any time.",
        ),
    ),
}
# Decision 15: a section Habitat adds for a process τ's policy covers only in its preamble.
ADDED_SECTIONS: Final[Mapping[str, Mapping[str, str]]] = {
    "retail": {
        "modify_user_address": (
            "## Modify the account's default address\n\n"
            "The account's default address can be changed at any time, whatever the state of "
            "the customer's orders; changing it does not change any order's address. When the "
            "customer also wants a pending order's address changed, change that order on its "
            "own with modify_pending_order_address. List the new address and get the "
            "customer's explicit yes before each call.\n"
        ),
    },
}
# B143.4: the preamble's list of what the whole store does, which a seat does not read.
_CAPABILITIES: Final = re.compile(
    r"(?m)^As an? [^\n]*, you can help users:\n(?:[ \t]*\n)*(?:- .*\n)+\n?"
)
_ACTIONS: Final = re.compile(
    r" \((?:cancel|modify|return|exchange)(?:, (?:cancel|modify|return|exchange))*\)"
)


def _sections(policy: str) -> tuple[str, list[tuple[str, str]]]:
    """The preamble before the first `## ` heading, then each such section by its title."""
    parts = re.split(r"(?m)^## ", policy)
    sections: list[tuple[str, str]] = []
    for part in parts[1:]:
        title = part.split("\n", 1)[0].strip()
        sections.append((title, "## " + part))
    return parts[0], sections


def store_policy(domain: str, policy: str, tools: Sequence[str]) -> str:
    """B143.3: a store's single agent reads its domain's whole policy with the section "What
    you can and cannot do" after the preamble."""
    preamble, sections = _sections(policy)
    rest = "".join(text for _, text in sections)
    return f"{preamble.rstrip()}\n\n{abilities(domain, tools)}\n{rest}"


def _shared(domain: str, text: str, owned: frozenset[str]) -> str:
    """A shared section as a seat reads it: the rules of processes it owns (B143.4), each
    followed by its qualification for the seat (decision 15); empty when no rule is left."""
    title, _, body = text.partition("\n")
    rules = SHARED_RULES.get(domain, ())
    kept: list[str] = []
    named = 0
    for paragraph in (p.strip() for p in re.split(r"\n\s*\n", body)):
        if not paragraph:
            continue
        about = next((a for start, a in rules if paragraph.startswith(start)), None)
        if about is not None:
            named += 1
            if not about & owned:
                continue
        for process, start, sentence in QUALIFIED.get(domain, ()):
            if process in owned and paragraph.startswith(start):
                paragraph = f"{paragraph}\n\n{sentence}"
        kept.append(paragraph)
    if named and not kept:
        return ""
    return "\n\n".join([title, *kept])


def role_policy(
    domain: str,
    policy: str,
    owned: Sequence[str],
    tools: Sequence[str] = (),
    colleagues: Mapping[str, Sequence[str]] | None = None,
) -> str:
    """The policy a seat of a team reads (B133.1, B143.4): the preamble without the store's
    list of capabilities, the section "What you can and cannot do" (B143.3, from the seat's
    `tools` and its `colleagues`' processes), the shared sections with the rules of the seat's
    processes only, the sections of the processes it owns in the policy's own order, and the
    sections Habitat adds for them. A domain without a mapping reads it all."""
    if domain not in SECTIONS:
        return policy
    mine = frozenset(owned)
    shared = set(SHARED_SECTIONS.get(domain, ()))
    wanted = {title for process in owned for title in SECTIONS[domain].get(process, ())}
    preamble, sections = _sections(policy)
    preamble = _ACTIONS.sub("", _CAPABILITIES.sub("", preamble))
    kept: list[str] = []
    for title, text in sections:
        if title in shared:
            found = _shared(domain, text.rstrip(), mine)
            if found:
                kept.append(found)
        elif title in wanted:
            kept.append(text.rstrip())
    added = [
        text.rstrip() for process, text in ADDED_SECTIONS.get(domain, {}).items() if process in mine
    ]
    told = abilities(domain, tools, owned, colleagues or {}).rstrip()
    return "\n\n".join([preamble.rstrip(), told, *kept, *added]) + "\n"


def role_tools(domain: str, tools: Sequence[ToolSpec], owned: Sequence[str]) -> tuple[str, ...]:
    """The agent-side tools a role holds (B133.1, B143.6): every read, the defining calls of
    the processes it owns, and the handoff tools, which every seat holds (note 143, decision
    14)."""
    defining = DEFINING.get(domain, {})
    names: list[str] = []
    for tool in tools:
        if tool.side != "agent":
            continue
        if tool.name in _HANDOFFS:
            keep = True
        elif tool.name in defining:
            keep = defining[tool.name] in owned
        else:
            keep = tool.kind == "read"
        if keep:
            names.append(tool.name)
    return tuple(names)
