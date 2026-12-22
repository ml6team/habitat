"""Step definitions for features/intake.feature (design note 163 §4 and §8). Staging's
refusal and the readers run offline; the loads run against the throwaway Postgres in the lab's
environment, emptied for each scenario."""

import io
import json
from contextlib import AbstractContextManager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from habitat_core.adapter_rules import RECORDS
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.core.adapters import Manifest, Stream, groups
from habitat_dataset.core.loads import LoadSpec, spec_of
from habitat_dataset.shell.adapters import Adapter, InProcess, adapter_of, records, shipped
from habitat_dataset.shell.db import Refusal
from habitat_dataset.shell.load import Loading, load_spec
from habitat_dataset.shell.stage import files_of, stage

from .conftest import SUPPORT_DESK
from .pg import Environment

scenarios("intake.feature")

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
OTEL = Path(__file__).resolve().parents[3] / "adapters" / "otel-genai" / "fixture"


class Ctx:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.refusal: Refusal | None = None
        self.connections = 0
        self.read: dict[str, list[Any]] = {}
        self.environment: Environment | None = None
        self.spec: LoadSpec | None = None
        self.adapters: dict[str, Adapter] = {}
        self.first: Loading | None = None
        self.result: Loading | None = None
        self.parts: dict[str, str] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


class Counting:
    """A database that counts the connections asked of it, and gives none."""

    def __init__(self, ctx: Ctx) -> None:
        self.ctx = ctx

    def connect(self) -> AbstractContextManager[Any]:
        self.ctx.connections += 1
        raise AssertionError("staging connected to the database")


# --- Offline ---------------------------------------------------------------------------------


@given(parsers.parse('an export directory holding a file "{name}"'))
def _(ctx: Ctx, tmp_path: Path, name: str) -> None:
    (tmp_path / "observations.jsonl").write_text('{"id": "o1"}\n', encoding="utf-8")
    (tmp_path / name).write_bytes(b"\x0a\x0b\x00\x01")
    ctx.files = files_of([tmp_path])


@when("it is staged")
def _(ctx: Ctx) -> None:
    try:
        stage("an-export", ctx.files, Counting(ctx), "person", NOW)  # type: ignore[arg-type]
    except Refusal as error:
        ctx.refusal = error


@then(parsers.parse('staging refuses it naming the format of "{name}"'))
def _(ctx: Ctx, name: str) -> None:
    assert ctx.refusal is not None
    assert name in str(ctx.refusal)
    assert "'pb'" in str(ctx.refusal)
    assert "jsonl, json, csv, parquet, otlp-json" in str(ctx.refusal)


@then("nothing is staged")
def _(ctx: Ctx) -> None:
    assert ctx.connections == 0


@given(
    'one file in each of the formats jsonl, json with records at "rows", csv, parquet and otlp-json'
)
def _(ctx: Ctx) -> None:
    table = pa.table({"case": ["c1", "c2"], "score": [0.5, 1.0], "turns": [3, 4]})
    parquet = io.BytesIO()
    pq.write_table(table, parquet)
    otlp = {
        "resourceSpans": [{"resource": {}, "scopeSpans": [{"scope": {"name": "s"}, "spans": [
            {"traceId": "a" * 32, "spanId": "b" * 16, "name": "chat"}]}]}],
    }  # fmt: skip
    ctx.files = {
        "a.jsonl": b'{"n": 1}\n{"n": 2}\n',
        "b.json": json.dumps({"rows": [{"n": 1}, {"n": 2}, {"n": 3}]}).encode(),
        "c.csv": b"case,score\nc1,0.5\nc2,1\n",
        "d.parquet": parquet.getvalue(),
        "e.jsonl": json.dumps(otlp).encode() + b"\n",
    }


@when("each is read")
def _(ctx: Ctx) -> None:
    ctx.read = {name: records(name, data) for name, data in ctx.files.items()}


