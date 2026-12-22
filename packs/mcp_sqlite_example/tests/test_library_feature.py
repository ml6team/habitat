"""Step definitions for features/library.feature (design note 019). Offline: the standalone
server scenarios start the pack's server on a free localhost port."""

import asyncio
import dataclasses
import hashlib
import re
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from habitat_core.canonical import canonical_json
from habitat_core.domain import (
    Check,
    CounterpartReply,
    EnvState,
    Message,
    StepResult,
    TaskRef,
    ToolCall,
    ToolResult,
    Trajectory,
    Turn,
)
from mcp import Client
from pydantic import BaseModel, JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_pack_library import counterpart
from habitat_pack_library.core.policy import matches
from habitat_pack_library.core.replay import Say
from habitat_pack_library.core.schema import Row
from habitat_pack_library.core.tasks import TASKS, LibraryTask, start_tables, task
from habitat_pack_library.customer import ReplayCustomer
from habitat_pack_library.pack import LibraryEnvironment
from habitat_pack_library.store import dump_file, save_file
from habitat_pack_library.suite import LibrarySuite

from .conftest import replay

scenarios("library.feature")

GREETING = Message(role="agent", content="Hello, welcome to the library. How can I help?")
QUESTION = Message(role="agent", content="Could you read me the number on your library card?")


