"""Step definitions for features/adapters.feature (design note 163 §7, §8 and §9): adapters
tried, saved, proposed and approved before a load names them. Offline scenarios use an intake
held in memory and a stand-in sandbox; the docker ones the environments' databases, with a
person's decision written as control writes it."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from habitat_core import adapter_kit
from habitat_core.adapter_states import INTAKE_RUN, intake_started
from habitat_core.events import (
    Actor,
    AdapterApproved,
    Envelope,
    Payload,
    append,
    envelope_json,
)
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.core.loads import spec_of
from habitat_dataset.core.report import Group
from habitat_dataset.core.screen import case_values, screen
from habitat_dataset.shell.adapters import Adapter, adapter_of, kit_groups, runner_of, shipped
from habitat_dataset.shell.approval import spec_adapters
from habitat_dataset.shell.authoring import (
    Files,
    PgIntake,
    fixture_files,
    propose,
    save,
    try_adapter,
)
from habitat_dataset.shell.db import Refusal
from habitat_dataset.shell.load import Loading, load_spec
from habitat_dataset.shell.stage import stage

from .conftest import SUPPORT_DESK
from .pg import Environment, Server

scenarios("adapters.feature")

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
PERSON = Actor(kind="human", id="ada")
VALUE = "Rosalind Franklin-Okafor"
COMMON = "ChatCompletion.create"
MANIFEST = """adapter: {name}
version: {version}
interchange: 1
describes: A test adapter of rows, one span each.
documentation:
  - https://example.org/rows
streams:
  rows:
    files: ["rows*.jsonl"]
    format: jsonl
    key: trace
"""
ROWS = """from adapter_kit import kit


def adapt(group):
    return [
        kit.span(r, trace=group["key"], span=r["id"], name=r["name"], start=r["at"],
                 duration_ms=1)
        for r in group["records"]["rows"]
    ]
"""


def _rows(*names: str) -> bytes:
    lines = [
        json.dumps({"trace": "t1", "id": f"s{n}", "name": name, "at": "2026-11-02T09:00:00Z"})
        for n, name in enumerate(names)
    ]
    return ("\n".join(lines) + "\n").encode()


def _adapter_files(
    source: str = ROWS,
    fixture: bytes | None = None,
    expected: list[dict[str, Any]] | None = None,
    name: str = "rows",
    version: int = 1,
) -> dict[str, bytes]:
    """An adapter's files; its expected items are what it gives unless given."""
    files = {
        "adapter.yaml": MANIFEST.format(name=name, version=version).encode(),
        "adapter.py": source.encode(),
        "fixture/rows.jsonl": fixture or _rows("a step of the fixture"),
    }
    if expected is None:
        adapter = adapter_of({**files, "fixture/expected.jsonl": b""})
        given = fixture_files(adapter)
        answers = adapter_kit.run(
            adapter_kit.instantiate(source),
            [(r["trace"], {"rows": [{"pointer": f"rows.jsonl#{i}", "record": r}]})
             for i, r in enumerate(given["rows.jsonl"])],
        )  # fmt: skip
        expected = [i for a in answers for i in (a["items"] or [])]
    files["fixture/expected.jsonl"] = "".join(json.dumps(i) + "\n" for i in expected).encode()
    return files


class Kit:
    """The sandbox's stand-in: any adapter through the kit's run loop, counting calls."""

    def __init__(self, violation: dict[str, Any] | None = None) -> None:
        self.calls = 0
        self.violation = violation

    def run(self, adapter: Adapter, groups: Sequence[Group]) -> dict[str, Any]:
        self.calls += 1
        if self.violation is not None:
            return {"violation": self.violation, "answers": []}
        adapt = adapter_kit.instantiate(adapter.source)
        return {"violation": None, "answers": adapter_kit.run(adapt, kit_groups(groups))}


