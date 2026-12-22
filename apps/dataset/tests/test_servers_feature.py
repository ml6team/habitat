"""Step definitions for features/servers.feature (design note 159 §4, B159.25, B159.26,
B159.32 to B159.34): the three servers' tools on the loaded synthetic export."""

from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.shell.db import Database, Limits, Refusal, text
from habitat_dataset.shell.server import call

from .conftest import Loaded

scenarios("servers.feature")

VIEWS = ("cases", "steps", "spans", "outcomes", "organisation", "changes", "interactions")


class Ctx:
    def __init__(self) -> None:
        self.database: Database | None = None
        self.loaded: Loaded | None = None
        self.server = ""
        self.answer: dict[str, Any] = {}
        self.error = ""
        self.kept: dict[str, Any] = {}

    def ask(self, tool: str, **arguments: Any) -> None:
        assert self.database is not None
        server, name = tool.split(".")
        assert server == self.server, f"{tool} is not a tool of the {self.server} server"
        self.answer, self.error = {}, ""
        try:
            self.answer = call(self.database, server, name, arguments)
        except Refusal as refusal:
            self.error = str(refusal)


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse("the loaded export and a traces server with a time limit of {ms:d} ms"))
def _(ctx: Ctx, loaded: Loaded, ms: int) -> None:
    ctx.loaded, ctx.server = loaded, "traces"
    ctx.database = loaded.environment.database("reader", Limits(timeout_ms=ms))


@given(parsers.parse("the loaded export and a traces server with a row limit of {rows:d}"))
def _(ctx: Ctx, loaded: Loaded, rows: int) -> None:
    ctx.loaded, ctx.server = loaded, "traces"
    ctx.database = loaded.environment.database("reader", Limits(rows=rows))


@given(parsers.parse("the loaded export and its {server} server"))
def _(ctx: Ctx, loaded: Loaded, server: str) -> None:
    ctx.loaded, ctx.server = loaded, server
    role = "measurer" if server == "metrics" else "reader"
    ctx.database = loaded.environment.database(role)


@when(parsers.parse('"traces.query" is asked for a statement that sleeps {seconds:d} seconds'))
def _(ctx: Ctx, seconds: int) -> None:
    ctx.ask("traces.query", sql=f"SELECT pg_sleep({seconds})")


@then("the answer is an error saying the statement passed the time limit")
def _(ctx: Ctx) -> None:
    assert "passed the time limit of 200 ms and was cancelled" in ctx.error


@when('"traces.query" is asked for every span')
def _(ctx: Ctx) -> None:
    ctx.ask("traces.query", sql="SELECT span_id FROM spans ORDER BY span_id")


@then(parsers.parse("the answer holds {rows:d} rows and says it was cut at {limit:d}"))
def _(ctx: Ctx, rows: int, limit: int) -> None:
    assert len(ctx.answer["rows"]) == rows
    assert (ctx.answer["kept"], ctx.answer["cut"]) == (rows, True)
    assert f"cut at the row limit of {limit}" in ctx.answer["note"]


@when(parsers.parse('"traces.query" is asked to select from "{relation}"'))
def _(ctx: Ctx, relation: str) -> None:
    ctx.ask("traces.query", sql=f"SELECT * FROM {relation}")


@when(parsers.parse('"traces.query" is asked for "{sql}"'))
def _(ctx: Ctx, sql: str) -> None:
    ctx.ask("traces.query", sql=sql)


@then(parsers.parse("the answer is an error saying {words}"))
def _(ctx: Ctx, words: str) -> None:
    wanted = {"permission was denied": "permission denied"}.get(words, words)
    assert wanted in ctx.error, ctx.error
    assert ctx.answer == {}


@when(parsers.parse('"interactions.search" is asked for "{words}" by "{by}"'))
def _(ctx: Ctx, words: str, by: str) -> None:
    ctx.ask("interactions.search", text=words, by=by)


@when(
    parsers.parse(
        '"interactions.search" is asked for "{words}" by "{by}" in the department "{department}"'
    )
)
def _(ctx: Ctx, words: str, by: str, department: str) -> None:
    ctx.ask("interactions.search", text=words, by=by, where={"department": department})


@then("every match has a trace id, a case, a place, a kind and a passage holding the word")
def _(ctx: Ctx) -> None:
    matches = ctx.answer["matches"]
    assert len(matches) > 5
    for match in matches:
        assert len(match["trace_id"]) == 32
        assert match["case_id"]
        assert match["kind"] in ("message", "tool_call")
        assert set(match["place"]) == {
            "experiment", "experiment_run", "loop", "department", "process", "agent", "step",
            "turn",
        }  # fmt: skip
        assert match["place"]["agent"]
        assert "[[refund]]" in match["passage"].lower()
    ctx.kept = matches[0]


