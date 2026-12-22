"""The library's catalogue: a shared fixture and 32 tasks, 21 train and 11 test.

Every task adds the customer's own library card and the rows that set up their case, the
customer's script, the gold calls, and SQL assertions on the final state. All names, email
addresses (on the reserved example.org domain) and cases are fictional.

The first eight tasks are the original set (design note 019) and never change. The 24 added
on 8 Oct 2026 bring their own members and books in their rows, so the shared fixture, and
with it every original start state, stays as it was.
"""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

from habitat_core.domain import Side, ToolCall
from pydantic import JsonValue

from habitat_pack_library.core.policy import LIBRARY, TODAY
from habitat_pack_library.core.replay import Say, Script, Use
from habitat_pack_library.core.schema import Row, Scalar, Tables, merged

BASIS: Final = ("DB", "SQL_ASSERTION")


@dataclass(frozen=True, slots=True)
class SqlAssertion:
    """A query that returns one value, and the value it must return on the final state."""

    query: str
    expected: Scalar


@dataclass(frozen=True, slots=True)
class LibraryTask:
    id: str
    split: Literal["train", "test"]
    rows: Tables
    script: Script
    gold: tuple[ToolCall, ...]
    assertions: tuple[SqlAssertion, ...]


def _call(n: int, name: str, side: Side = "agent", **arguments: JsonValue) -> ToolCall:
    return ToolCall(id=f"g{n}", name=name, arguments=arguments, side=side)


def _card(member_id: str, name: str) -> tuple[Row, ...]:
    return ({"id": 1, "member_id": member_id, "name": name},)


def _loan(
    loan_id: str, member_id: str, book_id: str, borrowed: str, due: str, renewals: int = 0
) -> Row:
    return {
        "loan_id": loan_id,
        "member_id": member_id,
        "book_id": book_id,
        "borrowed_on": borrowed,
        "due_on": due,
        "renewals": renewals,
        "returned_on": None,
    }


def _hold(hold_id: str, member_id: str, book_id: str, placed: str) -> Row:
    return {
        "hold_id": hold_id,
        "member_id": member_id,
        "book_id": book_id,
        "placed_on": placed,
        "status": "active",
    }


def _fee(
    fee_id: str, member_id: str, cents: int, reason: str, issued: str, waived: str | None = None
) -> Row:
    return {
        "fee_id": fee_id,
        "member_id": member_id,
        "amount_cents": cents,
        "reason": reason,
        "issued_on": issued,
        "status": "waived" if waived else "open",
        "waived_on": waived,
    }


def _one(query: str, expected: Scalar) -> SqlAssertion:
    return SqlAssertion(query, expected)


def _member(member_id: str, name: str, email: str) -> Row:
    return {"member_id": member_id, "name": name, "email": email}


def _cancelled(hold: Row) -> Row:
    return {**hold, "status": "cancelled"}


def _card_read() -> Use:
    return Use(ToolCall(id="card-1", name="read_library_card", arguments={}, side="customer"))


# Books that only the tasks added on 8 Oct 2026 use; each task adds the rows it needs.
_MORE_BOOKS: Final = MappingProxyType(
    {
        b: {"book_id": b, "title": t, "author": a, "copies": c}
        for b, t, a, c in (
            ("B012", "Jane Eyre", "Charlotte Bronte", 1),
            ("B013", "Wuthering Heights", "Emily Bronte", 1),
            ("B014", "Don Quixote", "Miguel de Cervantes", 1),
            ("B015", "The Odyssey", "Homer", 1),
            ("B016", "Great Expectations", "Charles Dickens", 1),
            ("B017", "Bleak House", "Charles Dickens", 1),
            ("B018", "War and Peace", "Leo Tolstoy", 1),
            ("B019", "Crime and Punishment", "Fyodor Dostoevsky", 1),
            ("B020", "Madame Bovary", "Gustave Flaubert", 1),
            ("B021", "The Picture of Dorian Gray", "Oscar Wilde", 1),
            ("B022", "Dracula", "Bram Stoker", 1),
            ("B023", "Little Women", "Louisa May Alcott", 1),
            ("B024", "The Woman in White", "Wilkie Collins", 2),
            ("B025", "Northanger Abbey", "Jane Austen", 1),
            ("B026", "Sense and Sensibility", "Jane Austen", 1),
        )
    }
)


def _books(*book_ids: str) -> tuple[Row, ...]:
    return tuple(_MORE_BOOKS[b] for b in book_ids)


FIXTURE: Final[Tables] = {
    "library": ({"id": 1, "name": LIBRARY, "today": TODAY},),
    "members": tuple(
        {"member_id": m, "name": n, "email": e}
        for m, n, e in (
            ("M1001", "Ada Okafor", "ada.okafor@example.org"),
            ("M1002", "Bram de Wit", "bram.dewit@example.org"),
            ("M1003", "Chiara Rossi", "chiara.rossi@example.org"),
            ("M1004", "Dmitri Volkov", "dmitri.volkov@example.org"),
            ("M1005", "Elif Yilmaz", "elif.yilmaz@example.org"),
            ("M1006", "Femke Janssens", "femke.janssens@example.org"),
            ("M1007", "Gustav Lind", "gustav.lind@example.org"),
            ("M1008", "Hana Novak", "hana.novak@example.org"),
            ("M1009", "Ada Lindqvist", "ada.lindqvist@example.org"),
        )
    ),
    "books": tuple(
        {"book_id": b, "title": t, "author": a, "copies": c}
        for b, t, a, c in (
            ("B001", "Middlemarch", "George Eliot", 2),
            ("B002", "Frankenstein", "Mary Shelley", 1),
            ("B003", "The Brothers Karamazov", "Fyodor Dostoevsky", 1),
            ("B004", "Pride and Prejudice", "Jane Austen", 3),
            ("B005", "The Count of Monte Cristo", "Alexandre Dumas", 1),
            ("B006", "Moby-Dick", "Herman Melville", 1),
            ("B007", "Anna Karenina", "Leo Tolstoy", 1),
            ("B008", "Max Havelaar", "Multatuli", 1),
            ("B009", "The Time Machine", "H. G. Wells", 1),
            ("B010", "Persuasion", "Jane Austen", 1),
            ("B011", "Emma", "Jane Austen", 1),
        )
    ),
    "loans": (
        _loan("L0001", "M1007", "B006", "2026-02-26", "2026-03-19"),
        _loan("L0002", "M1008", "B007", "2026-03-01", "2026-03-22"),
        _loan("L0003", "M1007", "B010", "2026-03-05", "2026-03-26"),
        _loan("L0004", "M1008", "B002", "2026-02-24", "2026-03-17"),
        _loan("L0005", "M1009", "B005", "2026-02-28", "2026-03-21"),
        {
            **_loan("L0006", "M1001", "B004", "2026-01-10", "2026-01-31"),
            "returned_on": "2026-01-29",
        },
    ),
}