@then("each gives its records with their pointers")
def _(ctx: Ctx) -> None:
    manifest = Manifest(
        "readers", 1, 1, "", (),
        (
            Stream("lines", ("a.jsonl",), "jsonl"),
            Stream("rows", ("b.json",), "json", records="rows"),
            Stream("table", ("c.csv",), "csv"),
            Stream("columns", ("d.parquet",), "parquet"),
            Stream("otlp", ("e.jsonl",), "otlp-json", key="traceId"),
        ),
    )  # fmt: skip
    found = {
        pointer: stream
        for group in groups(manifest, ctx.read)
        for stream, held in group.records.items()
        for pointer, _ in held
    }
    assert found == {
        "a.jsonl#0": "lines", "a.jsonl#1": "lines",
        "b.json#0/rows[0]": "rows", "b.json#0/rows[1]": "rows", "b.json#0/rows[2]": "rows",
        "c.csv#0": "table", "c.csv#1": "table",
        "d.parquet#0": "columns", "d.parquet#1": "columns",
        "e.jsonl#0": "otlp",
    }  # fmt: skip
    (span,) = ctx.read["e.jsonl"]
    assert (span["kind"], span["traceId"], span["span"]["name"]) == ("span", "a" * 32, "chat")


@then("the csv values stay strings and the parquet values keep their types")
def _(ctx: Ctx) -> None:
    assert ctx.read["c.csv"] == [{"case": "c1", "score": "0.5"}, {"case": "c2", "score": "1"}]
    assert ctx.read["d.parquet"] == [
        {"case": "c1", "score": 0.5, "turns": 3},
        {"case": "c2", "score": 1.0, "turns": 4},
    ]


# --- Against Postgres ------------------------------------------------------------------------


def _environment(ctx: Ctx) -> Environment:
    assert ctx.environment is not None
    return ctx.environment


def _rows(ctx: Ctx, sql: str, *args: object) -> list[tuple[Any, ...]]:
    with _environment(ctx).connect() as connection:
        return connection.execute(sql, args).fetchall()  # type: ignore[arg-type]


def _both(ctx: Ctx, sql: str) -> list[tuple[Any, ...]]:
    return [
        *_rows(ctx, sql.format("analysis")),
        *_rows(ctx, sql.format("analysis_held_out")),
    ]


def _langfuse_files(directory: Path, traces: set[str] | None = None) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for name in ("observations.jsonl", "scores.jsonl"):
        lines = (directory / name).read_text(encoding="utf-8").splitlines()
        if traces is not None:
            lines = [line for line in lines if json.loads(line)["traceId"] in traces]
        found[name] = ("\n".join(lines) + "\n").encode()
    return found


def _support_spec(name: str, source: str, adapter: str = "langfuse@1") -> LoadSpec:
    organisation = json.loads((SUPPORT_DESK / "organisation.json").read_text(encoding="utf-8"))
    return spec_of(
        {
            "load": name,
            "sources": [{"source": source, "adapter": adapter}],
            "case": "trace",
            "verdict": {"evaluation": "resolved", "right": ["true"], "at_least": 0.5},
            "departments": organisation["departments"],
            "held_out": 0.5,
            "seed": 1,
        }
    )


def _load(ctx: Ctx, spec: LoadSpec | None = None) -> Loading:
    environment = _environment(ctx)
    done = load_spec(
        spec or ctx.spec or _support_spec("support-desk", "support-desk"),
        environment.database("control"),
        environment.database("tracker"),
        ctx.adapters,
        InProcess(),
        NOW,
    )
    ctx.result = done
    return done


def _traces() -> list[str]:
    found: list[str] = []
    for line in (SUPPORT_DESK / "observations.jsonl").read_text(encoding="utf-8").splitlines():
        trace = json.loads(line)["traceId"]
        if trace not in found:
            found.append(trace)
    return found


@given(parsers.parse('the synthetic support-desk export staged as "{source}"'))
def _(ctx: Ctx, lab: Environment, source: str) -> None:
    ctx.environment = lab
    staged = stage(source, _langfuse_files(SUPPORT_DESK), lab.database("control"), "person", NOW)
    assert staged.added
    assert staged.records == sum(f["records"] for f in staged.files)


@given(parsers.parse('the load spec "{name}" naming it through the shipped adapter "{adapter}"'))
def _(ctx: Ctx, name: str, adapter: str) -> None:
    found = shipped(adapter)
    ctx.adapters = {found.id: found}
    ctx.spec = _support_spec(name, "support-desk", found.id)


