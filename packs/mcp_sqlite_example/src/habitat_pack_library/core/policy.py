"""The front desk's rules: the policy text the agent reads, and the same rules as pure
functions the tools apply. A refusal is the reason as a string; `None` means allowed."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Final

LIBRARY: Final = "Linden Street Lending Library"
TODAY: Final = "2026-03-12"
MAX_RENEWALS: Final = 2
MAX_HOLDS: Final = 3
WAIVER_LIMIT_CENTS: Final = 500
LOAN_DAYS: Final = 21

_WEEKDAYS: Final = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS: Final = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Loan:
    loan_id: str
    member_id: str
    book_id: str
    due_on: str
    renewals: int
    returned_on: str | None


@dataclass(frozen=True, slots=True)
class Hold:
    hold_id: str
    member_id: str
    book_id: str
    placed_on: str
    status: str


@dataclass(frozen=True, slots=True)
class Fee:
    fee_id: str
    member_id: str
    amount_cents: int
    status: str
    waived_on: str | None


def spoken(day: str) -> str:
    """`2026-03-12` as `Thursday 12 March 2026`, independent of the locale."""
    d = date.fromisoformat(day)
    return f"{_WEEKDAYS[d.weekday()]} {d.day} {_MONTHS[d.month - 1]} {d.year}"


def euro(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d} euro"


def days_after(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def next_id(prefix: str, ids: Iterable[str]) -> str:
    """The next id in a sequence such as H0001, H0002: one more than the highest so far."""
    numbers = [
        int(i[len(prefix) :]) for i in ids if i.startswith(prefix) and i[len(prefix) :].isdigit()
    ]
    return f"{prefix}{max(numbers, default=0) + 1:04d}"


def matches(query: str, exact: Sequence[str], partial: Sequence[str]) -> bool:
    """The whole of an id or email address, or part of a name, title or author; any case."""
    wanted = query.strip().casefold()
    return bool(wanted) and (
        any(wanted == f.casefold() for f in exact) or any(wanted in f.casefold() for f in partial)
    )


# -- renewals ---------------------------------------------------------------------------------


def renewal_refusal(
    member_id: str, loan_id: str, loan: Loan | None, holds_on_book: Sequence[Hold]
) -> str | None:
    if loan is None:
        return f"there is no loan {loan_id}"
    if loan.member_id != member_id:
        return f"loan {loan_id} is not on member {member_id}'s account"
    if loan.returned_on is not None:
        return f"loan {loan_id} was returned on {loan.returned_on}"
    if loan.renewals >= MAX_RENEWALS:
        return f"loan {loan_id} has already been renewed twice, the most the policy allows"
    if any(h.status == "active" and h.member_id != member_id for h in holds_on_book):
        return (
            f"another member has an active hold on this book, so loan {loan_id} cannot be renewed"
        )
    return None


def renewed(loan: Loan, today: str) -> Loan:
    return replace(loan, renewals=loan.renewals + 1, due_on=days_after(today, LOAN_DAYS))


# -- holds ------------------------------------------------------------------------------------


def hold_refusal(member_id: str, book_id: str, member_holds: Sequence[Hold]) -> str | None:
    active = [h for h in member_holds if h.status == "active"]
    if any(h.book_id == book_id for h in active):
        return f"member {member_id} already has an active hold on {book_id}"
    if len(active) >= MAX_HOLDS:
        return f"member {member_id} already has three active holds, the most the policy allows"
    return None


def new_hold(hold_ids: Iterable[str], member_id: str, book_id: str, today: str) -> Hold:
    return Hold(next_id("H", hold_ids), member_id, book_id, today, "active")


def cancel_refusal(member_id: str, hold_id: str, hold: Hold | None) -> str | None:
    if hold is None:
        return f"there is no hold {hold_id}"
    if hold.member_id != member_id:
        return f"hold {hold_id} is not on member {member_id}'s account"
    if hold.status != "active":
        return f"hold {hold_id} is {hold.status}, not active"
    return None


# -- fees -------------------------------------------------------------------------------------


def waiver_refusal(
    member_id: str, fee_id: str, fee: Fee | None, member_fees: Sequence[Fee], today: str
) -> str | None:
    if fee is None:
        return f"there is no fee {fee_id}"
    if fee.member_id != member_id:
        return f"fee {fee_id} is not on member {member_id}'s account"
    if fee.status != "open":
        return f"fee {fee_id} is {fee.status}, not open"
    if fee.amount_cents >= WAIVER_LIMIT_CENTS:
        return (
            f"fee {fee_id} is {euro(fee.amount_cents)}; only fees under 5.00 euro may be waived "
            "at the desk, so a librarian decides on it"
        )
    earlier = [f.fee_id for f in member_fees if f.waived_on and f.waived_on[:4] == today[:4]]
    if earlier:
        return (
            f"member {member_id} already had a fee waived this year ({earlier[0]}), "
            "so a librarian decides on another waiver"
        )
    return None


# -- the text the agent reads -----------------------------------------------------------------

POLICY: Final = f"""\
# {LIBRARY}: front desk policy

You serve one customer at a time at the front desk, using the library system's tools.
Today is {spoken(TODAY)}.

## Identify the member first
Look the member up with find_member, by member number, email address or name. If a name
matches more than one member, ask for their email address. A customer who does not know
their member number can read it from their library card. Act only on the account of the
member you are serving.

## Renewals
- A loan may be renewed at most twice.
- A loan cannot be renewed while another member has an active hold on the same book.
- A renewal makes the loan due three weeks from today.

## Holds
- A member may have at most three active holds, and one per book.
- Members may cancel their own active holds.

## Fees
- A fee under 5.00 euro may be waived, at most once per member per calendar year.
- Larger fees, and a second waiver in the same calendar year, are for a librarian.

## When the answer is no
If these rules forbid a renewal or a hold, explain why and offer what the rules allow; do
not transfer the customer for that. Transfer the customer with transfer_to_librarian, with
a one-line summary, when they ask for a fee waiver these rules do not allow, or for
anything else your tools do not cover: lost or damaged books, membership changes,
complaints.
"""
