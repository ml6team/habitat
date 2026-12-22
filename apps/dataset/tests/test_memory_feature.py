"""Step definitions for features/memory.feature (design note 159 §3 and §4, B159.57, B159.71
and B159.86): the `memory` server over the protocol, at its reading address, its writing
address and the lab agent's. The scenarios without a database are offline; the `docker` ones
use the throwaway Postgres."""

import hashlib
import json
from collections.abc import Iterator
from contextlib import ExitStack
from datetime import UTC, datetime
from typing import Any

import pytest
from psycopg.types.json import Jsonb
from pytest_bdd import given, parsers, scenarios, then, when
from starlette.testclient import TestClient

from habitat_dataset.__main__ import main
from habitat_dataset.shell.db import Database
from habitat_dataset.shell.memory import Memory
from habitat_dataset.shell.server import LAB_PATH, call, create_memory_app, writing_path

from .conftest import Loaded
from .pg import Environment
from .seeds import RUN, archive, seed_episode, seed_run

scenarios("memory.feature")

HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
    "mcp-protocol-version": "2025-06-18",
}
NOWHERE = Database("postgresql://nobody@127.0.0.1:1/none")
PATHS = {"reading": "/mcp", "writing": "/mcp/tracker", "lab": "/mcp/lab"}
WRITING_TOOLS = ("remember", "edit", "index", "report")
T1 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
T2 = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
T3 = datetime(2026, 12, 11, 11, 0, tzinfo=UTC)
OLD = "Before a plan change, verify the customer's identity."
NEW = "Before a plan change, confirm the account holder and read the fee back."
ABOUT = {"agent": "ava", "class": "skipped-check"}
RECORD = "sha256:diagnosis-1"
FIELDS = {
    "bank", "entry", "version", "about", "content", "written_by", "written_at", "from_record",
}  # fmt: skip
MEASURES = ("completion_rate", "wall_time", "tokens", "handovers")
# What each tool is called with when only an argument beside its own is being tried.
VALID: dict[str, dict[str, Any]] = {
    "read": {"bank": "agent"},
    "remember": {"bank": "agent", "entry": "e", "content": "text"},
    "edit": {"bank": "agent", "entry": "e", "content": "text"},
    "index": {},
    "report": {"scope": {}},
}
PRECEDENTS: tuple[tuple[str, str, dict[str, Any], str | None, datetime], ...] = (
    ("refund-outside-window", "A refund asked outside the window is refused; offer credit.",
     {"agent": "ava", "class": "refund"}, RECORD, T1),
    ("refund-window-policy", "The refund window is 30 days from delivery.", {"agent": "bo"},
     None, T2),
    ("parcel-lookup", "Look the parcel up before any refund.", {"agent": "ava"}, None, T3),
)  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.stack = ExitStack()
        self.client: TestClient | None = None
        self.environment: Environment | None = None
        self.loaded: Loaded | None = None
        self.now = T1
        self.answer: dict[str, Any] = {}
        self.error = ""
        self.listed: dict[str, list[dict[str, Any]]] = {}
        self.entry: dict[str, Any] = {}

    def serve(self, database: Database) -> None:
        app = create_memory_app(Memory(database, lambda: self.now))
        self.client = self.stack.enter_context(TestClient(app))

    def rpc(self, address: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self.client is not None
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        response = self.client.post(PATHS[address], json=body, headers=HEADERS)
        assert response.status_code == 200, response.text
        return response.json()["result"]

    def tools(self, address: str) -> list[dict[str, Any]]:
        self.listed[address] = self.rpc(address, "tools/list", {})["tools"]
        return self.listed[address]

    def ask(self, address: str, tool: str, **arguments: Any) -> dict[str, Any]:
        """A tool called over the protocol: its answer, or its refusal as a tool error."""
        result = self.rpc(address, "tools/call", {"name": tool, "arguments": arguments})
        said = result["content"][0]["text"]
        self.answer, self.error = {}, ""
        if result.get("isError"):
            assert said.startswith("Error: ")
            self.error = said
        else:
            self.answer = json.loads(said)
        return self.answer

    def rows(self, statement: str) -> list[tuple[Any, ...]]:
        assert self.environment is not None
        with self.environment.connect() as connection:
            return connection.execute(statement).fetchall()  # type: ignore[arg-type]


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    found = Ctx()
    with found.stack:
        yield found


def test_the_writing_path_names_who_it_is_given_to() -> None:
    assert PATHS["writing"] == writing_path("tracker")
    assert PATHS["lab"] == LAB_PATH


def test_the_writer_cannot_take_the_lab_agents_address(
    capsys: pytest.CaptureFixture[str],
) -> None:
    environ = {"HABITAT_DATABASE_URL": NOWHERE.url, "HABITAT_MEMORY_WRITER": "lab"}
    assert main(["serve", "memory"], environ=environ) == 2
    assert "HABITAT_MEMORY_WRITER" in capsys.readouterr().err


def test_the_memory_server_needs_its_one_address_and_a_writer_a_path_can_hold(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["serve", "memory"], environ={}) == 2
    assert "HABITAT_DATABASE_URL is not set" in capsys.readouterr().err
    environ = {"HABITAT_DATABASE_URL": NOWHERE.url, "HABITAT_MEMORY_WRITER": "../lab"}
    assert main(["serve", "memory"], environ=environ) == 2
    assert "HABITAT_MEMORY_WRITER" in capsys.readouterr().err


@given("a memory server")
def _(ctx: Ctx) -> None:
    ctx.serve(NOWHERE)


@given("a memory server on an environment's database")
def _(ctx: Ctx, lab: Environment) -> None:
    ctx.environment = lab
    ctx.serve(lab.database("tracker"))


@given("a memory server on the loaded export's database")
def _(ctx: Ctx, loaded: Loaded) -> None:
    ctx.loaded, ctx.environment = loaded, loaded.environment
    ctx.serve(loaded.environment.database("tracker"))


@when(parsers.parse("the tools of the {address} address are listed"))
def _(ctx: Ctx, address: str) -> None:
    ctx.answer = {"tools": [t["name"] for t in ctx.tools(address)]}


@then(parsers.parse('they are "{names}"'))
def _(ctx: Ctx, names: str) -> None:
    assert ctx.answer["tools"] == names.split(", ")


@when(parsers.parse('"{tool}" is called at the {address} address'))
def _(ctx: Ctx, tool: str, address: str) -> None:
    ctx.ask(address, tool, **VALID[tool])


@when(parsers.parse('the bank "{bank}" is read at the {address} address'))
def _(ctx: Ctx, bank: str, address: str) -> None:
    ctx.ask(address, "read", bank=bank)


@then(parsers.parse('the {address} address\'s read names the banks "{banks}"'))
def _(ctx: Ctx, address: str, banks: str) -> None:
    (read,) = ctx.tools(address)
    assert read["inputSchema"]["properties"]["bank"]["enum"] == banks.split(", ")


@then(parsers.parse('the entries that come are "{entries}"'))
def _(ctx: Ctx, entries: str) -> None:
    assert ctx.error == ""
    assert [e["entry"] for e in ctx.answer["entries"]] == entries.split(", ")


@then(parsers.parse("the answer is a refusal saying {words}"))
def _(ctx: Ctx, words: str) -> None:
    wanted = words.removeprefix("it ").replace('"', "'")
    assert wanted in ctx.error, ctx.error
    assert ctx.answer == {}


@when(parsers.parse('an entry is remembered in the bank "{bank}" at the writing address'))
def _(ctx: Ctx, bank: str) -> None:
    ctx.ask("writing", "remember", bank=bank, entry="e", content="text")


@then('no tool of either address has an argument "workspace", "environment", "sql" or "query"')
def _(ctx: Ctx) -> None:
    tools = [*ctx.tools("reading"), *ctx.tools("writing")]
    assert len(tools) == 6
    for tool in tools:
        assert tool["inputSchema"]["additionalProperties"] is False
        assert not {"workspace", "environment", "sql", "query"} & set(
            tool["inputSchema"]["properties"]
        )


@when(parsers.parse('"{tool}" is called at the writing address with the argument "{argument}"'))
def _(ctx: Ctx, tool: str, argument: str) -> None:
    ctx.ask("writing", tool, **VALID[tool], **{argument: "another"})


@when(parsers.parse('a report is asked for a scope naming "{name}"'))
def _(ctx: Ctx, name: str) -> None:
    ctx.ask("writing", "report", scope={"agent": "ava", name: "another"})


@when(
    parsers.parse(
        "an entry with a name of {size:d} characters is remembered at the writing address"
    )
)
def _(ctx: Ctx, size: int) -> None:
    ctx.ask("writing", "remember", bank="agent", entry="e" * size, content="text")


@when(
    parsers.parse(
        "an entry with a content of {size:d} characters is remembered at the writing address"
    )
)
def _(ctx: Ctx, size: int) -> None:
    ctx.ask("writing", "remember", bank="agent", entry="e", content="c" * size)


@when("an entry with no content is remembered at the writing address")
def _(ctx: Ctx) -> None:
    ctx.ask("writing", "remember", bank="agent", entry="e", content="")


def _remember(ctx: Ctx, bank: str, entry: str) -> None:
    ctx.ask("writing", "remember", bank=bank, entry=entry, content=OLD, about=ABOUT)


@given(parsers.parse('the entry "{entry}" remembered in the bank "{bank}"'))
def _(ctx: Ctx, entry: str, bank: str) -> None:
    ctx.now = T1
    _remember(ctx, bank, entry)
    assert ctx.answer == {
        "bank": bank, "entry": entry, "version": 1, "written_by": "tracker",
        "written_at": T1.isoformat(),
    }  # fmt: skip


@when(parsers.parse('the entry "{entry}" is remembered in the bank "{bank}" again'))
def _(ctx: Ctx, entry: str, bank: str) -> None:
    _remember(ctx, bank, entry)


@when(parsers.parse('the entry "{entry}" is edited in the bank "{bank}"'))
def _(ctx: Ctx, entry: str, bank: str) -> None:
    ctx.now = T2
    ctx.ask("writing", "edit", bank=bank, entry=entry, content=NEW)


@when("an entry is remembered from a record the environment does not hold")
def _(ctx: Ctx) -> None:
    ctx.ask(
        "writing", "remember", bank="agent", entry="from-nowhere", content=OLD,
        from_record="sha256:none",
    )  # fmt: skip


@then(parsers.parse('the bank "{bank}" holds one version of "{entry}" and nothing else'))
def _(ctx: Ctx, bank: str, entry: str) -> None:
    assert ctx.rows("SELECT bank, entry, version, content FROM harness.memory") == [
        (bank, entry, 1, OLD)
    ]


@when(
    parsers.parse('"remember" is called at the reading address with an entry for the bank "{bank}"')
)
def _(ctx: Ctx, bank: str) -> None:
    ctx.entry = {"bank": bank, "entry": "strategy-1", "content": "Diagnose before any plan."}
    ctx.ask("reading", "remember", **ctx.entry)


@then("the memory banks are empty")
def _(ctx: Ctx) -> None:
    assert ctx.rows("SELECT count(*) FROM harness.memory") == [(0,)]


@when("the same entry is remembered at the writing address")
def _(ctx: Ctx) -> None:
    ctx.now = T3
    ctx.ask("writing", "remember", **ctx.entry)


@then("it is written at version 1 by the tracker at the server's clock")
def _(ctx: Ctx) -> None:
    assert ctx.error == ""
    assert ctx.rows(
        "SELECT bank, entry, version, about, content, written_by, written_at, from_record "
        "FROM harness.memory"
    ) == [("lab_agent", "strategy-1", 1, {}, ctx.entry["content"], "tracker", T3, None)]


@then(parsers.parse("the answer says version {version:d}"))
def _(ctx: Ctx, version: int) -> None:
    assert ctx.error == ""
    assert (ctx.answer["version"], ctx.answer["written_at"]) == (version, T2.isoformat())


@then("the record keeps both versions, the earlier text unchanged")
def _(ctx: Ctx) -> None:
    assert ctx.rows(
        "SELECT version, content, about, written_by, written_at FROM harness.memory "
        "ORDER BY version"
    ) == [(1, OLD, ABOUT, "tracker", T1), (2, NEW, ABOUT, "tracker", T2)]


@then(
    parsers.parse(
        'reading the bank "{bank}" returns the entry once, at version 2 with the new text'
    )
)
def _(ctx: Ctx, bank: str) -> None:
    found = ctx.ask("reading", "read", bank=bank)["entries"]
    assert [(e["entry"], e["version"], e["content"]) for e in found] == [
        ("telco-checklist", 2, NEW)
    ]
    assert found[0]["about"] == ABOUT  # kept when an edit gives none


@then("a search for a word of the earlier text alone finds nothing")
def _(ctx: Ctx) -> None:
    assert ctx.ask("reading", "read", bank="agent", search="identity")["entries"] == []
    assert len(ctx.ask("reading", "read", bank="agent", search="fee holder")["entries"]) == 1


@given(parsers.parse('three entries remembered in the bank "{bank}" at three times'))
def _(ctx: Ctx, bank: str) -> None:
    assert ctx.environment is not None
    with ctx.environment.connect() as connection:
        connection.execute("INSERT INTO record.runs (run) VALUES (%s)", (RUN,))
        connection.execute(
            "INSERT INTO harness.records (record, kind, experiment, experiment_run, body, run, "
            "seq) VALUES (%s, 'diagnosis', 'exp', 1, %s, %s, 0)",
            (RECORD, Jsonb({}), RUN),
        )
    for entry, content, about, record, at in PRECEDENTS:
        ctx.now = at
        more = {} if record is None else {"from_record": record}
        ctx.ask("writing", "remember", bank=bank, entry=entry, content=content, about=about, **more)
        assert ctx.error == ""


@when(parsers.parse('the bank "{bank}" is read'))
def _(ctx: Ctx, bank: str) -> None:
    ctx.ask("reading", "read", bank=bank)


@then(
    "the three entries come newest first, each with its bank, entry, version, about, content, "
    "writer, time and record"
)
def _(ctx: Ctx) -> None:
    newest_first = list(reversed(PRECEDENTS))
    assert ctx.answer["entries"] == [
        {
            "bank": "precedents", "entry": entry, "version": 1, "about": about,
            "content": content, "written_by": "tracker", "written_at": at.isoformat(),
            "from_record": record,
        }
        for entry, content, about, record, at in newest_first
    ]  # fmt: skip
    assert all(set(e) == FIELDS for e in ctx.answer["entries"])
    assert (ctx.answer["kept"], ctx.answer["cut"]) == (3, False)


@when(parsers.parse('the bank "{bank}" is read for the words "{words}"'))
def _(ctx: Ctx, bank: str, words: str) -> None:
    ctx.ask("reading", "read", bank=bank, search=words)


@then("only the entries holding both words come")
def _(ctx: Ctx) -> None:
    assert [e["entry"] for e in ctx.answer["entries"]] == [
        "refund-window-policy", "refund-outside-window",
    ]  # fmt: skip


@when(parsers.parse('the bank "{bank}" is read about the agent "{agent}"'))
def _(ctx: Ctx, bank: str, agent: str) -> None:
    ctx.ask("reading", "read", bank=bank, about={"agent": agent})


@then("only the entries about that agent come")
def _(ctx: Ctx) -> None:
    assert [e["entry"] for e in ctx.answer["entries"]] == ["parcel-lookup", "refund-outside-window"]


@when(parsers.parse('the bank "{bank}" is read with a limit of {limit:d}'))
def _(ctx: Ctx, bank: str, limit: int) -> None:
    ctx.ask("reading", "read", bank=bank, limit=limit)


@then("one entry comes and the answer says it was cut")
def _(ctx: Ctx) -> None:
    assert [e["entry"] for e in ctx.answer["entries"]] == ["parcel-lookup"]
    assert (ctx.answer["kept"], ctx.answer["cut"]) == (1, True)
    assert "cut at 1 entries" in ctx.answer["note"]


@then("no entry comes")
def _(ctx: Ctx) -> None:
    assert ctx.error == ""
    assert ctx.answer["entries"] == []


@given(parsers.parse("a record with an archived episode of loop {loop:d} of an experiment"))
def _(ctx: Ctx, loop: int) -> None:
    assert ctx.environment is not None
    seed_run(ctx.environment)
    body = json.dumps(archive("t-learn"))
    digest = "sha256:" + hashlib.sha256(body.encode()).hexdigest()
    with ctx.environment.connect() as connection:
        seed_episode(connection, "t-learn", "pass")
        connection.execute(
            "INSERT INTO record.archives (digest, body, bytes) VALUES (%s, %s, %s)",
            (digest, body, len(body)),
        )
        connection.execute(
            "UPDATE record.episodes SET archive = %s WHERE episode = 'ep-t-learn'", (digest,)
        )
        connection.execute(
            "INSERT INTO record.experiment_runs (experiment, run, part, position) "
            "VALUES ('exp', %s, 'loop', %s)",
            (RUN, loop),
        )


@when(
    parsers.parse(
        '"index" is called at the writing address for experiment run {run:d} and loop {loop:d}'
    )
)
def _(ctx: Ctx, run: int, loop: int) -> None:
    ctx.ask("writing", "index", experiment_run=run, loop=loop)


@then(
    parsers.re(
        r"the answer says (?P<episodes>\d+) episodes? and (?P<rows>\d+) rows were added"
        r"(?:, all of loop (?P<loop>\d+))?"
    )
)
def _(ctx: Ctx, episodes: str, rows: str, loop: str | None) -> None:
    assert ctx.error == ""
    assert (ctx.answer["episodes"], ctx.answer["rows"]) == (int(episodes), int(rows))
    assert ctx.answer["experiment_run"] == 1
    wanted = {"episodes": int(episodes), "rows": int(rows)} if loop else {"episodes": 0, "rows": 0}
    assert (ctx.answer["loop"], ctx.answer["of_loop"]) == (2, wanted)


@then(
    parsers.parse("the index's rows carry the experiment, experiment run {run:d} and loop {loop:d}")
)
def _(ctx: Ctx, run: int, loop: int) -> None:
    assert ctx.rows(
        "SELECT ordinal, experiment, experiment_run, loop FROM harness.interactions "
        "ORDER BY ordinal"
    ) == [(n, "exp", run, loop) for n in range(3)]


@when(parsers.parse('a report is asked for the agent "{agent}"'))
def _(ctx: Ctx, agent: str) -> None:
    ctx.ask("writing", "report", scope={"agent": agent})


@then(
    "each partition has its completion rate, wall time, tokens and hand-overs, each with its count"
)
def _(ctx: Ctx) -> None:
    assert ctx.error == ""
    assert set(ctx.answer) == {"scope", "unit", "learning", "held_out", "note"}
    assert (ctx.answer["scope"], ctx.answer["unit"]) == ({"agent": "billing-agent"}, "step")
    for partition in ("learning", "held_out"):
        figures = ctx.answer[partition]
        assert tuple(figures) == MEASURES
        assert all(f["cases"] >= 5 and f["units"] >= f["cases"] for f in figures.values())
        assert 0 <= figures["completion_rate"]["rate"] <= 1
        assert figures["wall_time"]["mean_seconds"] > 0
        assert figures["tokens"]["input_tokens"] > 0
        assert figures["handovers"]["to_person"] == 0


@then("the figures are the metrics server's for the same agent")
def _(ctx: Ctx) -> None:
    assert ctx.loaded is not None
    measurer = ctx.loaded.environment.database("measurer")
    for partition in ("learning", "held_out"):
        for name in MEASURES:
            asked = {"name": name, "where": {"agent": "billing-agent"}, "partition": partition}
            (group,) = call(measurer, "metrics", "measure", asked)["groups"]
            assert ctx.answer[partition][name] == group


@when("a report is asked for an agent the record does not hold")
def _(ctx: Ctx) -> None:
    ctx.ask("writing", "report", scope={"agent": "nobody"})


@then("every figure is left out and the answer says why")
def _(ctx: Ctx) -> None:
    assert ctx.error == ""
    for partition in ("learning", "held_out"):
        assert ctx.answer[partition] == dict.fromkeys(MEASURES)
    assert "No figures for learning and held_out" in ctx.answer["note"]
    assert "fewer than 5 cases" in ctx.answer["note"]
