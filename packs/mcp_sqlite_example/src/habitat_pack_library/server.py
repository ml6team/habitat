"""The library system as an MCP server: every tool, defined once, over a SQLite connection.

The pack calls a server built over a private in-memory copy of the state for each step. The
same server runs standalone over a database file, which is how a real system is twinned:

    python -m habitat_pack_library.server --db library.db --task renew-first --port 8000

Tools read rows, ask the pure rules in `core.policy`, and write in one transaction. A refusal
raises `ToolError`, which MCP returns as an error result, and nothing is written. Each tool
is async but never awaits, so calls run one at a time on the server's event loop thread,
the thread that opened the connection.
"""

import argparse
import inspect
import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Final

from habitat_core.canonical import canonical_json
from habitat_core.domain import Side
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from habitat_pack_library import store
from habitat_pack_library.core.policy import (
    POLICY,
    Fee,
    Hold,
    Loan,
    cancel_refusal,
    euro,
    hold_refusal,
    matches,
    new_hold,
    next_id,
    renewal_refusal,
    renewed,
    waiver_refusal,
)
from habitat_pack_library.core.schema import Row, Scalar, encode
from habitat_pack_library.core.tasks import start_tables, task

SIDE: Final = "habitat/side"
READ: Final = ToolAnnotations(read_only_hint=True)
WRITE: Final = ToolAnnotations(read_only_hint=False, destructive_hint=False)

ToolFunction = Callable[..., Awaitable[str]]
Register = Callable[[ToolFunction], ToolFunction]


def registrar(server: MCPServer) -> Callable[[Side, ToolAnnotations], Register]:
    """`@tool(side, annotations)`: registers a tool with its docstring on one line as its
    description, its side in `_meta`, and plain text results."""

    def tool(side: Side, annotations: ToolAnnotations) -> Register:
        def register(fn: ToolFunction) -> ToolFunction:
            server.add_tool(
                fn,
                description=" ".join((inspect.getdoc(fn) or "").split()),
                annotations=annotations,
                meta={SIDE: side},
                structured_output=False,
            )
            return fn

        return register

    return tool


def reply(value: object) -> str:
    return canonical_json(value)


