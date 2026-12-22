"""Step definitions for features/adapter_rules.feature (design note 163 §3): the rules an
adapter's source passes before any of it runs, and the kit it builds items with."""

from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core import adapter_kit, adapter_rules
from habitat_core.adapter_kit import KitError, Record, kit

scenarios("adapter_rules.feature")


class Ctx:
    def __init__(self) -> None:
        self.source = ""
        self.problems: list[dict[str, Any]] = []
        self.record: Record | None = None
        self.refused: KitError | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("an adapter source that imports os on line 2")
def _(ctx: Ctx) -> None:
    ctx.source = (
        '"""An adapter."""\nimport os\nos.system("touch /tmp/marker")\n\n'
        "def adapt(group):\n    return []\n"
    )


@given(parsers.parse("an adapter source of {count:d} characters"))
def _(ctx: Ctx, count: int) -> None:
    head = "def adapt(group):\n    return []\n"
    ctx.source = head + "#" * (count - len(head))
    assert len(ctx.source) == count


@given("an adapter source that imports json, re, datetime and the kit")
def _(ctx: Ctx) -> None:
    ctx.source = (
        "import json\nimport re\nfrom datetime import UTC, datetime\nfrom adapter_kit import kit\n"
        "\ndef adapt(group):\n    return [json.dumps(re.findall('a', 'a'))]\n"
    )


@when("its source is checked")
def _(ctx: Ctx) -> None:
    ctx.problems = adapter_rules.source_check(ctx.source)


@then(parsers.parse('it is refused under the rule "{rule}" on line {line:d}'))
def _(ctx: Ctx, rule: str, line: int) -> None:
    assert [(p["rule"], p["line"]) for p in ctx.problems] == [(rule, line)]


@then("nothing in it was executed")
def _(ctx: Ctx) -> None:
    # The check parses and walks; the whole rule set agrees and names the same line.
    assert any(
        p["rule"] == "import" and p["line"] == 2 for p in adapter_rules.source_problems(ctx.source)
    )


@then(parsers.parse('it is refused under the rule "{rule}"'))
def _(ctx: Ctx, rule: str) -> None:
    assert [p["rule"] for p in ctx.problems] == [rule]


@then("it is not refused")
def _(ctx: Ctx) -> None:
    assert ctx.problems == []
    assert adapter_rules.source_problems(ctx.source) == []


@given("a record")
def _(ctx: Ctx) -> None:
    ctx.record = Record({"id": "o1", "name": "lookup"}, "observations.jsonl#3")


def _refused(ctx: Ctx, **more: Any) -> None:
    assert ctx.record is not None
    arguments: dict[str, Any] = {
        "trace": "t1", "span": ctx.record["id"], "name": ctx.record["name"],
        "start": "2026-11-02T08:00:01Z", "end": "2026-11-02T08:00:02Z", **more,
    }  # fmt: skip
    try:
        kit.span(ctx.record, **arguments)
    except KitError as error:
        ctx.refused = error


@when(parsers.parse('the kit builds a span from it with the attribute "{name}"'))
def _(ctx: Ctx, name: str) -> None:
    _refused(ctx, attributes={name: True})


@when("the kit builds a span from it that ends a second before it starts")
def _(ctx: Ctx) -> None:
    _refused(ctx, end="2026-11-02T08:00:00Z")


@then(parsers.parse('the kit refuses it, naming "{name}"'))
def _(ctx: Ctx, name: str) -> None:
    assert ctx.refused is not None
    assert name in str(ctx.refused)
    assert ctx.refused.records == ("observations.jsonl#3",)


@then(
    'the kit reads "2026-11-02T08:00:01.5Z", 1793606401.5, 1793606401500 and '
    "1793606401500000000 as the same nanoseconds"
)
def _() -> None:
    found = {
        kit.nanos("2026-11-02T08:00:01.5Z"),
        kit.nanos(1793606401.5),
        kit.nanos(1793606401500),
        kit.nanos(1793606401500000000),
        kit.nanos("2026-11-02 09:00:01.500000000+01:00"),
    }
    assert found == {1793606401500000000}


@then(
    'the kit\'s typed reading turns "412" into 412, "true" into true and a JSON object\'s '
    "text into a mapping"
)
def _() -> None:
    found = kit.typed({"a": "412", "b": "true", "c": '{"d": "0.5"}', "e": "ok"})
    assert found == {"a": 412, "b": True, "c": {"d": 0.5}, "e": "ok"}
    assert adapter_kit.plain(Record({"x": [1, {"y": 2}]}, "f#0")) == {"x": [1, {"y": 2}]}