@then("a tool call's match has its span id and names its tool")
def _(ctx: Ctx) -> None:
    calls = [m for m in ctx.answer["matches"] if m["kind"] == "tool_call"]
    assert calls
    assert all(m["span_id"] and m["tool"] == "issue_refund" for m in calls)
    assert any(m["failed"] for m in calls)


@then(parsers.parse('every match is in the department "{department}"'))
def _(ctx: Ctx, department: str) -> None:
    assert ctx.answer["matches"]
    assert {m["place"]["department"] for m in ctx.answer["matches"]} == {department}


@when('"interactions.get" is asked for a matched case')
def _(ctx: Ctx) -> None:
    ctx.kept = ctx.answer["matches"][0]
    ctx.ask("interactions.get", case=ctx.kept["case_id"])


@then("the case's interactions come in order, each with its trace id")
def _(ctx: Ctx) -> None:
    found = ctx.answer["interactions"]
    assert len(found) >= 4
    assert {i["trace_id"] for i in found} == {ctx.kept["trace_id"]}
    order = [(i["place"]["step"], i["ordinal"]) for i in found]
    assert order == sorted(order)
    assert found[0]["place"]["step"] == 0
    assert all(i["content"] for i in found)
    assert ctx.kept["id"] in [i["id"] for i in found]


@when(parsers.parse('"traces.list" is asked for the agent "{agent}"'))
def _(ctx: Ctx, agent: str) -> None:
    ctx.ask("traces.list", where={"agent": agent})


@then("every trace listed is of that agent, with its count of spans, its tokens and its outcome")
def _(ctx: Ctx) -> None:
    traces = ctx.answer["traces"]
    assert len(traces) >= 5
    for trace in traces:
        assert trace["agent"] == "billing-agent"
        assert trace["spans"] >= 3
        assert trace["model_calls"] == 1
        assert trace["tool_calls"] >= 1
        assert trace["tokens"] > 0
        assert trace["outcome"] in ("pass", "fail", "none")
    assert {t["outcome"] for t in traces} == {"pass", "fail", "none"}
    ctx.kept = next(t for t in traces if t["outcome"] == "fail")


@when('"traces.get" is asked for a listed trace')
def _(ctx: Ctx) -> None:
    ctx.ask("traces.get", trace=ctx.kept["trace_id"])


@then("its model calls and tool calls come in order with their content")
def _(ctx: Ctx) -> None:
    spans = ctx.answer["spans"]
    assert {s["trace_id"] for s in spans} == {ctx.kept["trace_id"]}
    assert [s["started_at"] for s in spans] == sorted(s["started_at"] for s in spans)
    kinds = [s["kind"] for s in spans]
    assert kinds.count("model") == 2
    assert kinds.count("tool") >= 2
    assert kinds.count("handover") == 1
    for span in spans:
        if span["kind"] in ("model", "tool"):
            assert span["input"]
            assert span["output"]
            assert span["agent"] in ("intake-agent", "billing-agent")
    handover = next(s for s in spans if s["kind"] == "handover")
    assert handover["inferred"]


@when('"traces.get" is asked for a listed trace\'s tool calls only')
def _(ctx: Ctx) -> None:
    ctx.ask("traces.get", trace=ctx.kept["trace_id"], kind="tool")


@then("only tool calls come")
def _(ctx: Ctx) -> None:
    assert ctx.answer["spans"]
    assert {s["kind"] for s in ctx.answer["spans"]} == {"tool"}
    assert all(s["tool"] for s in ctx.answer["spans"])


@when('"traces.schema" is asked')
def _(ctx: Ctx) -> None:
    ctx.ask("traces.schema")


@then("it names the contract's seven tables with their columns")
def _(ctx: Ctx) -> None:
    tables = {t["name"]: t for t in ctx.answer["tables"]}
    assert sorted(tables) == sorted(VIEWS)
    for table in tables.values():
        assert table["is"]
        assert table["columns"]
    columns = {name: [c["name"] for c in t["columns"]] for name, t in tables.items()}
    assert {"run", "case_id", "process", "outcome"} <= set(columns["cases"])
    assert {"trace_id", "department", "agent", "outcome"} <= set(columns["steps"])
    assert {"trace_id", "span_id", "kind", "inferred", "input", "output"} <= set(columns["spans"])
    assert {"verdict", "given_by"} <= set(columns["outcomes"])


@when('"traces.query" is asked for the count of cases by process')
def _(ctx: Ctx) -> None:
    ctx.ask(
        "traces.query",
        sql="SELECT process, count(*) AS cases FROM cases GROUP BY process ORDER BY process;",
    )


@then("rows come with the columns asked for")
def _(ctx: Ctx) -> None:
    assert ctx.answer["columns"] == ["process", "cases"]
    assert [row[0] for row in ctx.answer["rows"]] == [
        "account-change", "billing-question", "technical-fault",
    ]  # fmt: skip
    assert ctx.answer["cut"] is False
    assert sum(row[1] for row in ctx.answer["rows"]) < 55  # the learning partition only


