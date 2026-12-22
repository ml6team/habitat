"""Step definitions for features/report.feature (design note 163 §6). Offline: adapters run
through the kit's loop in this process, as a shipped adapter runs."""

from dataclasses import replace
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.core.derive import Loaded
from habitat_dataset.core.interchange import Problem
from habitat_dataset.core.report import Group, Report
from habitat_dataset.shell.adapters import InProcess, fixture_check, shipped

from .adapting import group, made, rows

scenarios("report.feature")

HEAD = "from adapter_kit import kit\n\n"
CALLS = ", attributes={'calls': len(CALLS)}"
SPAN = "kit.span(r, trace='t1', span=r['id'], name=r['name'], start=r['at'], duration_s=1{more})"


class Ctx:
    def __init__(self) -> None:
        self.groups: list[Group] = []
        self.source = ""
        self.report: Report | None = None
        self.loaded: Loaded | None = None
        self.fixture: list[Problem] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _adapter(body: str) -> str:
    return HEAD + "def adapt(group):\n    rs = group['records']['rows']\n" + body


def _problems(ctx: Ctx, check: str) -> list[Problem]:
    assert ctx.report is not None
    return list(ctx.report.checks[check])


WORDS = {"one": 1, "two": 2, "three": 3, "four": 4}


@given(parsers.re(r"a group of (?P<count>one|two|three|four) records$"))
def _(ctx: Ctx, count: str) -> None:
    ctx.groups = [group(rows(WORDS[count]))]


@given(parsers.parse('an adapter whose span sets the attribute "{attribute}"'))
def _(ctx: Ctx, attribute: str) -> None:
    more = f", attributes={{'{attribute}': 'x'}}"
    ctx.source = _adapter(f"    return [{SPAN.format(more=more)} for r in rs]\n")


@given("an adapter that makes spans of the first two records only")
def _(ctx: Ctx) -> None:
    ctx.source = _adapter(f"    return [{SPAN.format(more='')} for r in rs[:2]]\n")


@given("an adapter that makes spans of the first two records and skips the third with a reason")
def _(ctx: Ctx) -> None:
    ctx.source = _adapter(
        f"    return [{SPAN.format(more='')} for r in rs[:2]] + "
        "[kit.skip(rs[2], reason='a heartbeat, no work')]\n"
    )


@given("an adapter that counts its calls and puts the count on its span")
def _(ctx: Ctx) -> None:
    ctx.source = (
        HEAD + "CALLS = []\n\ndef adapt(group):\n    CALLS.append(1)\n"
        "    rs = group['records']['rows']\n"
        f"    return [{SPAN.format(more=CALLS)} for r in rs]\n"
    )


@given("an adapter whose span ends before it starts")
def _(ctx: Ctx) -> None:
    ctx.source = _adapter(
        "    return [kit.span(r, trace='t1', span=r['id'], name=r['name'], start=r['at'], "
        "end=r['at'] - 1) for r in rs]\n"
    )


@given("an adapter that gives both spans the same key in one trace")
def _(ctx: Ctx) -> None:
    ctx.source = _adapter(
        "    return [kit.span(r, trace='t1', span='same', name=r['name'], start=r['at'], "
        "duration_s=1) for r in rs]\n"
    )


@given("an adapter whose model span has -3 input tokens")
def _(ctx: Ctx) -> None:
    more = ", attributes={'gen_ai.operation.name': 'chat', 'gen_ai.usage.input_tokens': -3}"
    ctx.source = _adapter(f"    return [{SPAN.format(more=more)} for r in rs]\n")


@given(parsers.parse('a group of four records, three of them with a field "usage.total"'))
def _(ctx: Ctx) -> None:
    found = rows(4)
    for record in found[:3]:
        record["usage"] = {"total": 12}
    ctx.groups = [group(found)]


@given('an adapter that makes spans without reading "usage.total"')
def _(ctx: Ctx) -> None:
    ctx.source = _adapter(f"    return [{SPAN.format(more='')} for r in rs]\n")


@given("an adapter whose model span carries messages as JSON text and gen_ai.system")
def _(ctx: Ctx) -> None:
    more = (
        ", attributes={'gen_ai.operation.name': 'chat', 'gen_ai.system': 'acme', "
        '\'gen_ai.input.messages\': \'[{"role": "user", "content": "hi"}]\'}'
    )
    ctx.source = _adapter(f"    return [{SPAN.format(more=more)} for r in rs]\n")