@dataclass
class Memory:
    """An intake held in memory."""

    files: dict[str, Files] = field(default_factory=dict[str, Files])
    adapters: dict[str, Adapter] = field(default_factory=dict[str, Adapter])
    reports: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    def sources(self) -> list[dict[str, Any]]:
        return [{"source": name} for name in self.files]

    def staged(self, source: str) -> tuple[str, Files]:
        if source not in self.files:
            raise Refusal(f"no source {source!r}")
        return f"sha256:{source}", self.files[source]

    def save(self, adapter: Adapter, by: str, now: datetime) -> bool:
        held = self.adapters.get(adapter.id)
        if held is not None and held.digest != adapter.digest:
            raise Refusal(f"{adapter.id} is saved with other files")
        self.adapters[adapter.id] = adapter
        return held is None

    def saved(self, adapter_id: str) -> Adapter:
        return self.adapters[adapter_id]

    def propose(
        self, adapter: Adapter, source: str, report: Mapping[str, Any], by: str, now: datetime
    ) -> str:
        self.reports.append(dict(report))
        return "sha256:report"


class Ctx:
    def __init__(self) -> None:
        self.intake = Memory()
        self.files: dict[str, bytes] = {}
        self.runner = Kit()
        self.answer: dict[str, Any] = {}
        self.found: list[Any] = []
        self.refusal: Refusal | None = None
        self.environment: Environment | None = None
        self.counts: dict[str, int] = {}
        self.loading: Loading | None = None
        self.adapter: Adapter | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- Offline ---------------------------------------------------------------------------------


@given("a staged source")
def _(ctx: Ctx) -> None:
    ctx.intake.files["rows"] = {
        "rows.jsonl": [json.loads(line) for line in _rows("first", "second").splitlines()]
    }


@given("an adapter whose source imports subprocess on line 3")
def _(ctx: Ctx) -> None:
    ctx.files = _adapter_files(expected=[])
    ctx.files["adapter.py"] = ("from adapter_kit import kit\n\nimport subprocess\n" + ROWS).encode()


@given("an adapter the sandbox ends as a violation")
def _(ctx: Ctx) -> None:
    ctx.files = _adapter_files()
    ctx.runner = Kit({"rule": "audit", "line": 0, "message": "the adapter reached open"})


@when("it is tried")
def _(ctx: Ctx) -> None:
    ctx.answer = try_adapter(ctx.intake, ctx.files, "rows", 10, ctx.runner, "agent", NOW)


@then(parsers.parse('the report\'s source check fails under the rule "{rule}" on line {line:d}'))
def _(ctx: Ctx, rule: str, line: int) -> None:
    check = ctx.answer["report"]["checks"]["source"]
    assert check["passed"] is False
    assert check["problems"][0]["message"].startswith(f"line {line}: {rule}:")


@then("the sandbox was not asked to run it")
def _(ctx: Ctx) -> None:
    assert ctx.runner.calls == 0
    assert ctx.answer["items"] == []


@then("the report's sandbox check fails naming the violation")
def _(ctx: Ctx) -> None:
    check = ctx.answer["report"]["checks"]["sandbox"]
    assert check["passed"] is False
    assert "audit" in check["problems"][0]["message"]
    assert "reached open" in check["problems"][0]["message"]


@then("the try returns no items and no derived shape")
def _(ctx: Ctx) -> None:
    assert (ctx.answer["items"], ctx.answer["shape"]) == ([], None)


def _propose(ctx: Ctx) -> None:
    saved = save(ctx.intake, ctx.files, "agent", NOW)
    ctx.answer = propose(ctx.intake, saved.id, "rows", ctx.runner, "agent", NOW)


@given("an adapter whose fixture's expected items differ from what it gives")
def _(ctx: Ctx) -> None:
    files = _adapter_files()
    items = [json.loads(line) for line in files["fixture/expected.jsonl"].splitlines()]
    items[0]["name"] = "not what it gives"
    ctx.files = _adapter_files(expected=items)


@when("it is proposed")
def _(ctx: Ctx) -> None:
    _propose(ctx)


@then("the proposal is refused with the difference")
def _(ctx: Ctx) -> None:
    assert ctx.answer["proposed"] is False
    (problem,) = ctx.answer["problems"]
    assert problem["check"] == "fixture"
    assert "not what it gives" in problem["message"]
    assert ctx.intake.reports == []


@given(parsers.parse('a staged source whose records hold the value "{value}"'))
def _(ctx: Ctx, value: str) -> None:
    rows = _rows(value, *(f"an ordinary step {n:03d}" for n in range(150)))
    ctx.intake.files["rows"] = {"rows.jsonl": [json.loads(line) for line in rows.splitlines()]}