@when(
    parsers.parse(
        '"metrics.measure" is asked for "{name}" by "{by}" on the "{partition}" partition'
    )
)
def _(ctx: Ctx, name: str, by: str, partition: str) -> None:
    ctx.ask("metrics.measure", name=name, by=[by], partition=partition)


@then("every group has at least five cases, and the answer says how many groups were left out")
def _(ctx: Ctx) -> None:
    assert ctx.database is not None
    whole = ctx.answer
    assert whole["groups"]
    assert whole["left_out"] == 0
    # The same measure split by outcome makes smaller groups: those under five are left out.
    ctx.answer = call(
        ctx.database, "metrics", "measure",
        {"name": "completion_rate", "by": ["process", "outcome"]},
    )  # fmt: skip
    assert all(group["cases"] >= 5 for group in ctx.answer["groups"])
    assert ctx.answer["left_out"] >= 1
    assert f"{ctx.answer['left_out']} group(s) of fewer than 5 cases left out" in ctx.answer["note"]
    with ctx.loaded.environment.connect() as connection:  # type: ignore[union-attr]
        (groups,) = connection.execute(
            "SELECT count(*) FROM (SELECT DISTINCT process, outcome FROM analysis.cases) g"
        ).fetchone() or (0,)
    assert len(ctx.answer["groups"]) + ctx.answer["left_out"] == groups


@then("the answer holds figures per agent and names no case, task or episode")
def _(ctx: Ctx) -> None:
    assert ctx.answer["partition"] == "held_out"
    assert ctx.answer["groups"]
    for group in ctx.answer["groups"]:
        assert set(group) == {"agent", "cases", "units", "passed", "judged", "no_verdict", "rate"}
    said = text(ctx.answer)
    with ctx.loaded.environment.connect() as connection:  # type: ignore[union-attr]
        held = connection.execute(
            "SELECT case_id, episode, task FROM analysis_held_out.steps"
        ).fetchall()
    assert held
    for case_id, episode, _task in held:
        assert case_id not in said
        assert episode not in said
    for refused in ({"by": ["case"]}, {"by": ["episode"]}, {"where": {"case": held[0][0]}}):
        with pytest.raises(Refusal):
            call(
                ctx.database, "metrics", "measure",  # type: ignore[arg-type]
                {"name": "completion_rate", "partition": "held_out", **refused},
            )  # fmt: skip


@then("each group has its rate, its count of cases and how many had no verdict")
def _(ctx: Ctx) -> None:
    groups = {g["agent"]: g for g in ctx.answer["groups"]}
    assert set(groups) == {"intake-agent", "billing-agent", "technical-agent"}
    assert ctx.answer["unit"] == "step"
    for group in groups.values():
        assert group["cases"] >= 5
        assert group["judged"] + group["no_verdict"] == group["units"]
        assert group["rate"] == pytest.approx(group["passed"] / group["judged"])
        assert group["no_verdict"] > 0  # a case without a verdict is counted, never passed


@then("each group has its mean seconds")
def _(ctx: Ctx) -> None:
    assert ctx.answer["unit"] == "case"
    assert len(ctx.answer["groups"]) == 3
    assert all(
        1 < g["mean_seconds"] < 60 and g["timed"] == g["units"] for g in ctx.answer["groups"]
    )


@then("each group has its input and output tokens")
def _(ctx: Ctx) -> None:
    assert len(ctx.answer["groups"]) == 3
    for group in ctx.answer["groups"]:
        assert group["input_tokens"] > group["output_tokens"] > 0
        assert group["mean_tokens"] == pytest.approx(
            (group["input_tokens"] + group["output_tokens"]) / group["units"]
        )


@then("each group has its share handed to a person")
def _(ctx: Ctx) -> None:
    assert len(ctx.answer["groups"]) == 3
    # The export records no hand-over to a person.
    assert all(g["to_person"] == 0 and g["rate"] == 0 for g in ctx.answer["groups"])


@when('"metrics.budget" is asked')
def _(ctx: Ctx) -> None:
    ctx.ask("metrics.budget")


@then(
    "it gives the uses of held-out cases as counts, and says the deadline, the tokens and "
    "the ceilings are not set"
)
def _(ctx: Ctx) -> None:
    held = ctx.answer["held_out"]
    assert held["by_uses"] == [{"uses": 0, "subjects": held["subjects"]}]
    assert 20 <= held["subjects"] <= 30
    assert ctx.answer["not_set"] == [
        "deadline", "token budget", "max_loops", "max_experiment_runs",
    ]  # fmt: skip
    assert ctx.answer["tokens"]["used"] > 0
    assert ctx.answer["time"]["record_started_at"].startswith("2026-11-02")
    assert ctx.answer["experiment_run"] is None
    assert "No experiment run is recorded yet" in ctx.answer["note"]