@when("the report is made")
def _(ctx: Ctx) -> None:
    ctx.report, ctx.loaded = made(ctx.source, ctx.groups)


@then(parsers.parse('validity fails naming "{name}" and the span\'s records'))
def _(ctx: Ctx, name: str) -> None:
    found = _problems(ctx, "validity")
    assert found
    assert all(name in p.message for p in found)
    assert {p.records for p in found} == {("rows.jsonl#0",), ("rows.jsonl#1",)} or {
        r for p in found for r in p.records
    } >= {"rows.jsonl#0"}
    assert ctx.report is not None
    assert not ctx.report.passed


@then("accounting fails naming the third record's pointer")
def _(ctx: Ctx) -> None:
    (problem,) = _problems(ctx, "accounting")
    assert problem.records == ("rows.jsonl#2",)
    assert problem.group == "g1"


@then("accounting holds")
def _(ctx: Ctx) -> None:
    assert _problems(ctx, "accounting") == []
    assert ctx.report is not None
    assert ctx.report.passed


@then("the report counts one record skipped with its reason")
def _(ctx: Ctx) -> None:
    assert ctx.report is not None
    assert ctx.report.skipped == {"a heartbeat, no work": 1}


@then("determinism fails naming the group's key")
def _(ctx: Ctx) -> None:
    (problem,) = _problems(ctx, "determinism")
    assert problem.group == "g1"


@given("the shipped langfuse adapter with its expected items changed in one span's name")
def _(ctx: Ctx) -> None:
    ctx.source = "langfuse"


@when("its fixture is checked")
def _(ctx: Ctx) -> None:
    adapter = shipped("langfuse")
    changed: list[dict[str, Any]] = [dict(i) for i in adapter.expected]
    first = next(i for i in changed if i["item"] == "span")
    first["name"] = "renamed-in-expected"
    ctx.fixture = fixture_check(replace(adapter, expected=tuple(changed)), InProcess())
    assert fixture_check(adapter, InProcess()) == []


@then("the fixture check fails")
def _(ctx: Ctx) -> None:
    assert ctx.fixture


@then("the difference names the span and both names")
def _(ctx: Ctx) -> None:
    (problem,) = ctx.fixture
    assert problem.message.startswith("span ")
    assert "renamed-in-expected" in problem.message
    assert "name expected" in problem.message
    adapter = shipped("langfuse")
    first = next(i for i in adapter.expected if i["item"] == "span")
    assert first["name"] in problem.message
    assert f"{first['trace']}/{first['span']}" in problem.message


@then(parsers.parse('validity fails naming "{name}"'))
def _(ctx: Ctx, name: str) -> None:
    found = _problems(ctx, "validity")
    assert any(name in p.message for p in found), found


@then("validity fails naming the repeated key")
def _(ctx: Ctx) -> None:
    found = _problems(ctx, "validity")
    assert any("'same'" in p.message and "repeated" in p.message for p in found)
    assert any(set(p.records) == {"rows.jsonl#0", "rows.jsonl#1"} for p in found)


@then(parsers.parse('the unread fields list "{field}" at {percent:d}%'))
def _(ctx: Ctx, field: str, percent: int) -> None:
    assert ctx.report is not None
    assert {"stream": "rows", "field": field, "fill": percent / 100} in ctx.report.unread
    assert not any(u["field"] in ("id", "name", "at") for u in ctx.report.unread)


@then("the report does not fail for it")
def _(ctx: Ctx) -> None:
    assert ctx.report is not None
    assert ctx.report.passed


@then('the older forms list messages as JSON strings and the name "gen_ai.system"')
def _(ctx: Ctx) -> None:
    assert ctx.report is not None
    assert ctx.report.older_forms == {"gen_ai.system": 2, "messages as JSON strings": 2}


@then("the report does not fail for them")
def _(ctx: Ctx) -> None:
    assert ctx.report is not None
    assert ctx.report.passed


@given(parsers.parse('the shipped adapter "{name}"'))
def _(ctx: Ctx, name: str) -> None:
    ctx.source = name


@when("its own fixture is checked")
def _(ctx: Ctx) -> None:
    ctx.fixture = fixture_check(shipped(ctx.source), InProcess())


@then("the fixture check passes")
def _(ctx: Ctx) -> None:
    assert ctx.fixture == []