@given("an adapter whose fixture holds that value in one record")
def _(ctx: Ctx) -> None:
    ctx.files = _adapter_files(fixture=_rows("a step of the fixture", VALUE))


@given(parsers.parse("an adapter whose adapter.py holds that value as a literal on line {line:d}"))
def _(ctx: Ctx, line: int) -> None:
    source = ROWS.replace("\n\n\ndef adapt", f'\n\n\nSKIPPED = "{VALUE}"\n\n\ndef adapt', 1)
    assert source.splitlines()[line - 1] == f'SKIPPED = "{VALUE}"', source
    ctx.files = _adapter_files(source=source)


@then("the proposal is refused naming the fixture file and the field")
def _(ctx: Ctx) -> None:
    assert ctx.answer["proposed"] is False
    messages = [p["message"] for p in ctx.answer["problems"]]
    assert messages == ["fixture/rows.jsonl#1 name: holds a value found in the staged source"]


@then(parsers.parse("the proposal is refused naming adapter.py and line {line:d}"))
def _(ctx: Ctx, line: int) -> None:
    assert ctx.answer["proposed"] is False
    messages = [p["message"] for p in ctx.answer["problems"]]
    assert messages == [f"adapter.py line {line}: a literal found in the staged source"]


@then("the refusal does not hold the value")
def _(ctx: Ctx) -> None:
    assert VALUE not in json.dumps(ctx.answer)
    assert ctx.intake.reports == []


@given(parsers.parse('a staged source whose records hold the type name "{value}" in every record'))
def _(ctx: Ctx, value: str) -> None:
    ctx.intake.files["rows"] = {
        "rows.jsonl": [json.loads(line) for line in _rows(value, value, value).splitlines()]
    }


@given("an adapter whose fixture holds that value")
def _(ctx: Ctx) -> None:
    ctx.files = _adapter_files(fixture=_rows(COMMON))


@when("its fixture is screened against the source")
def _(ctx: Ctx) -> None:
    _, files = ctx.intake.staged("rows")
    adapter = adapter_of(ctx.files)
    values = case_values(r for found in files.values() for r in found)
    ctx.found = screen(values, fixture_files(adapter), adapter.source)


@then("nothing is found")
def _(ctx: Ctx) -> None:
    assert ctx.found == []


# --- Docker: the environments' databases ----------------------------------------------------


def _desk_agent_files() -> dict[str, bytes]:
    """The shipped langfuse adapter as an agent's version of its own: `desk-agent@1`."""
    langfuse = shipped("langfuse")
    files = dict(langfuse.files)
    files["adapter.yaml"] = files["adapter.yaml"].replace(
        b"adapter: langfuse", b"adapter: desk-agent"
    )
    return files


def _support_files() -> dict[str, bytes]:
    """The support-desk export without the two traces the langfuse fixture holds: a staged
    source holding the fixture's own records would be refused by the screen (B163.7)."""
    fixture = shipped("langfuse").fixture["observations.jsonl"].decode()
    held = {json.loads(line)["traceId"] for line in fixture.splitlines() if line}
    found: dict[str, bytes] = {}
    for name in ("observations.jsonl", "scores.jsonl"):
        lines = (SUPPORT_DESK / name).read_text(encoding="utf-8").splitlines()
        kept = [line for line in lines if line and json.loads(line)["traceId"] not in held]
        found[name] = ("\n".join(kept) + "\n").encode()
    return found


def _spec(adapter: str) -> Any:
    organisation = json.loads((SUPPORT_DESK / "organisation.json").read_text(encoding="utf-8"))
    return spec_of(
        {
            "load": "desk",
            "sources": [{"source": "support-desk", "adapter": adapter}],
            "verdict": {"evaluation": "resolved", "right": ["true"], "at_least": 0.5},
            "departments": organisation["departments"],
            "held_out": 0.5,
            "seed": 1,
        }
    )


SYSTEM = Actor(kind="system", id="control")


def _insert(connection: Any, added: Envelope, actor: Actor, kind: str) -> None:
    line = envelope_json(added)
    connection.execute(
        "INSERT INTO record.runs (run) VALUES (%s) ON CONFLICT DO NOTHING", (INTAKE_RUN,)
    )
    connection.execute(
        "INSERT INTO record.events (run, seq, at, actor_kind, actor_id, type, prev, hash, "
        "line, payload) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, (%s::jsonb)->'payload')",
        (INTAKE_RUN, added.seq, added.at, actor.kind, actor.id, kind, added.prev, added.hash,
         line, line),
    )  # fmt: skip