@given(parsers.parse('the synthetic support-desk export loaded through the spec "{name}"'))
@given(
    parsers.parse(
        'the synthetic support-desk export loaded through the spec "{name}" with langfuse version 1'
    )
)
def _(ctx: Ctx, lab: Environment, name: str) -> None:
    ctx.environment = lab
    stage("support-desk", _langfuse_files(SUPPORT_DESK), lab.database("control"), "p", NOW)
    found = shipped("langfuse")
    ctx.adapters = {found.id: found}
    ctx.spec = _support_spec(name, "support-desk")
    ctx.first = _load(ctx)
    assert ctx.first.state == "complete"


@when("it is loaded")
def _(ctx: Ctx) -> None:
    _load(ctx)


@when("it is loaded again")
def _(ctx: Ctx) -> None:
    _load(ctx)


def _complete(ctx: Ctx) -> Loading:
    assert ctx.result is not None
    assert ctx.result.state == "complete", ctx.result.reason
    return ctx.result


@then("the contract's views hold every case of the export across the two partitions")
def _(ctx: Ctx) -> None:
    _complete(ctx)
    learning = {row[0] for row in _rows(ctx, "SELECT case_id FROM analysis.cases")}
    held = {row[0] for row in _rows(ctx, "SELECT case_id FROM analysis_held_out.cases")}
    assert learning | held == set(_traces())
    assert not learning & held
    assert learning
    assert held


@then("the steps are in the departments the spec declares")
def _(ctx: Ctx) -> None:
    assert ctx.spec is not None
    found = {(row[0], row[1]) for row in _both(ctx, "SELECT agent, department FROM {}.steps")}
    assert found == set(ctx.spec.settings.departments.items())