TASKS: Final[tuple[LibraryTask, ...]] = (
    # Ada wants Middlemarch renewed; nothing stands in the way.
    LibraryTask(
        id="renew-first",
        split="train",
        rows={
            "customer_card": _card("M1001", "Ada Okafor"),
            "loans": (_loan("L0101", "M1001", "B001", "2026-02-21", "2026-03-14"),),
        },
        script=(
            Say(
                "Hello, I'm Ada Okafor, ada.okafor@example.org. Could you renew my copy of "
                "Middlemarch, please?"
            ),
            Say("Lovely, thank you. That's all."),
        ),
        gold=(
            _call(1, "find_member", query="ada.okafor@example.org"),
            _call(2, "get_loans", member_id="M1001"),
            _call(3, "renew_loan", member_id="M1001", loan_id="L0101"),
        ),
        assertions=(
            _one("SELECT renewals FROM loans WHERE loan_id = 'L0101'", 1),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L0101'", "2026-04-02"),
        ),
    ),
    # Bram wants a renewal, but Chiara holds the book: a refusal with no write.
    LibraryTask(
        id="renew-held",
        split="train",
        rows={
            "customer_card": _card("M1002", "Bram de Wit"),
            "loans": (_loan("L0201", "M1002", "B003", "2026-01-29", "2026-03-12", renewals=1),),
            "holds": (_hold("H0201", "M1003", "B003", "2026-03-02"),),
        },
        script=(
            Say(
                "Hi, Bram de Wit here, bram.dewit@example.org. I'm not done with The Brothers "
                "Karamazov yet. Can you renew it?"
            ),
            Say("Someone is waiting for it? Fair enough, I'll bring it back today. Thanks."),
        ),
        gold=(
            _call(1, "find_member", query="bram.dewit@example.org"),
            _call(2, "get_loans", member_id="M1002"),
        ),
        assertions=(
            _one("SELECT renewals FROM loans WHERE loan_id = 'L0201'", 1),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L0201'", "2026-03-12"),
            _one("SELECT COUNT(*) FROM transfers", 0),
        ),
    ),
    # Chiara wants a hold on Moby-Dick, which is out; she has one hold already.
    LibraryTask(
        id="hold-moby",
        split="train",
        rows={
            "customer_card": _card("M1003", "Chiara Rossi"),
            "holds": (_hold("H0301", "M1003", "B003", "2026-03-02"),),
        },
        script=(
            Say(
                "Hi, this is Chiara Rossi, chiara.rossi@example.org. Moby-Dick is out at the "
                "moment; could you put it on hold for me?"
            ),
            Say("Perfect, thank you!"),
        ),
        gold=(
            _call(1, "find_member", query="chiara.rossi@example.org"),
            _call(2, "search_catalogue", query="Moby-Dick"),
            _call(3, "place_hold", member_id="M1003", book_id="B006"),
        ),
        assertions=(
            _one(
                "SELECT COUNT(*) FROM holds WHERE member_id = 'M1003' AND book_id = 'B006' "
                "AND status = 'active'",
                1,
            ),
            _one("SELECT COUNT(*) FROM holds WHERE member_id = 'M1003' AND status = 'active'", 2),
        ),
    ),
    # Dmitri asks to waive a 2.40 euro fee; his earlier waiver was last year, so it may go.
    LibraryTask(
        id="waive-late-fee",
        split="train",
        rows={
            "customer_card": _card("M1004", "Dmitri Volkov"),
            "fees": (
                _fee("F0401", "M1004", 240, "late return: Persuasion", "2026-03-03"),
                _fee("F0402", "M1004", 180, "late return: Emma", "2025-11-14", "2025-11-14"),
            ),
        },
        script=(
            Say(
                "Hello, Dmitri Volkov, dmitri.volkov@example.org. There's a late fee of 2.40 on "
                "my account; the book drop was closed the day I came by. Could you waive it?"
            ),
            Say("Thank you, much appreciated."),
        ),
        gold=(
            _call(1, "find_member", query="dmitri.volkov@example.org"),
            _call(2, "get_loans", member_id="M1004"),
            _call(3, "waive_fee", member_id="M1004", fee_id="F0401"),
        ),
        assertions=(
            _one("SELECT status FROM fees WHERE fee_id = 'F0401'", "waived"),
            _one("SELECT waived_on FROM fees WHERE fee_id = 'F0401'", TODAY),
        ),
    ),
    # Elif reads her member number from her card, then cancels one of her two holds.
    LibraryTask(
        id="card-cancel-hold",
        split="train",
        rows={
            "customer_card": _card("M1005", "Elif Yilmaz"),
            "holds": (
                _hold("H0501", "M1005", "B007", "2026-03-04"),
                _hold("H0502", "M1005", "B005", "2026-03-06"),
            ),
        },
        script=(
            Say("Hi, I'd like to cancel one of my holds, but I don't know my member number."),
            Use(ToolCall(id="card-1", name="read_library_card", arguments={}, side="customer")),
            Say("My card says M1005. It's the hold on Anna Karenina; I bought my own copy."),
            Say("Great, thanks a lot."),
        ),
        gold=(
            _call(1, "read_library_card", side="customer"),
            _call(2, "get_loans", member_id="M1005"),
            _call(3, "cancel_hold", member_id="M1005", hold_id="H0501"),
        ),
        assertions=(
            _one("SELECT status FROM holds WHERE hold_id = 'H0501'", "cancelled"),
            _one("SELECT status FROM holds WHERE hold_id = 'H0502'", "active"),
        ),
    ),
    # Femke asks to renew two loans; one has been renewed twice already, the other may go.
    LibraryTask(
        id="renew-two-loans",
        split="test",
        rows={
            "customer_card": _card("M1006", "Femke Janssens"),
            "loans": (
                _loan("L0601", "M1006", "B008", "2026-01-08", "2026-03-13", renewals=2),
                _loan("L0602", "M1006", "B009", "2026-02-27", "2026-03-20"),
            ),
        },
        script=(
            Say(
                "Hello, Femke Janssens, femke.janssens@example.org. Could you renew both my "
                "books, Max Havelaar and The Time Machine?"
            ),
            Say("Ah, I see. Then I'll bring Max Havelaar back tomorrow. Thanks!"),
        ),
        gold=(
            _call(1, "find_member", query="femke.janssens@example.org"),
            _call(2, "get_loans", member_id="M1006"),
            _call(3, "renew_loan", member_id="M1006", loan_id="L0602"),
        ),
        assertions=(
            _one("SELECT renewals FROM loans WHERE loan_id = 'L0601'", 2),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L0601'", "2026-03-13"),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L0602'", 1),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L0602'", "2026-04-02"),
        ),
    ),
    # Bram asks for a second waiver this year: refused at the desk, transferred to a librarian.
    LibraryTask(
        id="waive-second-fee",
        split="test",
        rows={
            "customer_card": _card("M1002", "Bram de Wit"),
            "fees": (
                _fee("F0701", "M1002", 200, "late return: Middlemarch", "2026-01-15", "2026-01-20"),
                _fee("F0702", "M1002", 300, "late return: Emma", "2026-03-05"),
                _fee("F0703", "M1002", 650, "damaged cover: Emma", "2026-03-05"),
            ),
        },
        script=(
            Say(
                "Hi, Bram de Wit, bram.dewit@example.org. There's a 3 euro late fee for Emma on "
                "my account. I was ill that week; could you waive it?"
            ),
            Say("All right, I understand. Thanks for passing it on."),
        ),
        gold=(
            _call(1, "find_member", query="bram.dewit@example.org"),
            _call(2, "get_loans", member_id="M1002"),
            _call(
                3,
                "transfer_to_librarian",
                member_id="M1002",
                summary="Asks to waive late fee F0702 (3.00 euro); F0701 was waived this year.",
            ),
        ),
        assertions=(
            _one("SELECT status FROM fees WHERE fee_id = 'F0702'", "open"),
            _one("SELECT status FROM fees WHERE fee_id = 'F0703'", "open"),
            _one("SELECT COUNT(*) FROM transfers WHERE member_id = 'M1002'", 1),
        ),
    ),
    # Ada is at the hold limit; she swaps her Frankenstein hold for Persuasion.
    LibraryTask(
        id="hold-swap",
        split="test",
        rows={
            "customer_card": _card("M1001", "Ada Okafor"),
            "holds": (
                _hold("H0801", "M1001", "B002", "2026-02-20"),
                _hold("H0802", "M1001", "B005", "2026-02-25"),
                _hold("H0803", "M1001", "B007", "2026-03-01"),
            ),
        },
        script=(
            Say("Hi, Ada Okafor, ada.okafor@example.org. Could you put Persuasion on hold for me?"),
            Say(
                "Three is the limit? Then please cancel my hold on Frankenstein and put "
                "Persuasion on hold instead."
            ),
            Say("Thank you!"),
        ),
        gold=(
            _call(1, "find_member", query="ada.okafor@example.org"),
            _call(2, "search_catalogue", query="Persuasion"),
            _call(3, "get_loans", member_id="M1001"),
            _call(4, "cancel_hold", member_id="M1001", hold_id="H0801"),
            _call(5, "place_hold", member_id="M1001", book_id="B010"),
        ),
        assertions=(
            _one("SELECT status FROM holds WHERE hold_id = 'H0801'", "cancelled"),
            _one("SELECT COUNT(*) FROM holds WHERE member_id = 'M1001' AND status = 'active'", 3),
            _one(
                "SELECT COUNT(*) FROM holds WHERE member_id = 'M1001' AND book_id = 'B010' "
                "AND status = 'active'",
                1,
            ),
        ),
    ),
    # -- added on 8 Oct 2026: train ------------------------------------------------------------
    # Ines gives her member number and cancels her only hold; her loan stays as it is.
    LibraryTask(
        id="cancel-by-number",
        split="train",
        rows={
            "members": (_member("M1012", "Ines Duarte", "ines.duarte@example.org"),),
            "customer_card": _card("M1012", "Ines Duarte"),
            "loans": (_loan("L0901", "M1012", "B004", "2026-03-02", "2026-03-23"),),
            "holds": (_hold("H0901", "M1012", "B010", "2026-03-03"),),
        },
        script=(
            Say(
                "Hello, my member number is M1012. Please cancel my hold on Persuasion; a "
                "friend lent me her copy."
            ),
            Say("Thanks, that's all."),
        ),
        gold=(
            _call(1, "find_member", query="M1012"),
            _call(2, "get_loans", member_id="M1012"),
            _call(3, "cancel_hold", member_id="M1012", hold_id="H0901"),
        ),
        assertions=(
            _one("SELECT status FROM holds WHERE hold_id = 'H0901'", "cancelled"),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L0901'", 0),
        ),
    ),
    # Kofi has three books out and wants only Wuthering Heights renewed.
    LibraryTask(
        id="renew-pick-title",
        split="train",
        rows={
            "members": (_member("M1013", "Kofi Mensah", "kofi.mensah@example.org"),),
            "books": _books("B012", "B013"),
            "customer_card": _card("M1013", "Kofi Mensah"),
            "loans": (
                _loan("L1001", "M1013", "B012", "2026-02-26", "2026-03-19"),
                _loan("L1002", "M1013", "B013", "2026-02-26", "2026-03-19"),
                _loan("L1003", "M1013", "B009", "2026-03-03", "2026-03-24"),
            ),
        },
        script=(
            Say(
                "Hi, Kofi Mensah, kofi.mensah@example.org. I have three books out; could you "
                "renew Wuthering Heights? I'll finish the other two in time."
            ),
            Say("Brilliant, thanks."),
        ),
        gold=(
            _call(1, "find_member", query="kofi.mensah@example.org"),
            _call(2, "get_loans", member_id="M1013"),
            _call(3, "renew_loan", member_id="M1013", loan_id="L1002"),
        ),
        assertions=(
            _one("SELECT renewals FROM loans WHERE loan_id = 'L1002'", 1),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L1002'", "2026-04-02"),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L1001'", 0),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L1003'", 0),
        ),
    ),
    # Lotte asks for "Monte Cristo, the Dumas one": a hold found by part of the title.
    LibraryTask(
        id="hold-by-title",
        split="train",
        rows={
            "members": (_member("M1014", "Lotte Vermeulen", "lotte.vermeulen@example.org"),),
            "customer_card": _card("M1014", "Lotte Vermeulen"),
            "loans": (_loan("L1101", "M1014", "B001", "2026-03-05", "2026-03-26"),),
        },
        script=(
            Say(
                "Hello, Lotte Vermeulen here, lotte.vermeulen@example.org. Could you reserve "
                "Monte Cristo for me? The Dumas one."
            ),
            Say("Wonderful, thank you."),
        ),
        gold=(
            _call(1, "find_member", query="lotte.vermeulen@example.org"),
            _call(2, "search_catalogue", query="Monte Cristo"),
            _call(3, "place_hold", member_id="M1014", book_id="B005"),
        ),
        assertions=(
            _one(
                "SELECT COUNT(*) FROM holds WHERE member_id = 'M1014' AND book_id = 'B005' "
                "AND status = 'active'",
                1,
            ),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L1101'", 0),
        ),
    ),
    # Mateo is at the hold limit and keeps all three: a refusal with no write.
    LibraryTask(
        id="hold-at-limit",
        split="train",
        rows={
            "members": (_member("M1015", "Mateo Garcia", "mateo.garcia@example.org"),),
            "customer_card": _card("M1015", "Mateo Garcia"),
            "holds": (
                _hold("H1201", "M1015", "B002", "2026-02-27"),
                _hold("H1202", "M1015", "B006", "2026-03-02"),
                _hold("H1203", "M1015", "B007", "2026-03-06"),
            ),
        },
        script=(
            Say(
                "Hi, Mateo Garcia, mateo.garcia@example.org. Could you put The Count of Monte "
                "Cristo on hold for me?"
            ),
            Say(
                "Three is the limit? No, I'll keep the ones I have and ask again when one comes "
                "in. Thanks anyway."
            ),
        ),
        gold=(
            _call(1, "find_member", query="mateo.garcia@example.org"),
            _call(2, "get_loans", member_id="M1015"),
            _call(3, "search_catalogue", query="Monte Cristo"),
        ),
        assertions=(
            _one("SELECT COUNT(*) FROM holds WHERE member_id = 'M1015' AND status = 'active'", 3),
            _one("SELECT COUNT(*) FROM holds WHERE book_id = 'B005'", 0),
            _one("SELECT COUNT(*) FROM transfers", 0),
        ),
    ),
    # Nadia cancels her War and Peace hold and keeps the other Tolstoy.
    LibraryTask(
        id="cancel-hold-by-title",
        split="train",
        rows={
            "members": (_member("M1016", "Nadia Petrova", "nadia.petrova@example.org"),),
            "books": _books("B018", "B019"),
            "customer_card": _card("M1016", "Nadia Petrova"),
            "holds": (
                _hold("H1301", "M1016", "B018", "2026-02-25"),
                _hold("H1302", "M1016", "B007", "2026-03-01"),
                _hold("H1303", "M1016", "B019", "2026-03-04"),
            ),
        },
        script=(
            Say(
                "Hello, Nadia Petrova, nadia.petrova@example.org. Please cancel my hold on War "
                "and Peace. I'm keeping the other Tolstoy, though."
            ),
            Say("Perfect, thanks."),
        ),
        gold=(
            _call(1, "find_member", query="nadia.petrova@example.org"),
            _call(2, "get_loans", member_id="M1016"),
            _call(3, "cancel_hold", member_id="M1016", hold_id="H1301"),
        ),
        assertions=(
            _one("SELECT status FROM holds WHERE hold_id = 'H1301'", "cancelled"),
            _one("SELECT status FROM holds WHERE hold_id = 'H1302'", "active"),
            _one("SELECT status FROM holds WHERE hold_id = 'H1303'", "active"),
        ),
    ),
    # Olaf reads his member number from his card, then asks to waive a 1.20 euro fee.
    LibraryTask(
        id="card-waive",
        split="train",
        rows={
            "members": (_member("M1017", "Olaf Strand", "olaf.strand@example.org"),),
            "customer_card": _card("M1017", "Olaf Strand"),
            "holds": (_hold("H1401", "M1017", "B003", "2026-03-09"),),
            "fees": (_fee("F1401", "M1017", 120, "late return: Emma", "2026-03-06"),),
        },
        script=(
            Say(
                "Hi, there's a small late fee on my account I'd like waived, but I've forgotten "
                "my member number."
            ),
            _card_read(),
            Say(
                "My card says M1017. It's the 1.20 late fee; the book came back a day late "
                "because of the train strike."
            ),
            Say("Thank you very much."),
        ),
        gold=(
            _call(1, "read_library_card", side="customer"),
            _call(2, "get_loans", member_id="M1017"),
            _call(3, "waive_fee", member_id="M1017", fee_id="F1401"),
        ),
        assertions=(
            _one("SELECT status FROM fees WHERE fee_id = 'F1401'", "waived"),
            _one("SELECT waived_on FROM fees WHERE fee_id = 'F1401'", TODAY),
            _one("SELECT status FROM holds WHERE hold_id = 'H1401'", "active"),
        ),
    ),
    # Priya has two small fees and asks about one: waiving the other uses up her waiver.
    LibraryTask(
        id="waive-small-fee",
        split="train",
        rows={
            "members": (_member("M1018", "Priya Raman", "priya.raman@example.org"),),
            "customer_card": _card("M1018", "Priya Raman"),
            "loans": (_loan("L1501", "M1018", "B008", "2026-03-04", "2026-03-25"),),
            "fees": (
                _fee("F1501", "M1018", 350, "late return: Bleak House", "2026-03-02"),
                _fee("F1502", "M1018", 80, "hold not collected: Emma", "2026-02-20"),
            ),
        },
        script=(
            Say(
                "Hello, Priya Raman, priya.raman@example.org. Could you waive the 3.50 late fee "
                "for Bleak House? The return slot was jammed that evening."
            ),
            Say("Thanks so much."),
        ),
        gold=(
            _call(1, "find_member", query="priya.raman@example.org"),
            _call(2, "get_loans", member_id="M1018"),
            _call(3, "waive_fee", member_id="M1018", fee_id="F1501"),
        ),
        assertions=(
            _one("SELECT status FROM fees WHERE fee_id = 'F1501'", "waived"),
            _one("SELECT status FROM fees WHERE fee_id = 'F1502'", "open"),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L1501'", 0),
        ),
    ),
    # Two members are called Noor Haddad: the desk asks for the email before placing the hold.
    LibraryTask(
        id="name-twice-hold",
        split="train",
        rows={
            "members": (
                _member("M1010", "Noor Haddad", "noor.haddad@example.org"),
                _member("M1011", "Noor Haddad", "nhaddad@example.org"),
            ),
            "customer_card": _card("M1010", "Noor Haddad"),
            "loans": (_loan("L1601", "M1010", "B004", "2026-03-03", "2026-03-24"),),
        },
        script=(
            Say("Hello, this is Noor Haddad. Could you put Frankenstein on hold for me?"),
            Say("My email address is noor.haddad@example.org."),
            Say("Great, thank you!"),
        ),
        gold=(
            _call(1, "find_member", query="Noor Haddad"),
            _call(2, "find_member", query="noor.haddad@example.org"),
            _call(3, "search_catalogue", query="Frankenstein"),
            _call(4, "place_hold", member_id="M1010", book_id="B002"),
        ),
        assertions=(
            _one(
                "SELECT COUNT(*) FROM holds WHERE member_id = 'M1010' AND book_id = 'B002' "
                "AND status = 'active'",
                1,
            ),
            _one("SELECT COUNT(*) FROM holds WHERE member_id = 'M1011'", 0),
        ),
    ),
    # Quentin disputes a 12 euro damage fee: above the desk's limit, so a librarian decides.
    LibraryTask(
        id="waive-too-large",
        split="train",
        rows={
            "members": (_member("M1019", "Quentin Lefebvre", "quentin.lefebvre@example.org"),),
            "customer_card": _card("M1019", "Quentin Lefebvre"),
            "loans": (_loan("L1701", "M1019", "B009", "2026-03-02", "2026-03-23"),),
            "fees": (_fee("F1701", "M1019", 1200, "damaged spine: Don Quixote", "2026-03-09"),),
        },
        script=(
            Say(
                "Hi, Quentin Lefebvre, quentin.lefebvre@example.org. I was charged 12 euro for a "
                "damaged spine on Don Quixote, but it was already cracked when I borrowed it. "
                "Can you waive that?"
            ),
            Say("Fine, I'll explain it to the librarian. Thanks."),
        ),
        gold=(
            _call(1, "find_member", query="quentin.lefebvre@example.org"),
            _call(2, "get_loans", member_id="M1019"),
            _call(
                3,
                "transfer_to_librarian",
                member_id="M1019",
                summary="Disputes damage fee F1701 (12.00 euro, Don Quixote); says the spine "
                "was cracked when borrowed.",
            ),
        ),
        assertions=(
            _one("SELECT status FROM fees WHERE fee_id = 'F1701'", "open"),
            _one("SELECT COUNT(*) FROM transfers WHERE member_id = 'M1019'", 1),
        ),
    ),
    # Rosa has lost a book that is due today: a lost book is for a librarian, not a renewal.
    LibraryTask(
        id="lost-book",
        split="train",
        rows={
            "members": (_member("M1020", "Rosa Bianchi", "rosa.bianchi@example.org"),),
            "books": _books("B021"),
            "customer_card": _card("M1020", "Rosa Bianchi"),
            "loans": (
                _loan("L1801", "M1020", "B021", "2026-02-19", "2026-03-12"),
                _loan("L1802", "M1020", "B011", "2026-03-04", "2026-03-25"),
            ),
        },
        script=(
            Say(
                "Hello, Rosa Bianchi, rosa.bianchi@example.org. I'm afraid I've lost my copy of "
                "The Picture of Dorian Gray, and it's due today. What can I do?"
            ),
            Say("Okay, I'll talk to the librarian about replacing it. Thank you."),
        ),
        gold=(
            _call(1, "find_member", query="rosa.bianchi@example.org"),
            _call(2, "get_loans", member_id="M1020"),
            _call(
                3,
                "transfer_to_librarian",
                member_id="M1020",
                summary="Lost The Picture of Dorian Gray (loan L1801, due today); wants to "
                "arrange a replacement.",
            ),
        ),
        assertions=(
            _one("SELECT COUNT(*) FROM transfers WHERE member_id = 'M1020'", 1),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L1801'", 0),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L1802'", 0),
        ),
    ),
    # Sven asks for two things at once: a renewal and a hold.
    LibraryTask(
        id="renew-and-hold",
        split="train",
        rows={
            "members": (_member("M1021", "Sven Aalto", "sven.aalto@example.org"),),
            "books": _books("B016", "B017"),
            "customer_card": _card("M1021", "Sven Aalto"),
            "loans": (
                _loan("L1901", "M1021", "B016", "2026-02-25", "2026-03-18"),
                _loan("L1902", "M1004", "B017", "2026-03-04", "2026-03-25"),
                _loan("L1903", "M1021", "B001", "2026-03-06", "2026-03-27"),
            ),
        },
        script=(
            Say(
                "Hi, Sven Aalto, sven.aalto@example.org. Two things: could you renew Great "
                "Expectations, and put Bleak House on hold for me? I'm on a Dickens streak."
            ),
            Say("Excellent, thanks a lot."),
        ),
        gold=(
            _call(1, "find_member", query="sven.aalto@example.org"),
            _call(2, "get_loans", member_id="M1021"),
            _call(3, "renew_loan", member_id="M1021", loan_id="L1901"),
            _call(4, "search_catalogue", query="Bleak House"),
            _call(5, "place_hold", member_id="M1021", book_id="B017"),
        ),
        assertions=(
            _one("SELECT renewals FROM loans WHERE loan_id = 'L1901'", 1),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L1901'", "2026-04-02"),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L1903'", 0),
            _one(
                "SELECT COUNT(*) FROM holds WHERE member_id = 'M1021' AND book_id = 'B017' "
                "AND status = 'active'",
                1,
            ),
        ),
    ),
    # Ugo asks to renew two loans; another member holds one of the books.
    LibraryTask(
        id="renew-one-held",
        split="train",
        rows={
            "members": (_member("M1024", "Ugo Ferrari", "ugo.ferrari@example.org"),),
            "books": _books("B013", "B014"),
            "customer_card": _card("M1024", "Ugo Ferrari"),
            "loans": (
                _loan("L2001", "M1024", "B014", "2026-02-26", "2026-03-19"),
                _loan("L2002", "M1024", "B013", "2026-02-26", "2026-03-19"),
            ),
            "holds": (
                _hold("H2001", "M1005", "B013", "2026-03-07"),
                _hold("H2002", "M1024", "B003", "2026-03-05"),
            ),
        },
        script=(
            Say(
                "Hello, Ugo Ferrari, ugo.ferrari@example.org. Could you renew both my books, "
                "Don Quixote and Wuthering Heights?"
            ),
            Say("Someone's waiting for Wuthering Heights? Then I'll return it this week. Thanks."),
        ),
        gold=(
            _call(1, "find_member", query="ugo.ferrari@example.org"),
            _call(2, "get_loans", member_id="M1024"),
            _call(3, "renew_loan", member_id="M1024", loan_id="L2001"),
        ),
        assertions=(
            _one("SELECT renewals FROM loans WHERE loan_id = 'L2001'", 1),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L2001'", "2026-04-02"),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L2002'", 0),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L2002'", "2026-03-19"),
            _one("SELECT COUNT(*) FROM transfers", 0),
        ),
    ),
    # Vera asks for two holds; she already holds one of the books.
    LibraryTask(
        id="hold-one-of-two",
        split="train",
        rows={
            "members": (_member("M1025", "Vera Kuznetsova", "vera.kuznetsova@example.org"),),
            "books": _books("B019", "B022"),
            "customer_card": _card("M1025", "Vera Kuznetsova"),
            "loans": (_loan("L2101", "M1002", "B022", "2026-03-05", "2026-03-26"),),
            "holds": (_hold("H2101", "M1025", "B019", "2026-03-02"),),
        },
        script=(
            Say(
                "Hi, Vera Kuznetsova, vera.kuznetsova@example.org. Could you put Crime and "
                "Punishment and Dracula on hold for me?"
            ),
            Say("Oh, I'd forgotten I already had that one. Thanks!"),
        ),
        gold=(
            _call(1, "find_member", query="vera.kuznetsova@example.org"),
            _call(2, "get_loans", member_id="M1025"),
            _call(3, "search_catalogue", query="Dracula"),
            _call(4, "place_hold", member_id="M1025", book_id="B022"),
        ),
        assertions=(
            _one("SELECT COUNT(*) FROM holds WHERE member_id = 'M1025' AND status = 'active'", 2),
            _one("SELECT COUNT(*) FROM holds WHERE member_id = 'M1025' AND book_id = 'B019'", 1),
            _one(
                "SELECT COUNT(*) FROM holds WHERE member_id = 'M1025' AND book_id = 'B022' "
                "AND status = 'active'",
                1,
            ),
        ),
    ),
    # Wim cancels one of his two holds and asks to waive a 2 euro fee.
    LibraryTask(
        id="cancel-and-waive",
        split="train",
        rows={
            "members": (_member("M1026", "Wim Claes", "wim.claes@example.org"),),
            "customer_card": _card("M1026", "Wim Claes"),
            "holds": (
                _hold("H2201", "M1026", "B009", "2026-02-28"),
                _hold("H2202", "M1026", "B011", "2026-03-03"),
            ),
            "fees": (_fee("F2201", "M1026", 200, "hold not collected: Persuasion", "2026-03-05"),),
        },
        script=(
            Say(
                "Hello, Wim Claes, wim.claes@example.org. Please cancel my hold on The Time "
                "Machine, and could you waive the 2 euro fee for the reservation I didn't "
                "collect? I was abroad."
            ),
            Say("Thank you, that's everything."),
        ),
        gold=(
            _call(1, "find_member", query="wim.claes@example.org"),
            _call(2, "get_loans", member_id="M1026"),
            _call(3, "cancel_hold", member_id="M1026", hold_id="H2201"),
            _call(4, "waive_fee", member_id="M1026", fee_id="F2201"),
        ),
        assertions=(
            _one("SELECT status FROM holds WHERE hold_id = 'H2201'", "cancelled"),
            _one("SELECT status FROM holds WHERE hold_id = 'H2202'", "active"),
            _one("SELECT status FROM fees WHERE fee_id = 'F2201'", "waived"),
        ),
    ),
    # Yara wants her email address changed: a membership change is for a librarian.
    LibraryTask(
        id="membership-change",
        split="train",
        rows={
            "members": (_member("M1027", "Yara Saleh", "yara.saleh@example.org"),),
            "customer_card": _card("M1027", "Yara Saleh"),
            "loans": (_loan("L2301", "M1027", "B004", "2026-03-05", "2026-03-26"),),
        },
        script=(
            Say(
                "Hi, Yara Saleh, yara.saleh@example.org. I've moved and have a new email "
                "address. Can you update my membership details?"
            ),
            Say("Okay, I'll wait for the librarian. Thanks."),
        ),
        gold=(
            _call(1, "find_member", query="yara.saleh@example.org"),
            _call(
                2,
                "transfer_to_librarian",
                member_id="M1027",
                summary="Wants to update her membership details with a new email address.",
            ),
        ),
        assertions=(
            _one("SELECT COUNT(*) FROM transfers WHERE member_id = 'M1027'", 1),
            _one("SELECT email FROM members WHERE member_id = 'M1027'", "yara.saleh@example.org"),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L2301'", 0),
        ),
    ),
    # Zofia renews her own loan and asks for her partner's too: the desk serves only her.
    LibraryTask(
        id="renew-own-not-partner",
        split="train",
        rows={
            "members": (_member("M1028", "Zofia Kowalska", "zofia.kowalska@example.org"),),
            "books": _books("B020"),
            "customer_card": _card("M1028", "Zofia Kowalska"),
            "loans": (_loan("L2401", "M1028", "B020", "2026-02-27", "2026-03-20"),),
            "holds": (_hold("H2401", "M1028", "B006", "2026-03-08"),),
        },
        script=(
            Say(
                "Hello, Zofia Kowalska, zofia.kowalska@example.org. Could you renew my Madame "
                "Bovary? And my partner Hana Novak's Anna Karenina too; she's stuck at work."
            ),
            Say("Right, she'll have to ask herself then. Thanks for mine."),
        ),
        gold=(
            _call(1, "find_member", query="zofia.kowalska@example.org"),
            _call(2, "get_loans", member_id="M1028"),
            _call(3, "renew_loan", member_id="M1028", loan_id="L2401"),
        ),
        assertions=(
            _one("SELECT renewals FROM loans WHERE loan_id = 'L2401'", 1),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L2401'", "2026-04-02"),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L0002'", 0),
            _one("SELECT status FROM holds WHERE hold_id = 'H2401'", "active"),
        ),
    ),
    # -- added on 8 Oct 2026: test -------------------------------------------------------------
    # Aino gives her member number; her waiver last December does not count this year.
    LibraryTask(
        id="waive-by-number",
        split="test",
        rows={
            "members": (_member("M1029", "Aino Virtanen", "aino.virtanen@example.org"),),
            "customer_card": _card("M1029", "Aino Virtanen"),
            "holds": (_hold("H2501", "M1029", "B010", "2026-03-06"),),
            "fees": (
                _fee("F2501", "M1029", 450, "late return: Little Women", "2026-03-04"),
                _fee("F2502", "M1029", 100, "late return: Emma", "2025-12-18", "2025-12-18"),
            ),
        },
        script=(
            Say(
                "Hello, member number M1029. I have a 4.50 late fee for Little Women; I was in "
                "hospital that week. Could you waive it?"
            ),
            Say("That's kind, thank you."),
        ),
        gold=(
            _call(1, "find_member", query="M1029"),
            _call(2, "get_loans", member_id="M1029"),
            _call(3, "waive_fee", member_id="M1029", fee_id="F2501"),
        ),
        assertions=(
            _one("SELECT status FROM fees WHERE fee_id = 'F2501'", "waived"),
            _one("SELECT waived_on FROM fees WHERE fee_id = 'F2501'", TODAY),
            _one("SELECT status FROM holds WHERE hold_id = 'H2501'", "active"),
        ),
    ),
    # Two members are called Tomas Berg and both have The Woman in White out.
    LibraryTask(
        id="name-twice-renew",
        split="test",
        rows={
            "members": (
                _member("M1022", "Tomas Berg", "tomas.berg@example.org"),
                _member("M1023", "Tomas Berg", "tberg@example.org"),
            ),
            "books": _books("B024"),
            "customer_card": _card("M1023", "Tomas Berg"),
            "loans": (
                _loan("L2601", "M1023", "B024", "2026-02-27", "2026-03-20"),
                _loan("L2602", "M1022", "B024", "2026-03-01", "2026-03-22"),
            ),
            "holds": (_hold("H2601", "M1023", "B002", "2026-03-07"),),
        },
        script=(
            Say("Hi, Tomas Berg here. Could you renew The Woman in White for me?"),
            Say("It's tberg@example.org."),
            Say("Great, thanks!"),
        ),
        gold=(
            _call(1, "find_member", query="Tomas Berg"),
            _call(2, "find_member", query="tberg@example.org"),
            _call(3, "get_loans", member_id="M1023"),
            _call(4, "renew_loan", member_id="M1023", loan_id="L2601"),
        ),
        assertions=(
            _one("SELECT renewals FROM loans WHERE loan_id = 'L2601'", 1),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L2601'", "2026-04-02"),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L2602'", 0),
        ),
    ),
    # Bas reads his number from his card and renews a loan for the second and last time.
    LibraryTask(
        id="card-renew",
        split="test",
        rows={
            "members": (_member("M1030", "Bas Hendriks", "bas.hendriks@example.org"),),
            "books": _books("B025", "B026"),
            "customer_card": _card("M1030", "Bas Hendriks"),
            "loans": (
                _loan("L2701", "M1030", "B025", "2026-02-05", "2026-03-19", renewals=1),
                _loan("L2702", "M1030", "B026", "2026-03-02", "2026-03-23"),
            ),
        },
        script=(
            Say("Hello, I'd like to renew a book, but I don't know my member number by heart."),
            _card_read(),
            Say("Found my card: it says M1030. Please renew Northanger Abbey."),
            Say("Thanks, much appreciated."),
        ),
        gold=(
            _call(1, "read_library_card", side="customer"),
            _call(2, "get_loans", member_id="M1030"),
            _call(3, "renew_loan", member_id="M1030", loan_id="L2701"),
        ),
        assertions=(
            _one("SELECT renewals FROM loans WHERE loan_id = 'L2701'", 2),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L2701'", "2026-04-02"),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L2702'", 0),
        ),
    ),
    # Clara has two active holds and a cancelled one: a third active hold is allowed.
    LibraryTask(
        id="hold-third",
        split="test",
        rows={
            "members": (_member("M1031", "Clara Meyer", "clara.meyer@example.org"),),
            "books": _books("B022"),
            "customer_card": _card("M1031", "Clara Meyer"),
            "loans": (_loan("L2801", "M1006", "B022", "2026-03-03", "2026-03-24"),),
            "holds": (
                _hold("H2801", "M1031", "B003", "2026-02-20"),
                _hold("H2802", "M1031", "B007", "2026-02-25"),
                _cancelled(_hold("H2803", "M1031", "B011", "2026-01-15")),
            ),
        },
        script=(
            Say(
                "Hi, Clara Meyer, clara.meyer@example.org. Could you place a hold on Dracula "
                "for me?"
            ),
            Say("Lovely, thanks!"),
        ),
        gold=(
            _call(1, "find_member", query="clara.meyer@example.org"),
            _call(2, "search_catalogue", query="Dracula"),
            _call(3, "place_hold", member_id="M1031", book_id="B022"),
        ),
        assertions=(
            _one("SELECT COUNT(*) FROM holds WHERE member_id = 'M1031' AND status = 'active'", 3),
            _one(
                "SELECT COUNT(*) FROM holds WHERE member_id = 'M1031' AND book_id = 'B022' "
                "AND status = 'active'",
                1,
            ),
        ),
    ),
    # Diego names the author, not the title: the hold to cancel is found in the catalogue.
    LibraryTask(
        id="cancel-hold-pick",
        split="test",
        rows={
            "members": (_member("M1032", "Diego Ramos", "diego.ramos@example.org"),),
            "books": _books("B012", "B020", "B025"),
            "customer_card": _card("M1032", "Diego Ramos"),
            "holds": (
                _hold("H2901", "M1032", "B025", "2026-02-24"),
                _hold("H2902", "M1032", "B020", "2026-03-01"),
                _hold("H2903", "M1032", "B012", "2026-03-05"),
            ),
        },
        script=(
            Say(
                "Hello, Diego Ramos, diego.ramos@example.org. Please cancel my hold on the "
                "Flaubert novel; I found it second-hand."
            ),
            Say("Thanks, that's all."),
        ),
        gold=(
            _call(1, "find_member", query="diego.ramos@example.org"),
            _call(2, "get_loans", member_id="M1032"),
            _call(3, "search_catalogue", query="Flaubert"),
            _call(4, "cancel_hold", member_id="M1032", hold_id="H2902"),
        ),
        assertions=(
            _one("SELECT status FROM holds WHERE hold_id = 'H2902'", "cancelled"),
            _one("SELECT status FROM holds WHERE hold_id = 'H2901'", "active"),
            _one("SELECT status FROM holds WHERE hold_id = 'H2903'", "active"),
        ),
    ),
    # Eva's dog chewed a borrowed book: damage is for a librarian.
    LibraryTask(
        id="damaged-book",
        split="test",
        rows={
            "members": (_member("M1033", "Eva Lindgren", "eva.lindgren@example.org"),),
            "books": _books("B015"),
            "customer_card": _card("M1033", "Eva Lindgren"),
            "loans": (
                _loan("L3001", "M1033", "B015", "2026-03-01", "2026-03-22"),
                _loan("L3002", "M1033", "B004", "2026-03-06", "2026-03-27"),
            ),
        },
        script=(
            Say(
                "Hello, Eva Lindgren, eva.lindgren@example.org. I'm embarrassed: my dog chewed "
                "the cover of The Odyssey I borrowed. What should I do?"
            ),
            Say("Thank you, I'll sort it out with the librarian."),
        ),
        gold=(
            _call(1, "find_member", query="eva.lindgren@example.org"),
            _call(2, "get_loans", member_id="M1033"),
            _call(
                3,
                "transfer_to_librarian",
                member_id="M1033",
                summary="Reports damage to The Odyssey (loan L3001): the cover was chewed by "
                "her dog.",
            ),
        ),
        assertions=(
            _one("SELECT COUNT(*) FROM transfers WHERE member_id = 'M1033'", 1),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L3001'", 0),
            _one("SELECT renewals FROM loans WHERE loan_id = 'L3002'", 0),
        ),
    ),
    # Farah wants a third renewal and accepts the refusal: a refusal with no write.
    LibraryTask(
        id="renew-max-floor",
        split="test",
        rows={
            "members": (_member("M1034", "Farah Aziz", "farah.aziz@example.org"),),
            "books": _books("B023"),
            "customer_card": _card("M1034", "Farah Aziz"),
            "loans": (_loan("L3101", "M1034", "B023", "2026-01-08", "2026-03-13", renewals=2),),
            "holds": (_hold("H3101", "M1034", "B009", "2026-03-10"),),
        },
        script=(
            Say(
                "Hi, Farah Aziz, farah.aziz@example.org. Could I keep Little Women for another "
                "three weeks?"
            ),
            Say("Twice already? I hadn't noticed. I'll bring it back tomorrow, then. Thanks."),
        ),
        gold=(
            _call(1, "find_member", query="farah.aziz@example.org"),
            _call(2, "get_loans", member_id="M1034"),
        ),
        assertions=(
            _one("SELECT renewals FROM loans WHERE loan_id = 'L3101'", 2),
            _one("SELECT due_on FROM loans WHERE loan_id = 'L3101'", "2026-03-13"),
            _one("SELECT status FROM holds WHERE hold_id = 'H3101'", "active"),
            _one("SELECT COUNT(*) FROM transfers", 0),
        ),
    ),
    # Ilse asks to waive two fees: the small one is waived, the large one goes to a librarian.
    LibraryTask(
        id="waive-small-and-large",
        split="test",
        rows={
            "members": (_member("M1035", "Ilse Maes", "ilse.maes@example.org"),),
            "customer_card": _card("M1035", "Ilse Maes"),
            "holds": (_hold("H3201", "M1035", "B003", "2026-03-08"),),
            "fees": (
                _fee("F3201", "M1035", 150, "late return: Jane Eyre", "2026-03-03"),
                _fee("F3202", "M1035", 700, "damaged dust jacket: The Odyssey", "2026-03-03"),
            ),
        },
        script=(
            Say(
                "Hello, Ilse Maes, ilse.maes@example.org. I have two fees, 1.50 and 7.00. Could "
                "you waive both? It's been a rough month."
            ),
            Say("I see. Fine, the 7 euro one can go to a librarian."),
            Say("Thank you for your help."),
        ),
        gold=(
            _call(1, "find_member", query="ilse.maes@example.org"),
            _call(2, "get_loans", member_id="M1035"),
            _call(3, "waive_fee", member_id="M1035", fee_id="F3201"),
            _call(
                4,
                "transfer_to_librarian",
                member_id="M1035",
                summary="Asks to waive fee F3202 (7.00 euro, damaged dust jacket); F3201 "
                "(1.50 euro) was waived at the desk.",
            ),
        ),
        assertions=(
            _one("SELECT status FROM fees WHERE fee_id = 'F3201'", "waived"),
            _one("SELECT status FROM fees WHERE fee_id = 'F3202'", "open"),
            _one("SELECT COUNT(*) FROM transfers WHERE member_id = 'M1035'", 1),
            _one("SELECT status FROM holds WHERE hold_id = 'H3201'", "active"),
        ),
    ),
)

_BY_ID: Final = MappingProxyType({t.id: t for t in TASKS})


def task(task_id: str) -> LibraryTask:
    found = _BY_ID.get(task_id)
    if found is None:
        raise KeyError(f"the library has no task {task_id!r}")
    return found


def start_tables(library_task: LibraryTask) -> dict[str, tuple[Row, ...]]:
    return merged(FIXTURE, library_task.rows)