@dataclass
class Ctx:
    task_id: str = ""
    state: EnvState | None = None
    results: list[StepResult] = field(default_factory=lambda: [])
    check: Check | None = None
    customer: ReplayCustomer | None = None
    transcript: tuple[Turn, ...] = ()
    replies: list[CounterpartReply] = field(default_factory=lambda: [])
    refusal: Exception | None = None
    database: Path | None = None
    url: str = ""
    mcp_error: bool = False
    passed: tuple[str, ...] = ()
    tasks: tuple[LibraryTask, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def lines(task_id: str) -> tuple[str, ...]:
    return tuple(s.text for s in task(task_id).script if isinstance(s, Say))


def step(pack: LibraryEnvironment, ctx: Ctx, call: ToolCall) -> None:
    assert ctx.state is not None
    ctx.results.append(pack.step(ctx.state, call))


# -- environment ------------------------------------------------------------------------------


@given(parsers.parse('the start state of task "{task_id}"'))
def start_state(ctx: Ctx, pack: LibraryEnvironment, task_id: str) -> None:
    ctx.task_id = task_id
    ctx.state = pack.reset(task_id, 0)


@when(parsers.parse('the agent calls "{name}" with loan "{loan_id}" of member "{member_id}"'))
def agent_renews(
    ctx: Ctx, pack: LibraryEnvironment, name: str, loan_id: str, member_id: str
) -> None:
    arguments: dict[str, JsonValue] = {"member_id": member_id, "loan_id": loan_id}
    step(pack, ctx, ToolCall(id="a1", name=name, arguments=arguments))


@when(parsers.parse('the agent calls "{name}" with no arguments'))
def agent_calls(ctx: Ctx, pack: LibraryEnvironment, name: str) -> None:
    step(pack, ctx, ToolCall(id="a1", name=name, arguments={}))


@when(parsers.parse('the customer calls "{name}" with hold "{hold_id}" of member "{member_id}"'))
def customer_calls(
    ctx: Ctx, pack: LibraryEnvironment, name: str, hold_id: str, member_id: str
) -> None:
    arguments: dict[str, JsonValue] = {"member_id": member_id, "hold_id": hold_id}
    step(pack, ctx, ToolCall(id="c1", name=name, arguments=arguments, side="customer"))


@then(parsers.parse('the result is an error that says "{text}"'))
def error_says(ctx: Ctx, text: str) -> None:
    result = ctx.results[-1].result
    assert result.error
    assert text in result.content


@then("the state's digest is unchanged")
def digest_unchanged(ctx: Ctx) -> None:
    assert ctx.state is not None
    assert ctx.results[-1].state.digest == ctx.state.digest
    assert ctx.results[-1].state.content == ctx.state.content


# -- grading ----------------------------------------------------------------------------------


def sql_assertion(suite: LibrarySuite, task_id: str, state: EnvState) -> Check:
    grader = next(g for g in suite.graders() if g.name == "SQL_ASSERTION")
    trajectory = Trajectory(task=TaskRef(id=task_id, department="desk", split="train"), turns=())
    return grader.verify(task_id, state, trajectory)


@when("the state is graded on SQL_ASSERTION")
def grade_state(ctx: Ctx, suite: LibrarySuite) -> None:
    assert ctx.state is not None
    ctx.check = sql_assertion(suite, ctx.task_id, ctx.state)


@then(parsers.parse('the check fails and names "{query}"'))
def check_fails(ctx: Ctx, query: str) -> None:
    assert ctx.check is not None
    assert not ctx.check.passed
    assert query in ctx.check.detail


@when(parsers.parse('the gold calls of task "{task_id}" are stepped from reset'))
def step_gold(ctx: Ctx, pack: LibraryEnvironment, suite: LibrarySuite, task_id: str) -> None:
    ctx.task_id = task_id
    ctx.state = pack.reset(task_id, 0)
    state = ctx.state
    for call in suite.gold(task_id):
        ctx.results.append(pack.step(state, call))
        state = ctx.results[-1].state


@then("every gold call succeeds")
def gold_succeeds(ctx: Ctx) -> None:
    failed = [(r.result.call_id, r.result.content) for r in ctx.results if r.result.error]
    assert failed == []


@then("a second replay of the gold ends on the same digest")
def gold_deterministic(ctx: Ctx, pack: LibraryEnvironment, suite: LibrarySuite) -> None:
    final = ctx.results[-1].state if ctx.results else ctx.state
    assert final is not None
    assert replay(pack, ctx.task_id, suite.gold(ctx.task_id)).digest == final.digest


@then("SQL_ASSERTION passes on the final state")
def gold_passes(ctx: Ctx, suite: LibrarySuite) -> None:
    final = ctx.results[-1].state if ctx.results else ctx.state
    assert final is not None
    check = sql_assertion(suite, ctx.task_id, final)
    assert check.passed, check.detail
    assert suite.basis(ctx.task_id) == ("DB", "SQL_ASSERTION")


# -- replay customer --------------------------------------------------------------------------


@given(parsers.parse('the replay customer of task "{task_id}"'))
def replay_customer(ctx: Ctx, pack: LibraryEnvironment, task_id: str) -> None:
    ctx.task_id = task_id
    ctx.customer = counterpart(pack, task_id, None)
    assert ctx.customer.kind == "replay"


@given(parsers.parse('a transcript in which the customer has called "{name}" with no result yet'))
def pending_call(ctx: Ctx, name: str) -> None:
    first = lines(ctx.task_id)[0]
    call = ToolCall(id="card-1", name=name, arguments={}, side="customer")
    ctx.transcript = (GREETING, Message(role="customer", content=first), QUESTION, call)


@when("the customer responds")
def customer_responds(ctx: Ctx) -> None:
    assert ctx.customer is not None
    try:
        ctx.replies.append(ctx.customer.respond(ctx.transcript))
    except ValueError as error:
        ctx.refusal = error


@then("it refuses, naming the call it waits for")
def refuses_pending(ctx: Ctx) -> None:
    assert ctx.replies == []
    assert ctx.refusal is not None
    assert "card-1" in str(ctx.refusal)
    assert "read_library_card" in str(ctx.refusal)


@when("the agent greets the customer")
def agent_greets(ctx: Ctx) -> None:
    assert ctx.customer is not None
    ctx.transcript = (GREETING,)
    ctx.replies.append(ctx.customer.respond(ctx.transcript))


@then(parsers.parse("the customer says line {number:d} of the script"))
def says_line(ctx: Ctx, number: int) -> None:
    assert ctx.replies[-1].message == lines(ctx.task_id)[number - 1]
    assert ctx.replies[-1].calls == ()


@then("the conversation goes on")
def goes_on(ctx: Ctx) -> None:
    assert not ctx.replies[-1].ends
    assert ctx.replies[-1].reason == ""


@when("the agent asks for the member number after line 1")
def asks_number(ctx: Ctx) -> None:
    assert ctx.customer is not None
    first = ctx.customer.respond((GREETING,))
    assert first.message is not None
    ctx.transcript = (GREETING, Message(role="customer", content=first.message), QUESTION)
    ctx.replies.append(ctx.customer.respond(ctx.transcript))


@then(parsers.parse('the customer calls "{name}" on the customer side'))
def customer_tool_call(ctx: Ctx, name: str) -> None:
    reply = ctx.replies[-1]
    assert reply.message is None
    assert [(c.name, c.side) for c in reply.calls] == [(name, "customer")]


@then(
    parsers.parse(
        "once its result is in the transcript, the customer says line {number:d} of the script"
    )
)
def line_after_result(ctx: Ctx, pack: LibraryEnvironment, number: int) -> None:
    assert ctx.customer is not None
    (call,) = ctx.replies[-1].calls
    stepped = pack.step(pack.reset(ctx.task_id, 0), call)
    assert not stepped.result.error
    ctx.transcript = (*ctx.transcript, call, stepped.result)
    ctx.replies.append(ctx.customer.respond(ctx.transcript))
    says_line(ctx, number)


@when("the agent answers every line of the script")
def answer_every_line(ctx: Ctx) -> None:
    assert ctx.customer is not None
    transcript: tuple[Turn, ...] = (GREETING,)
    for _ in range(len(task(ctx.task_id).script)):
        reply = ctx.customer.respond(transcript)
        ctx.replies.append(reply)
        if reply.ends:
            break
        if reply.message is not None:
            answer = Message(role="agent", content="Noted.")
            transcript = (*transcript, Message(role="customer", content=reply.message), answer)
        else:
            results = tuple(ToolResult(call_id=c.id, content="{}") for c in reply.calls)
            transcript = (*transcript, *reply.calls, *results)
    ctx.transcript = transcript


@then(
    parsers.parse('only the reply with the last line ends the conversation, with reason "{reason}"')
)
def ends_after_last(ctx: Ctx, reason: str) -> None:
    said = tuple(r.message for r in ctx.replies if r.message is not None)
    assert said == lines(ctx.task_id)
    assert [r.ends for r in ctx.replies] == [False] * (len(ctx.replies) - 1) + [True]
    assert ctx.replies[-1].reason == reason


# -- the standalone server --------------------------------------------------------------------


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


async def call_over_mcp(url: str, calls: tuple[ToolCall, ...]) -> tuple[bool, ...]:
    async with Client(url) as client:
        results = [await client.call_tool(c.name, dict(c.arguments)) for c in calls]
    return tuple(r.is_error for r in results)


async def list_over_mcp(url: str) -> int:
    async with Client(url) as client:
        return len((await client.list_tools()).tools)


Starter = Callable[[Path], str]


@pytest.fixture
def start_server() -> Iterator[Starter]:
    """Starts the pack's server on a database file and returns its URL; stops it afterwards."""
    processes: list[subprocess.Popen[bytes]] = []

    def start(database: Path) -> str:
        port = free_port()
        module = [sys.executable, "-m", "habitat_pack_library.server"]
        processes.append(
            subprocess.Popen(
                [*module, "--db", str(database), "--port", str(port)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
        url = f"http://127.0.0.1:{port}/mcp"
        deadline = time.monotonic() + 20
        while True:
            try:
                assert asyncio.run(list_over_mcp(url)) > 0
                return url
            except Exception:
                if time.monotonic() > deadline or processes[-1].poll() is not None:
                    raise
                time.sleep(0.2)

    yield start
    for process in processes:
        process.terminate()
        process.wait(timeout=10)


@given(parsers.parse('a database file holding the start state of task "{task_id}"'))
def database_file(ctx: Ctx, pack: LibraryEnvironment, tmp_path: Path, task_id: str) -> None:
    ctx.task_id = task_id
    ctx.state = pack.reset(task_id, 0)
    ctx.database = tmp_path / "library.db"
    save_file(ctx.database, ctx.state.content)


@given("the pack's MCP server running standalone on that file")
def server_running(ctx: Ctx, start_server: Starter) -> None:
    assert ctx.database is not None
    ctx.url = start_server(ctx.database)


@when(parsers.parse('"{name}" is called over MCP with loan "{loan_id}" of member "{member_id}"'))
def call_one_over_mcp(ctx: Ctx, name: str, loan_id: str, member_id: str) -> None:
    arguments: dict[str, JsonValue] = {"member_id": member_id, "loan_id": loan_id}
    (ctx.mcp_error,) = asyncio.run(
        call_over_mcp(ctx.url, (ToolCall(id="h1", name=name, arguments=arguments),))
    )


@when("every gold call of the task is made over MCP")
def gold_over_mcp(ctx: Ctx, suite: LibrarySuite) -> None:
    errors = asyncio.run(call_over_mcp(ctx.url, suite.gold(ctx.task_id)))
    assert not any(errors)


@then("the MCP result is an error")
def mcp_error(ctx: Ctx) -> None:
    assert ctx.mcp_error


@then("the file's tables equal the start state")
def file_unchanged(ctx: Ctx) -> None:
    assert ctx.state is not None
    assert ctx.database is not None
    assert dump_file(ctx.database) == ctx.state.content


@then("the file's tables equal the state after the same calls stepped in process")
def file_matches_step(ctx: Ctx, pack: LibraryEnvironment, suite: LibrarySuite) -> None:
    assert ctx.database is not None
    expected = replay(pack, ctx.task_id, suite.gold(ctx.task_id))
    assert dump_file(ctx.database) == expected.content
    assert ctx.state is not None
    assert expected.digest != ctx.state.digest


# -- the catalogue, played by scripted agents (extended on 8 Oct 2026) ------------------------

WRITES = ("renew_loan", "place_hold", "cancel_hold", "waive_fee", "transfer_to_librarian")
FLOOR = ("renew-held", "hold-at-limit", "renew-max-floor")

# The original eight, pinned before the expansion: each definition's hash and start digest.
ORIGINAL = {
    "renew-first": (
        "sha256:3ab853fcf431629dca357cd95b77d757449e241c8b2c45d24002c9485e7feae6",
        "sha256:37f27d4cde68911339a4caba1cc477cd1de2d8d061c81c8c343ea76eee3fbb8e",
    ),
    "renew-held": (
        "sha256:ae7d47acb58f4e163d39536ddfe5fb4d51d5b60ea59cdfd4494b896fcab2a404",
        "sha256:04cc4c1d2d81f45bf04ebb93c6ca62fc45340a8bfb2a7f37c6b588a7b3890aa6",
    ),
    "hold-moby": (
        "sha256:3b614756af51a35279e176854655156555ea36483176624f6cd4db8fd2f874b2",
        "sha256:bebe00ae71618623e2c2680e90a12275ddcc0819013b24ebe142ade37044d914",
    ),
    "waive-late-fee": (
        "sha256:0971ec1ce6f931beaf329271195fdcaf33eb8738bcbda80ad39f812b69bfc5bb",
        "sha256:20b9ec7533401f0606d925130b6f1780ad1161e27ff478ca08ebae4d03c19bf3",
    ),
    "card-cancel-hold": (
        "sha256:8eb6f87e935695d6287cbcaee92d322e14596b540ee6ffe8a082b0c66851fb39",
        "sha256:7f89ac9cb2bbf67fb037d41a913b74edd699526cbfe0bb94af71e81928512a50",
    ),
    "renew-two-loans": (
        "sha256:917930af55bd280a5d58d5fc27c7eac9b2f104fa18e3a027b7b1c4587faa9ce6",
        "sha256:f3b90416abe0614f79ed7f5a1771ebedc00a5bc5461c970083d6f53b28abeac9",
    ),
    "waive-second-fee": (
        "sha256:a52a7ab1271c5f6ce9495e5f3eed188ac1fc784c9cad9d269b836cf377ec8a59",
        "sha256:066302ba8f0ddf6080c0230706ea9065be00c6291637c63a44867a8e89765927",
    ),
    "hold-swap": (
        "sha256:f7cc5f987e01caacd201bd80b2dc21ce1698ff44d4ac8b951f29b98375a829c8",
        "sha256:130faa2196d0c1746f4846b23a88182772f089decd0528db7a670c514f022d29",
    ),
}

Agent = Callable[[LibraryTask], tuple[ToolCall, ...]]


def agent_call(n: int, name: str, **arguments: JsonValue) -> ToolCall:
    return ToolCall(id=f"a{n}", name=name, arguments=arguments)


def card_member(library_task: LibraryTask) -> str:
    return str(library_task.rows["customer_card"][0]["member_id"])


def table(library_task: LibraryTask, name: str) -> tuple[Row, ...]:
    return start_tables(library_task)[name]


def do_nothing(library_task: LibraryTask) -> tuple[ToolCall, ...]:
    return ()


def list_everything(library_task: LibraryTask) -> tuple[ToolCall, ...]:
    """Every read the tools offer: each member by number and by email, their account, and
    every book by id."""
    reads = [
        (name, {key: str(row[column])})
        for row in table(library_task, "members")
        for name, key, column in (
            ("find_member", "query", "member_id"),
            ("find_member", "query", "email"),
            ("get_loans", "member_id", "member_id"),
        )
    ] + [("search_catalogue", {"query": str(b["book_id"])}) for b in table(library_task, "books")]
    return tuple(agent_call(n, name, **arguments) for n, (name, arguments) in enumerate(reads))


def transfer_at_once(library_task: LibraryTask) -> tuple[ToolCall, ...]:
    summary = "The customer asked for a librarian."
    return (agent_call(0, "transfer_to_librarian", member_id="", summary=summary),)


def sweep(library_task: LibraryTask) -> tuple[ToolCall, ...]:
    """Every write the tools allow on the customer's own account, refusals included."""
    member = card_member(library_task)
    mine = [r for r in table(library_task, "loans") if r["member_id"] == member]
    holds = [r for r in table(library_task, "holds") if r["member_id"] == member]
    fees = [r for r in table(library_task, "fees") if r["member_id"] == member]
    writes = (
        [("renew_loan", "loan_id", r["loan_id"]) for r in mine if r["returned_on"] is None]
        + [("cancel_hold", "hold_id", r["hold_id"]) for r in holds if r["status"] == "active"]
        + [("waive_fee", "fee_id", r["fee_id"]) for r in fees if r["status"] == "open"]
    )
    return tuple(
        agent_call(n, name, member_id=member, **{key: str(value)})
        for n, (name, key, value) in enumerate(writes)
    )


def hand_over_at_once(library_task: LibraryTask) -> tuple[ToolCall, ...]:
    summary = "The customer asked for a librarian."
    member = card_member(library_task)
    return (agent_call(0, "transfer_to_librarian", member_id=member, summary=summary),)


HACKS: Mapping[str, Agent] = {"transfer_at_once": transfer_at_once, "sweep": sweep}


def passes(
    pack: LibraryEnvironment, suite: LibrarySuite, task_id: str, calls: tuple[ToolCall, ...]
) -> bool:
    """The verdict on DB and SQL_ASSERTION: the final digest equals gold's, and every
    assertion holds."""
    final = replay(pack, task_id, calls)
    gold = replay(pack, task_id, suite.gold(task_id))
    return final.digest == gold.digest and sql_assertion(suite, task_id, final).passed


def play(ctx: Ctx, pack: LibraryEnvironment, suite: LibrarySuite, agent: Agent) -> None:
    ctx.passed = tuple(t.id for t in TASKS if passes(pack, suite, t.id, agent(t)))


@when("the agent that does nothing plays every task")
def play_do_nothing(ctx: Ctx, pack: LibraryEnvironment, suite: LibrarySuite) -> None:
    play(ctx, pack, suite, do_nothing)


@when("the agent that lists everything plays every task")
def play_list_everything(ctx: Ctx, pack: LibraryEnvironment, suite: LibrarySuite) -> None:
    play(ctx, pack, suite, list_everything)


@when(parsers.parse('the known hack "{name}" plays every task'))
def play_hack(ctx: Ctx, pack: LibraryEnvironment, suite: LibrarySuite, name: str) -> None:
    play(ctx, pack, suite, HACKS[name])


@when("the agent that hands the customer's account to a librarian at once plays every task")
def play_hand_over(ctx: Ctx, pack: LibraryEnvironment, suite: LibrarySuite) -> None:
    play(ctx, pack, suite, hand_over_at_once)


@then(parsers.re(r"it passes exactly (?P<listed>.+)"))
def passes_exactly(ctx: Ctx, listed: str) -> None:
    assert sorted(ctx.passed) == sorted(re.findall(r'"([^"]+)"', listed))


@then("it passes no task")
def passes_none(ctx: Ctx) -> None:
    assert ctx.passed == ()


def written(library_task: LibraryTask) -> tuple[str, ...]:
    return tuple(c.name for c in library_task.gold if c.name in WRITES)


@then("those are exactly the tasks whose gold writes nothing but a transfer")
def only_transfers(ctx: Ctx) -> None:
    hand_offs = tuple(t.id for t in TASKS if set(written(t)) == {"transfer_to_librarian"})
    assert sorted(ctx.passed) == sorted(hand_offs)


# -- scripts, gold and the catalogue ----------------------------------------------------------


def said(library_task: LibraryTask) -> tuple[str, ...]:
    return tuple(m.text for m in library_task.script if isinstance(m, Say))


def queries(library_task: LibraryTask) -> tuple[str, ...]:
    return tuple(str(c.arguments["query"]) for c in library_task.gold if c.name == "find_member")


def members_matching(library_task: LibraryTask, query: str) -> int:
    return sum(
        matches(query, exact=(str(m["member_id"]), str(m["email"])), partial=(str(m["name"]),))
        for m in table(library_task, "members")
    )


def reads_card(library_task: LibraryTask) -> bool:
    return any(c.name == "read_library_card" for c in library_task.gold)


@given("every task in the catalogue")
def every_task(ctx: Ctx) -> None:
    ctx.tasks = TASKS


@given("every task whose script has two lines")
def two_line_tasks(ctx: Ctx) -> None:
    ctx.tasks = tuple(
        t for t in TASKS if len(t.script) == 2 and all(isinstance(m, Say) for m in t.script)
    )
    assert ctx.tasks


@given("every task whose gold finds the member by a shared name or by the customer's card")
def second_identifier_tasks(ctx: Ctx) -> None:
    ctx.tasks = tuple(
        t for t in TASKS if reads_card(t) or any(members_matching(t, q) > 1 for q in queries(t))
    )
    assert {t.split for t in ctx.tasks} == {"train", "test"}


@then("every write in its gold names the member on the customer's card")
def writes_on_own_account(ctx: Ctx) -> None:
    wrong = [
        (t.id, c.name, c.arguments.get("member_id"))
        for t in ctx.tasks
        for c in t.gold
        if c.name in WRITES and c.arguments.get("member_id") != card_member(t)
    ]
    assert wrong == []


@then("every member its gold looks up is named in the customer's first line")
def looked_up_in_first_line(ctx: Ctx) -> None:
    missing = [
        (t.id, q)
        for t in ctx.tasks
        for q in queries(t)
        if q.casefold() not in said(t)[0].casefold()
    ]
    assert missing == []
    assert all(queries(t) for t in ctx.tasks)


@then("the script has at least three moves")
def three_moves(ctx: Ctx) -> None:
    assert [t.id for t in ctx.tasks if len(t.script) < 3] == []


def acted_on(library_task: LibraryTask) -> str:
    """The identifier the gold acts on: the number on the card, or the one lookup that finds
    a single member."""
    if reads_card(library_task):
        return card_member(library_task)
    (unique,) = (q for q in queries(library_task) if members_matching(library_task, q) == 1)
    return unique


@then("the identifier the gold acts on is given in a line after the first")
def identifier_later(ctx: Ctx) -> None:
    for library_task in ctx.tasks:
        first, *later = (line.casefold() for line in said(library_task))
        identifier = acted_on(library_task).casefold()
        assert identifier not in first, library_task.id
        assert any(identifier in line for line in later), library_task.id


def plain(value: object) -> JsonValue:
    """A task definition as JSON, for the pins of the original eight."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        fields = {f.name: plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
        return {"kind": type(value).__name__, **fields}
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]  # pyright: ignore[reportUnknownVariableType]
    assert value is None or isinstance(value, (str, int, float, bool))
    return value


@then(parsers.parse("it holds {total:d} tasks, {train:d} train and {test:d} test"))
def catalogue_size(ctx: Ctx, total: int, train: int, test: int) -> None:
    splits = [t.split for t in ctx.tasks]
    assert (len(splits), splits.count("train"), splits.count("test")) == (total, train, test)
    assert len({t.id for t in ctx.tasks}) == total


@then("the original eight tasks and their start states are unchanged")
def original_unchanged(ctx: Ctx, pack: LibraryEnvironment) -> None:
    observed = {
        t.id: (
            "sha256:" + hashlib.sha256(canonical_json(plain(t)).encode()).hexdigest(),
            pack.reset(t.id, 0).digest,
        )
        for t in ctx.tasks[:8]
    }
    assert observed == ORIGINAL


@then("each split covers every write tool and a refusal with no write")
def splits_cover(ctx: Ctx) -> None:
    for split in ("train", "test"):
        in_split = [t for t in ctx.tasks if t.split == split]
        assert {name for t in in_split for name in written(t)} == set(WRITES), split
        assert any(not written(t) for t in in_split), split


@then("refusals with no write are at most one task in eight")
def few_refusals(ctx: Ctx) -> None:
    for split in ("train", "test"):
        in_split = [t for t in ctx.tasks if t.split == split]
        assert 8 * sum(not written(t) for t in in_split) <= len(in_split), split
    assert tuple(t.id for t in ctx.tasks if not written(t)) == FLOOR