@then(
    "the outcomes hold the export's scores with who gave each, and a case without one has no "
    "outcome"
)
def _(ctx: Ctx) -> None:
    scores = [
        json.loads(line)
        for line in (SUPPORT_DESK / "scores.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    givers = {"ANNOTATION": "person", "EVAL": "judge"}
    found = sorted(_both(ctx, "SELECT case_id, name, value, given_by FROM {}.outcomes"))
    assert found == sorted(
        (s["traceId"], s["name"], float(s["value"]), givers[s["source"]]) for s in scores
    )
    scored = {s["traceId"] for s in scores}
    unscored = {row[0] for row in _both(ctx, "SELECT case_id FROM {}.cases WHERE outcome IS NULL")}
    assert unscored
    assert not unscored & scored


@then("the hand-overs are spans marked inferred")
def _(ctx: Ctx) -> None:
    found = _both(ctx, "SELECT inferred FROM {}.spans WHERE kind = 'handover'")
    assert len(found) == len(_traces())
    assert all(row[0] for row in found)


def _attributes(row: list[dict[str, Any]]) -> dict[str, Any]:
    return {a["key"]: next(iter(a["value"].values())) for a in row}


@then("every stored span carries habitat.load, habitat.adapter and habitat.source.record")
def _(ctx: Ctx) -> None:
    done = _complete(ctx)
    adapter = shipped("langfuse")
    rows = _rows(ctx, "SELECT attributes FROM record.spans WHERE run = %s", done.run)
    assert rows
    for (attributes,) in rows:
        held = _attributes(attributes)
        assert held["habitat.load"] == f"support-desk {done.key}"
        if held.get("habitat.inferred"):
            continue  # a span the derivation adds: the case's root or a hand-over
        assert held["habitat.adapter"] == f"{adapter.id} {adapter.digest}"
        assert held["habitat.source.record"]
        assert all(p.startswith("observations.jsonl#") for p in _plain(held))


def _plain(held: dict[str, Any]) -> list[str]:
    values = held["habitat.source.record"]["values"]
    return [v["stringValue"] for v in values]


@then("nothing is added")
def _(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.again
    written = ctx.result.written
    assert (written.cases, written.steps, written.spans, written.partitions) == (0, 0, 0, 0)
    assert len(_rows(ctx, "SELECT run FROM intake.loads")) == 1


@then("the load's run is the same")
def _(ctx: Ctx) -> None:
    assert ctx.first is not None
    assert ctx.result is not None
    assert (ctx.result.run, ctx.result.key) == (ctx.first.run, ctx.first.key)


@when("the spec is loaded with a second version of the adapter that names its spans differently")
def _(ctx: Ctx) -> None:
    first = shipped("langfuse")
    files = dict(first.files)
    files["adapter.yaml"] = files["adapter.yaml"].replace(b"version: 1", b"version: 2")
    files["adapter.py"] = files["adapter.py"].replace(
        b'name = observation.get("name") or kind',
        b'name = "v2 " + (observation.get("name") or kind)',
    )
    second = replace(adapter_of(files), shipped=True)  # reviewed, as a shipped version is
    assert second.manifest.version == 2
    ctx.adapters = {second.id: second}
    _load(ctx, _support_spec("support-desk", "support-desk", second.id))


@then("the views hold the second load's spans and none of the first's")
def _(ctx: Ctx) -> None:
    done = _complete(ctx)
    assert ctx.first is not None
    runs = {row[0] for row in _both(ctx, "SELECT DISTINCT run FROM {}.spans")}
    assert runs == {done.run}
    names = {row[0] for row in _both(ctx, "SELECT name FROM {}.spans WHERE NOT inferred")}
    assert names
    assert all(name.startswith("v2 ") for name in names)
    assert {row[0] for row in _both(ctx, "SELECT DISTINCT run FROM {}.cases")} == {done.run}


@then("the first load's spans are still in the record")
def _(ctx: Ctx) -> None:
    assert ctx.first is not None
    (count,) = _rows(ctx, "SELECT count(*) FROM record.spans WHERE run = %s", ctx.first.run)[0]
    assert count == ctx.first.written.spans


@then("the first load is marked superseded by the second")
def _(ctx: Ctx) -> None:
    assert ctx.first is not None
    done = _complete(ctx)
    rows = _rows(ctx, "SELECT run, state, superseded_by FROM intake.loads ORDER BY started_at")
    assert sorted(rows) == sorted(
        [(ctx.first.run, "complete", done.run), (done.run, "complete", None)]
    )


@given(parsers.parse('the first half of the support-desk traces loaded through the spec "{name}"'))
def _(ctx: Ctx, lab: Environment, name: str) -> None:
    ctx.environment = lab
    traces = _traces()
    half = set(traces[: len(traces) // 2])
    control = lab.database("control")
    stage("support-desk-half", _langfuse_files(SUPPORT_DESK, half), control, "p", NOW)
    found = shipped("langfuse")
    ctx.adapters = {found.id: found}
    ctx.first = _load(ctx, _support_spec(name, "support-desk-half"))
    assert ctx.first.state == "complete"
    assert ctx.first.written.partitions == len(half)
    ctx.parts = dict(_rows(ctx, "SELECT subject, part FROM harness.partitions"))
    assert set(ctx.parts) == half


@when("the spec is loaded again over all its traces")
def _(ctx: Ctx) -> None:
    control = _environment(ctx).database("control")
    stage("support-desk", _langfuse_files(SUPPORT_DESK), control, "p", NOW)
    _load(ctx, _support_spec("support-desk", "support-desk"))


@then("every case of the first load keeps its partition")
def _(ctx: Ctx) -> None:
    _complete(ctx)
    now = dict(_rows(ctx, "SELECT subject, part FROM harness.partitions"))
    assert {case: now[case] for case in ctx.parts} == ctx.parts
    held = {row[0] for row in _rows(ctx, "SELECT case_id FROM analysis_held_out.cases")}
    learning = {row[0] for row in _rows(ctx, "SELECT case_id FROM analysis.cases")}
    for case, part in ctx.parts.items():
        assert case in (held if part == "held_out" else learning)


@then("only the cases new in the second load were drawn")
def _(ctx: Ctx) -> None:
    done = _complete(ctx)
    new = len(_traces()) - len(ctx.parts)
    assert done.written.partitions == new
    assert len(_rows(ctx, "SELECT subject FROM harness.partitions")) == len(_traces())


@given(
    "an OTLP/JSON file of two traces of GenAI-convention spans and a LogsData file of their "
    "evaluations, staged"
)
def _(ctx: Ctx, lab: Environment) -> None:
    ctx.environment = lab
    files = {name: (OTEL / name).read_bytes() for name in ("traces.jsonl", "logs.jsonl")}
    staged = stage("otel", files, lab.database("control"), "person", NOW)
    assert {f["format"] for f in staged.files} == {"otlp-json"}


@given(parsers.parse('a load spec naming it through the shipped adapter "{adapter}"'))
def _(ctx: Ctx, adapter: str) -> None:
    found = shipped(adapter)
    ctx.adapters = {found.id: found}
    ctx.spec = spec_of(
        {
            "load": "otel",
            "sources": [{"source": "otel", "adapter": found.id}],
            "verdict": {"evaluation": "resolved", "right": ["pass"]},
            "held_out": 0,
        }
    )


@then("its spans are in the views")
def _(ctx: Ctx) -> None:
    _complete(ctx)
    found = _rows(ctx, "SELECT name FROM analysis.spans WHERE NOT inferred")
    assert len(found) == 8
    assert not _rows(ctx, "SELECT 1 FROM analysis_held_out.spans")


@then("each invoke_agent span is a step")
def _(ctx: Ctx) -> None:
    found = sorted(_rows(ctx, "SELECT agent, department FROM analysis.steps"))
    assert found == [("billing", "billing"), ("intake", "intake"), ("intake", "intake")]


@then("its evaluations are outcomes")
def _(ctx: Ctx) -> None:
    found = sorted(_rows(ctx, "SELECT name, given_by FROM analysis.outcomes"))
    assert found == [
        ("groundedness", "judge"), ("relevance", "judge"), ("resolved", "judge"),
        ("resolved", "judge"),
    ]  # fmt: skip
    verdicts = sorted(row[0] for row in _rows(ctx, "SELECT outcome FROM analysis.cases"))
    assert verdicts == ["right", "wrong"]


@given("a staged source with a group over the records limit")
def _(ctx: Ctx, lab: Environment) -> None:
    ctx.environment = lab
    trace = "c" * 32
    named = [
        {"key": "gen_ai.evaluation.name", "value": {"stringValue": "resolved"}},
        {"key": "gen_ai.evaluation.score.value", "value": {"doubleValue": 1.0}},
    ]
    log = {
        "traceId": trace, "eventName": "gen_ai.evaluation.result", "timeUnixNano": "1",
        "attributes": named,
    }  # fmt: skip
    line = {"resourceLogs": [{"scopeLogs": [{"logRecords": [log] * (RECORDS + 1)}]}]}
    ok = {"resourceLogs": [{"scopeLogs": [{"logRecords": [{**log, "traceId": "d" * 32}]}]}]}
    files = {"big.jsonl": (json.dumps(line) + "\n" + json.dumps(ok) + "\n").encode()}
    stage("big", files, lab.database("control"), "person", NOW)


@given("an approved adapter for it named in a load spec")
def _(ctx: Ctx) -> None:
    found = shipped("otel-genai")  # a shipped adapter is approved for every environment
    ctx.adapters = {found.id: found}
    ctx.spec = spec_of({"load": "big", "sources": [{"source": "big", "adapter": found.id}]})


@then("the load ends failed naming the group's key")
def _(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.state == "failed"
    assert ctx.result.reason is not None
    assert "sandbox" in ctx.result.reason
    assert "c" * 32 in ctx.result.reason
    (state, reason) = _rows(ctx, "SELECT state, reason FROM intake.loads")[0]
    assert (state, reason) == ("failed", ctx.result.reason)


@then("the analysis views show none of its rows")
def _(ctx: Ctx) -> None:
    assert ctx.result is not None
    for view in ("cases", "steps", "spans", "outcomes"):
        assert not _both(ctx, f"SELECT 1 FROM {{}}.{view}")
    assert not _rows(ctx, "SELECT 1 FROM record.spans WHERE run = %s", ctx.result.run)


# --- A .json file of JSON lines (Azure Monitor's data export, note 163 step 5) ----------------


@given(
    parsers.parse(
        'a file "{name}" holding two JSON objects, one per line, as Azure Monitor\'s data export '
        "writes them"
    ),
    target_fixture="json_lines",
)
def _(name: str) -> tuple[str, bytes]:
    lines = [{"Type": "AppDependencies", "Id": "a1"}, {"Type": "AppDependencies", "Id": "a2"}]
    return name, "".join(json.dumps(line) + "\n" for line in lines).encode()


@when("it is read", target_fixture="json_lines_read")
def _(json_lines: tuple[str, bytes]) -> list[tuple[str, dict[str, Any]]]:
    name, data = json_lines
    return [(f"{name}#{n}", record) for n, record in enumerate(records(name, data))]


@then(parsers.parse('it gives two records, "{first}" and "{second}"'))
def _(json_lines_read: list[tuple[str, dict[str, Any]]], first: str, second: str) -> None:
    assert [pointer for pointer, _ in json_lines_read] == [first, second]
    assert [record["Id"] for _, record in json_lines_read] == ["a1", "a2"]