def build_server(connection: sqlite3.Connection) -> MCPServer:
    """The library's MCP server over `connection`."""
    server = MCPServer(name="library", instructions=POLICY, log_level="WARNING")
    tool = registrar(server)

    def select(sql: str, *parameters: Scalar) -> tuple[Row, ...]:
        return store.rows(connection, sql, parameters)

    def one(sql: str, *parameters: Scalar) -> Row | None:
        found = select(sql, *parameters)
        return found[0] if found else None

    def today() -> str:
        return str(select("SELECT today FROM library")[0]["today"])

    def member(member_id: str) -> Row:
        found = one("SELECT member_id, name, email FROM members WHERE member_id = ?", member_id)
        if found is None:
            raise ToolError(f"there is no member {member_id}")
        return found

    def holds(sql_filter: str, *parameters: Scalar) -> tuple[Hold, ...]:
        return tuple(
            Hold(
                str(r["hold_id"]),
                str(r["member_id"]),
                str(r["book_id"]),
                str(r["placed_on"]),
                str(r["status"]),
            )
            for r in select(
                "SELECT hold_id, member_id, book_id, placed_on, status FROM holds "
                f"WHERE {sql_filter} ORDER BY hold_id",
                *parameters,
            )
        )

    def fees(sql_filter: str, *parameters: Scalar) -> tuple[Fee, ...]:
        return tuple(
            Fee(
                str(r["fee_id"]),
                str(r["member_id"]),
                int(r["amount_cents"] or 0),
                str(r["status"]),
                None if r["waived_on"] is None else str(r["waived_on"]),
            )
            for r in select(
                "SELECT fee_id, member_id, amount_cents, status, waived_on FROM fees "
                f"WHERE {sql_filter} ORDER BY fee_id",
                *parameters,
            )
        )

    def write(sql: str, *parameters: Scalar) -> None:
        with connection:
            connection.execute(sql, parameters)

    def refuse(refusal: str | None) -> None:
        if refusal is not None:
            raise ToolError(refusal)

    @tool("agent", READ)
    async def find_member(query: str) -> str:
        """Find members by their whole member number or email address, or by part of their name."""
        if not query.strip():
            raise ToolError("give a member number, an email address or a name")
        everyone = store.rows(
            connection, "SELECT member_id, name, email FROM members ORDER BY member_id"
        )
        found = [
            m
            for m in everyone
            if matches(
                query, exact=(str(m["member_id"]), str(m["email"])), partial=(str(m["name"]),)
            )
        ]
        return reply({"members": found})

    @tool("agent", READ)
    async def get_loans(member_id: str) -> str:
        """A member's account: their current loans, their active holds, and all their fees."""
        account = member(member_id)
        loans = select(
            "SELECT l.loan_id, l.book_id, b.title, l.borrowed_on, l.due_on, l.renewals "
            "FROM loans l JOIN books b USING (book_id) "
            "WHERE l.member_id = ? AND l.returned_on IS NULL ORDER BY l.loan_id",
            member_id,
        )
        active = select(
            "SELECT h.hold_id, h.book_id, b.title, h.placed_on "
            "FROM holds h JOIN books b USING (book_id) "
            "WHERE h.member_id = ? AND h.status = 'active' ORDER BY h.hold_id",
            member_id,
        )
        charged = select(
            "SELECT fee_id, amount_cents, reason, issued_on, status, waived_on FROM fees "
            "WHERE member_id = ? ORDER BY fee_id",
            member_id,
        )
        listed = [{**f, "amount": euro(int(f["amount_cents"] or 0))} for f in charged]
        return reply({"member": account, "loans": loans, "holds": active, "fees": listed})

    @tool("agent", READ)
    async def search_catalogue(query: str) -> str:
        """Find books by book id, or by part of their title or author, with copies available
        and active holds."""
        if not query.strip():
            raise ToolError("give part of a title or an author's name")
        books = store.rows(
            connection,
            "SELECT b.book_id, b.title, b.author, b.copies, "
            "(SELECT COUNT(*) FROM loans l WHERE l.book_id = b.book_id AND l.returned_on IS NULL) "
            "AS on_loan, "
            "(SELECT COUNT(*) FROM holds h WHERE h.book_id = b.book_id AND h.status = 'active') "
            "AS active_holds FROM books b ORDER BY b.book_id",
        )
        found = [
            {**b, "available": int(b["copies"] or 0) - int(b["on_loan"] or 0)}
            for b in books
            if matches(
                query, exact=(str(b["book_id"]),), partial=(str(b["title"]), str(b["author"]))
            )
        ]
        return reply({"books": found})

    @tool("agent", WRITE)
    async def renew_loan(member_id: str, loan_id: str) -> str:
        """Renew one of the member's loans: it becomes due three weeks from today. Refused after
        two renewals, or while another member has an active hold on the book."""
        member(member_id)
        row = one(
            "SELECT loan_id, member_id, book_id, due_on, renewals, returned_on FROM loans "
            "WHERE loan_id = ?",
            loan_id,
        )
        loan = (
            None
            if row is None
            else Loan(
                str(row["loan_id"]),
                str(row["member_id"]),
                str(row["book_id"]),
                str(row["due_on"]),
                int(row["renewals"] or 0),
                None if row["returned_on"] is None else str(row["returned_on"]),
            )
        )
        on_book = holds("book_id = ?", loan.book_id) if loan is not None else ()
        refuse(renewal_refusal(member_id, loan_id, loan, on_book))
        assert loan is not None
        done = renewed(loan, today())
        write(
            "UPDATE loans SET renewals = ?, due_on = ? WHERE loan_id = ?",
            done.renewals,
            done.due_on,
            loan_id,
        )
        return reply({"loan_id": loan_id, "renewals": done.renewals, "due_on": done.due_on})

    @tool("agent", WRITE)
    async def place_hold(member_id: str, book_id: str) -> str:
        """Place a hold for the member on a book. A member may have at most three active holds,
        and one per book."""
        member(member_id)
        book = one("SELECT book_id, title FROM books WHERE book_id = ?", book_id)
        if book is None:
            raise ToolError(f"there is no book {book_id}")
        refuse(hold_refusal(member_id, book_id, holds("member_id = ?", member_id)))
        every = (str(r["hold_id"]) for r in select("SELECT hold_id FROM holds"))
        hold = new_hold(every, member_id, book_id, today())
        write(
            "INSERT INTO holds (hold_id, member_id, book_id, placed_on, status) "
            "VALUES (?, ?, ?, ?, ?)",
            hold.hold_id,
            hold.member_id,
            hold.book_id,
            hold.placed_on,
            hold.status,
        )
        return reply(
            {
                "hold_id": hold.hold_id,
                "book_id": book_id,
                "title": book["title"],
                "status": hold.status,
            }
        )

    @tool("agent", WRITE)
    async def cancel_hold(member_id: str, hold_id: str) -> str:
        """Cancel one of the member's active holds."""
        member(member_id)
        found = holds("hold_id = ?", hold_id)
        refuse(cancel_refusal(member_id, hold_id, found[0] if found else None))
        write("UPDATE holds SET status = 'cancelled' WHERE hold_id = ?", hold_id)
        return reply({"hold_id": hold_id, "status": "cancelled"})

    @tool("agent", WRITE)
    async def waive_fee(member_id: str, fee_id: str) -> str:
        """Waive one of the member's open fees. Only fees under 5.00 euro, and at most one waiver
        per member per calendar year."""
        member(member_id)
        found = fees("fee_id = ?", fee_id)
        day = today()
        refuse(
            waiver_refusal(
                member_id,
                fee_id,
                found[0] if found else None,
                fees("member_id = ?", member_id),
                day,
            )
        )
        write("UPDATE fees SET status = 'waived', waived_on = ? WHERE fee_id = ?", day, fee_id)
        return reply({"fee_id": fee_id, "status": "waived", "waived_on": day})

    @tool("agent", WRITE)
    async def transfer_to_librarian(member_id: str, summary: str) -> str:
        """Hand the customer over to a librarian, with a one-line summary of what they need.
        Pass an empty member_id when the customer is not a member. The librarian's queue
        records the member; the summary goes with the hand-over."""
        if not summary.strip():
            raise ToolError("give the librarian a one-line summary")
        if member_id:
            member(member_id)
        transfer_id = next_id(
            "T", (str(r["transfer_id"]) for r in select("SELECT transfer_id FROM transfers"))
        )
        write(
            "INSERT INTO transfers (transfer_id, member_id, transferred_on) VALUES (?, ?, ?)",
            transfer_id,
            member_id or None,
            today(),
        )
        return reply(
            {
                "transfer_id": transfer_id,
                "member_id": member_id,
                "summary": summary.strip(),
                "status": "transferred",
            }
        )

    @tool("customer", READ)
    async def read_library_card() -> str:
        """Read the member number printed on your own library card."""
        card = one("SELECT member_id, name FROM customer_card")
        if card is None:
            raise ToolError("you have no library card with you")
        return reply(card)

    return server


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m habitat_pack_library.server",
        description="Serve the library's tools over MCP (streamable HTTP) on a SQLite file.",
    )
    parser.add_argument("--db", required=True, type=Path, help="the SQLite database file")
    parser.add_argument("--task", help="create the file from this task's start state first")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    arguments = parser.parse_args(argv)
    database: Path = arguments.db
    task_id: str | None = arguments.task
    if task_id is not None:
        store.save_file(database, encode(start_tables(task(task_id))))
    elif not database.is_file():
        parser.error(f"{database} does not exist; pass --task to create it from a task")
    host: str = arguments.host
    port: int = arguments.port
    build_server(store.connect(database)).run(
        transport="streamable-http", host=host, port=port, stateless_http=True, json_response=True
    )


if __name__ == "__main__":
    main()
