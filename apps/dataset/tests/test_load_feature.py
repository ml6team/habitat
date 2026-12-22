"""Step definitions for features/load.feature (design note 159 §2, B159.37: the loading
half). That the diagnostic agent returns a diagnosis from the servers alone is the
learner's, and is tested with it."""

import hashlib
import json
from typing import Any

import pytest
from pytest_bdd import given, scenarios, then, when

from habitat_dataset.shell.load import Written

from .conftest import SUPPORT_DESK, Loaded, load_support_desk

scenarios("load.feature")


class Ctx:
    def __init__(self) -> None:
        self.observations: list[dict[str, Any]] = []
        self.scores: list[dict[str, Any]] = []
        self.loaded: Loaded | None = None
        self.again: Written | None = None

    def rows(self, statement: str, role: str = "measurer") -> list[tuple[Any, ...]]:
        assert self.loaded is not None
        with self.loaded.environment.connect(role) as connection:
            return connection.execute(statement).fetchall()  # type: ignore[arg-type]

    def both(self, statement: str) -> list[tuple[Any, ...]]:
        """A statement's rows over a view of both partitions; `{}` stands for the schema."""
        return [
            row
            for schema in ("analysis", "analysis_held_out")
            for row in self.rows(statement.format(schema))
        ]


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _lines(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (SUPPORT_DESK / name).read_text().splitlines()]


@given("the synthetic export of a support desk")
def _(ctx: Ctx) -> None:
    ctx.observations = _lines("observations.jsonl")
    ctx.scores = _lines("scores.jsonl")
    assert 40 <= len({o["traceId"] for o in ctx.observations}) <= 60


@when("it is loaded into a second environment's database")
def _(ctx: Ctx, loaded: Loaded) -> None:
    ctx.loaded = loaded
    assert loaded.environment.name != "habitat_lab"


def _minted(ctx: Ctx, text: str, length: int) -> str:
    assert ctx.loaded is not None
    return hashlib.sha256(f"{ctx.loaded.written.key}/{text}".encode()).hexdigest()[:length]


def _trace_id(ctx: Ctx, trace: str) -> str:
    return _minted(ctx, f"trace/{trace}", 32)


def _span_id(ctx: Ctx, trace: str, span: str) -> str:
    return _minted(ctx, f"span/{trace}/{span}", 16)


@then("the contract's views of the two partitions hold every case of the export between them")
def _(ctx: Ctx) -> None:
    traces = {o["traceId"] for o in ctx.observations}
    learning = {row[0] for row in ctx.rows("SELECT case_id FROM analysis.cases")}
    held = {row[0] for row in ctx.rows("SELECT case_id FROM analysis_held_out.cases")}
    assert learning | held == traces
    assert not learning & held
    assert abs(len(learning) - len(held)) <= 1
    processes = {row[0] for row in ctx.both("SELECT DISTINCT process FROM {}.cases")}
    assert processes == {"billing-question", "technical-fault", "account-change"}
    # Every observation is a span, under the id minted from the load's key and its own
    # (note 163 §8), and nothing is read from another partition's case.
    spans = {row[0] for row in ctx.both("SELECT span_id FROM {}.spans")}
    assert {_span_id(ctx, o["traceId"], o["id"]) for o in ctx.observations} <= spans
    assert not {row[0] for row in ctx.rows("SELECT case_id FROM analysis.spans")} & held


@then("the steps are in the departments the organisation declares")
def _(ctx: Ctx) -> None:
    declared = json.loads((SUPPORT_DESK / "organisation.json").read_text())["departments"]
    found = {(row[0], row[1]) for row in ctx.both("SELECT agent, department FROM {}.steps")}
    assert found == set(declared.items())
    agents = [o for o in ctx.observations if o["type"] == "agent"]
    assert len(ctx.both("SELECT episode FROM {}.steps")) == len(agents)
    assert {row[0] for row in ctx.both("SELECT source FROM {}.organisation")} == {"observed"}


@then("the outcomes hold the export's scores with who gave each")
def _(ctx: Ctx) -> None:
    found = sorted(ctx.both("SELECT case_id, name, value, given_by, subject FROM {}.outcomes"))
    givers = {"ANNOTATION": "person", "EVAL": "judge"}
    wanted = sorted(
        (s["traceId"], s["name"], float(s["value"]), givers[s["source"]], "case")
        for s in ctx.scores
    )
    assert found == wanted
    assert {row[3] for row in found} == {"person", "judge"}
    verdicts = dict(ctx.both("SELECT case_id, outcome FROM {}.cases"))
    for score in ctx.scores:
        if score["name"] == "resolved":
            assert verdicts[score["traceId"]] == ("right" if score["value"] else "wrong")
    assert {"right", "wrong"} <= set(verdicts.values())


@then("a case without a score has no outcome")
def _(ctx: Ctx) -> None:
    scored = {s["traceId"] for s in ctx.scores}
    unscored = [row[0] for row in ctx.both("SELECT case_id FROM {}.cases WHERE outcome IS NULL")]
    assert len(unscored) >= 10
    assert not set(unscored) & scored
    assert not {row[0] for row in ctx.both("SELECT case_id FROM {}.outcomes")} & set(unscored)


@then("the hand-overs are spans marked inferred")
def _(ctx: Ctx) -> None:
    found = ctx.both("SELECT inferred, case_id FROM {}.spans WHERE kind = 'handover'")
    assert len(found) == len({o["traceId"] for o in ctx.observations})
    assert all(inferred for inferred, _ in found)
    # Only what the loader worked out is marked: the hand-overs and each case's root span.
    marked = ctx.both("SELECT DISTINCT kind FROM {}.spans WHERE inferred")
    assert {row[0] for row in marked} == {"handover", "other"}
    assert not ctx.both("SELECT 1 FROM {}.spans WHERE inferred AND kind IN ('model', 'tool')")


@then("the index holds the export's model calls and tool calls")
def _(ctx: Ctx) -> None:
    calls = [o for o in ctx.observations if o["type"] in ("generation", "tool")]
    found = ctx.both("SELECT span_id, kind, trace_id, case_id FROM {}.interactions")
    assert len(found) == len(calls)
    assert {row[0] for row in found} == {_span_id(ctx, o["traceId"], o["id"]) for o in calls}
    assert all(trace == _trace_id(ctx, case) for _, _, trace, case in found)
    assert ctx.loaded is not None
    assert ctx.loaded.written.interactions == len(calls)


@when("it is loaded again")
def _(ctx: Ctx) -> None:
    assert ctx.loaded is not None
    ctx.again = load_support_desk(ctx.loaded.environment)


@then("nothing is added")
def _(ctx: Ctx) -> None:
    assert ctx.loaded is not None
    first = ctx.loaded.written
    # The same files and settings are the same load (note 163 §8): its run and key again.
    assert ctx.again == Written(
        cases=0, steps=0, spans=0, partitions=0, interactions=0, run=first.run, key=first.key
    )
    assert ctx.loaded is not None
    assert ctx.loaded.written.cases == len({o["traceId"] for o in ctx.observations})