def record_intake(environment: Environment, payload: Payload, actor: Actor) -> Envelope:
    """An event of the run `intake`, chained and stored as control's store stores it."""
    with environment.connect() as connection, connection.transaction():
        lines = connection.execute(
            "SELECT line FROM record.events WHERE run = %s ORDER BY seq", (INTAKE_RUN,)
        ).fetchall()
        log = tuple(Envelope.model_validate_json(str(row[0])) for row in lines)
        if not log:  # control starts the run `intake` with its first proposal
            started = intake_started(environment.name)
            log = append(log, run=INTAKE_RUN, at=NOW, actor=SYSTEM, payload=started)
            _insert(connection, log[0], SYSTEM, started.type)
        added = append(log, run=INTAKE_RUN, at=NOW, actor=actor, payload=payload)[-1]
        _insert(connection, added, actor, payload.type)
        connection.execute(
            "UPDATE record.runs SET head_seq = %s, head_hash = %s WHERE run = %s",
            (added.seq, added.hash, INTAKE_RUN),
        )
    return added


def _approve(environment: Environment, adapter: Adapter, reason: str) -> Envelope:
    return record_intake(
        environment,
        AdapterApproved(
            adapter=adapter.manifest.adapter,
            version=adapter.manifest.version,
            digest=adapter.digest,
            environment=environment.name,
            reason=reason,
        ),
        PERSON,
    )


def _stage(environment: Environment, source: str = "support-desk") -> None:
    stage(source, _support_files(), environment.database("control"), "person", NOW)


def _counts(environment: Environment) -> dict[str, int]:
    tables = (
        "record.runs", "record.events", "record.spans", "harness.partitions",
        "intake.adapters", "intake.reports", "intake.loads",
    )  # fmt: skip
    with environment.connect() as connection:
        return {
            t: int(connection.execute(f"SELECT count(*) FROM {t}").fetchone()[0])  # type: ignore[index]
            for t in tables
        }


@given(parsers.parse('the adapter "{name}" version {version:d} saved'))
def _(ctx: Ctx, lab: Environment, name: str, version: int) -> None:
    ctx.environment = lab
    ctx.files = _adapter_files(name=name, version=version)
    assert save(PgIntake(lab.database("intake")), ctx.files, "agent", NOW).added


@when(parsers.parse('files that differ are saved as "{name}" version {version:d}'))
def _(ctx: Ctx, name: str, version: int) -> None:
    assert ctx.environment is not None
    changed = _adapter_files(source=ROWS.replace('name=r["name"]', 'name="x"'), name=name)
    try:
        save(PgIntake(ctx.environment.database("intake")), changed, "agent", NOW)
    except Refusal as error:
        ctx.refusal = error


@then("the save is refused: a changed adapter is a new version")
def _(ctx: Ctx) -> None:
    assert ctx.refusal is not None
    assert "a changed adapter is a new version" in str(ctx.refusal)


@then("saving the same files again is the same version")
def _(ctx: Ctx) -> None:
    assert ctx.environment is not None
    again = save(PgIntake(ctx.environment.database("intake")), ctx.files, "agent", NOW)
    assert (again.id, again.added) == ("demo@1", False)
    assert _counts(ctx.environment)["intake.adapters"] == 1


@given('the synthetic support-desk export staged as "support-desk"')
def _(ctx: Ctx, lab: Environment) -> None:
    ctx.environment = lab
    _stage(lab)


@when(parsers.parse("the shipped langfuse adapter is tried on {n:d} groups"))
def _(ctx: Ctx, n: int) -> None:
    assert ctx.environment is not None
    ctx.counts = _counts(ctx.environment)
    files = shipped("langfuse").files
    intake = PgIntake(ctx.environment.database("intake"))
    ctx.answer = try_adapter(intake, files, "support-desk", n, runner_of({}), "agent", NOW)


@then("the try returns items, the report and the derived shape")
def _(ctx: Ctx) -> None:
    assert ctx.answer["saved"] == "langfuse@1"
    assert ctx.answer["items"]
    assert ctx.answer["report"]["passed"] is True, ctx.answer["report"]["checks"]
    assert ctx.answer["shape"]["cases"] == 10


