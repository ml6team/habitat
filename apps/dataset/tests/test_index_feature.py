"""Step definitions for features/index.feature (design note 159, B159.31)."""

import hashlib
import json
from dataclasses import replace
from typing import Any

import pytest
from pytest_bdd import given, scenarios, then, when

from habitat_dataset.core.index import Interaction, ToolSpan, interactions
from habitat_dataset.shell.index import index_record
from habitat_dataset.shell.load import write_interactions

from .pg import Environment
from .seeds import RUN, archive, place, rows_of, seed_episode, seed_run, trace_of

scenarios("index.feature")


class Ctx:
    def __init__(self) -> None:
        self.archive: dict[str, Any] = {}
        self.spans: list[ToolSpan] = []
        self.rows: tuple[Interaction, ...] = ()
        self.added: list[int] = []
        self.lab: Environment | None = None
        self.passes: list[tuple[int, int]] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _archive(*turns: dict[str, Any]) -> dict[str, Any]:
    return {"episode_id": "ep-1", "agent": "ava", "record": {"transcript": list(turns)}}


def _call(call_id: str, tool: str = "find_parcel") -> dict[str, Any]:
    return {"kind": "call", "id": call_id, "name": tool, "side": "agent", "arguments": {"n": 1}}


@given("an archive whose transcript opens with a message of the system")
def _(ctx: Ctx) -> None:
    ctx.archive = _archive(
        {"kind": "message", "role": "system", "content": "POLICY TEXT"},
        {"kind": "message", "role": "customer", "content": "Hello"},
    )


@given("an archive with two calls of one tool")
def _(ctx: Ctx) -> None:
    ctx.archive = _archive(
        {"kind": "message", "role": "customer", "content": "Hello"},
        _call("c1"),
        {"kind": "result", "call_id": "c1", "content": "one"},
        _call("c2"),
        {"kind": "result", "call_id": "c2", "content": "two"},
    )


@given(
    "an archive with a customer's message, the agent's message, a failed tool call and its answer"
)
def _(ctx: Ctx) -> None:
    ctx.archive = _archive(
        {"kind": "message", "role": "customer", "content": "Where is my parcel?"},
        {"kind": "message", "role": "agent", "content": "Let me look."},
        _call("c1"),
        {"kind": "result", "call_id": "c1", "content": "Error: no such parcel", "error": True},
        {"kind": "message", "role": "agent", "content": "I cannot find it."},
    )


@given("a trace holding one span of that tool")
def _(ctx: Ctx) -> None:
    ctx.spans = [ToolSpan("aaaaaaaaaaaaaaaa", "find_parcel")]


@when("the archive is indexed at its place")
def _(ctx: Ctx) -> None:
    ctx.rows = interactions(ctx.archive, place("t-learn"), ctx.spans)


@then("no row holds the system's message")
def _(ctx: Ctx) -> None:
    assert [r.content for r in ctx.rows] == ["Hello"]
    assert ctx.rows[0].ordinal == 0


@then("no row has a span id")
def _(ctx: Ctx) -> None:
    assert len(ctx.rows) == 3
    assert all(r.span_id is None for r in ctx.rows)


@then("the rows are the customer's message, the agent's message, the tool call and the answer")
def _(ctx: Ctx) -> None:
    found = [(r.kind, r.speaker) for r in ctx.rows]
    assert found == [
        ("message", "customer"),
        ("message", "agent"),
        ("tool_call", "tool"),
        ("message", "agent"),
    ]
    assert [r.ordinal for r in ctx.rows] == [0, 1, 2, 3]


@then("every row has the episode's trace id and its place")
def _(ctx: Ctx) -> None:
    at = place("t-learn")
    for row in ctx.rows:
        assert row.trace_id == trace_of("ep-t-learn")
        assert (row.run, row.case_id, row.episode, row.step) == (RUN, at.case_id, at.episode, 0)
        assert (row.experiment, row.experiment_run, row.loop) == ("exp", 1, 1)
        assert row.department == "desk"
        assert row.at == at.at


@then(
    "the tool call's row has the tool, its arguments and result, the span id and is marked failed"
)
def _(ctx: Ctx) -> None:
    call = ctx.rows[2]
    assert call.tool == "find_parcel"
    assert call.agent == "ava"
    assert call.content == 'find_parcel {"n": 1}\nError: no such parcel'
    assert call.span_id == "aaaaaaaaaaaaaaaa"
    assert call.failed
    assert not any(r.failed for r in ctx.rows if r is not call)


@then("the tool call is in the turn of the agent's message before it")
def _(ctx: Ctx) -> None:
    assert [r.turn for r in ctx.rows] == [1, 2, 2, 3]


@given("a record with an episode in the learning partition")
def _(ctx: Ctx, lab: Environment) -> None:
    ctx.lab = lab
    seed_run(lab)
    with lab.connect() as connection:
        seed_episode(connection, "t-learn", "pass")
    assert archive("t-learn")["episode_id"] == "ep-t-learn"


@when("its archive's rows are written to the index twice as the tracker")
def _(ctx: Ctx) -> None:
    assert ctx.lab is not None
    rows = rows_of("t-learn")
    for _ in range(2):
        with ctx.lab.connect("tracker") as connection:
            ctx.added.append(write_interactions(connection, rows))
    # A row that differs only in its content is the same row: nothing is added or changed.
    with ctx.lab.connect("tracker") as connection:
        ctx.added.append(write_interactions(connection, [replace(rows[0], content="other")]))
    ctx.rows = rows


@then("the index holds each row once")
def _(ctx: Ctx) -> None:
    assert ctx.lab is not None
    assert ctx.added == [3, 0, 0]
    with ctx.lab.connect() as connection:
        found = connection.execute(
            "SELECT ordinal, kind, speaker, content, span_id, trace_id FROM harness.interactions "
            "ORDER BY ordinal"
        ).fetchall()
    assert found == [
        (r.ordinal, r.kind, r.speaker, r.content, r.span_id, r.trace_id) for r in ctx.rows
    ]


@given("the episode's archive is in the record")
def _(ctx: Ctx) -> None:
    assert ctx.lab is not None
    body = json.dumps(archive("t-learn"))
    digest = "sha256:" + hashlib.sha256(body.encode()).hexdigest()
    with ctx.lab.connect() as connection:
        connection.execute(
            "INSERT INTO record.archives (digest, body, bytes) VALUES (%s, %s, %s)",
            (digest, body, len(body)),
        )
        connection.execute(
            "UPDATE record.episodes SET archive = %s WHERE episode = 'ep-t-learn'", (digest,)
        )


@when("the record is indexed twice as the tracker")
def _(ctx: Ctx) -> None:
    assert ctx.lab is not None
    ctx.passes = [index_record(ctx.lab.database("tracker")) for _ in range(2)]


@then("the first pass adds the episode's three rows with its trace id and its tool call's span id")
def _(ctx: Ctx) -> None:
    assert ctx.lab is not None
    assert ctx.passes[0] == (1, 3)
    with ctx.lab.connect() as connection:
        rows = connection.execute(
            "SELECT kind, speaker, trace_id, span_id FROM harness.interactions ORDER BY ordinal"
        ).fetchall()
    trace = trace_of("ep-t-learn")
    assert rows == [
        ("message", "customer", trace, None),
        ("tool_call", "tool", trace, "t-learn-tool"),
        ("message", "agent", trace, None),
    ]


@then("the second pass reads no episode and adds nothing")
def _(ctx: Ctx) -> None:
    assert ctx.passes[1] == (0, 0)