@then("no row was written outside intake.adapters")
def _(ctx: Ctx) -> None:
    assert ctx.environment is not None
    after = _counts(ctx.environment)
    assert after == {**ctx.counts, "intake.adapters": ctx.counts["intake.adapters"] + 1}


@given("an adapter version saved and proposed, not approved")
@given("an adapter version saved and proposed")
def _(ctx: Ctx) -> None:
    assert ctx.environment is not None
    intake = PgIntake(ctx.environment.database("intake"))
    saved = save(intake, _desk_agent_files(), "agent", NOW)
    ctx.adapter = intake.saved(saved.id)
    ctx.answer = propose(intake, saved.id, "support-desk", Kit(), "agent", NOW)
    assert ctx.answer["proposed"] is True, ctx.answer


@when("a load spec naming it is submitted")
def _(ctx: Ctx) -> None:
    assert ctx.environment is not None
    ctx.counts = _counts(ctx.environment)
    try:
        spec_adapters(_spec("desk-agent@1"), ctx.environment.database("control"))
    except Refusal as error:
        ctx.refusal = error


@then("it is refused naming the adapter and its version")
def _(ctx: Ctx) -> None:
    assert ctx.refusal is not None
    assert "desk-agent@1 is not approved in this environment" in str(ctx.refusal)


@then("nothing is written")
def _(ctx: Ctx) -> None:
    assert ctx.environment is not None
    assert _counts(ctx.environment) == ctx.counts


@given("an adapter version approved in the lab's environment")
def _(ctx: Ctx, lab: Environment) -> None:
    intake = PgIntake(lab.database("intake"))
    saved = save(intake, _desk_agent_files(), "agent", NOW)
    ctx.adapter = intake.saved(saved.id)
    _approve(lab, ctx.adapter, "read the report")


@given('the synthetic support-desk export staged as "support-desk" in the export\'s environment')
def _(ctx: Ctx, server: Server) -> None:
    # The export's environment holds the session's loaded support desk (conftest's `loaded`):
    # it is not emptied, and this source has a name of its own beside the desk's.
    ctx.environment = server.export
    _stage(server.export, "support-desk-agent")
    save(PgIntake(server.export.database("intake")), _desk_agent_files(), "agent", NOW)


@when("a load spec in the export's environment names that version")
def _(ctx: Ctx) -> None:
    assert ctx.environment is not None
    try:
        spec_adapters(_spec("desk-agent@1"), ctx.environment.database("control"))
    except Refusal as error:
        ctx.refusal = error


@then("it is refused until it is approved there")
def _(ctx: Ctx) -> None:
    assert ctx.environment is not None
    assert ctx.adapter is not None
    assert ctx.refusal is not None
    assert "not approved in this environment" in str(ctx.refusal)
    _approve(ctx.environment, ctx.adapter, "read the report here")
    found = spec_adapters(_spec("desk-agent@1"), ctx.environment.database("control"))
    assert list(found) == ["desk-agent@1"]


@when("a person approves it with a reason")
def _(ctx: Ctx) -> None:
    assert ctx.environment is not None
    assert ctx.adapter is not None
    _approve(ctx.environment, ctx.adapter, "read the report and five cases")


@then("AdapterApproved records the person, the digest and the environment")
def _(ctx: Ctx) -> None:
    assert ctx.environment is not None
    assert ctx.adapter is not None
    with ctx.environment.connect() as connection:
        row = connection.execute(
            "SELECT actor_kind, actor_id, payload FROM record.events "
            "WHERE run = %s AND type = 'AdapterApproved'",
            (INTAKE_RUN,),
        ).fetchone()
    assert row is not None
    kind, person, payload = row
    assert (kind, person) == ("human", "ada")
    assert payload["digest"] == ctx.adapter.digest
    assert payload["environment"] == ctx.environment.name


@then("a load spec naming that version is accepted and loads")
def _(ctx: Ctx) -> None:
    assert ctx.environment is not None
    control = ctx.environment.database("control")
    spec = _spec("desk-agent@1")
    ctx.loading = load_spec(spec, control, None, spec_adapters(spec, control), Kit(), NOW)
    assert ctx.loading.state == "complete", ctx.loading.reason
    assert ctx.loading.written.cases > 0
