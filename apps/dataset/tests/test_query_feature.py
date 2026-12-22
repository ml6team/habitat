"""Step definitions for features/query.feature (design note 159, B159.25). Offline."""

import json

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.core.filters import where_of
from habitat_dataset.core.query import Refused, one_select
from habitat_dataset.core.tools import SERVERS, Tool

scenarios("query.feature")


class Ctx:
    def __init__(self) -> None:
        self.sql = ""
        self.checked: str | Refused = Refused("")
        self.tools: list[Tool] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@when(parsers.re(r'the query "(?P<sql>.*)" is checked'))
def _(ctx: Ctx, sql: str) -> None:
    ctx.sql = sql
    ctx.checked = one_select(sql)


@then(parsers.parse('it is refused, saying "{reason}"'))
def _(ctx: Ctx, reason: str) -> None:
    assert isinstance(ctx.checked, Refused), ctx.checked
    assert reason in ctx.checked.reason


@then("it passes")
def _(ctx: Ctx) -> None:
    assert ctx.checked == ctx.sql.strip().rstrip(";")


@given("the tools of the interactions, traces and metrics servers")
def _(ctx: Ctx) -> None:
    assert sorted(SERVERS) == ["interactions", "metrics", "traces"]
    ctx.tools = [tool for tools in SERVERS.values() for tool in tools]
    assert sorted(f"{s}.{t.name}" for s, tools in SERVERS.items() for t in tools) == [
        "interactions.get", "interactions.search", "metrics.budget", "metrics.measure",
        "traces.get", "traces.list", "traces.query", "traces.schema",
    ]  # fmt: skip


@then("no tool's arguments or filters name a workspace or an environment")
def _(ctx: Ctx) -> None:
    for tool in ctx.tools:
        assert tool.arguments["additionalProperties"] is False
        properties = tool.arguments["properties"]
        names = set(properties)
        if "where" in properties:
            assert properties["where"]["additionalProperties"] is False
            names |= set(properties["where"]["properties"])
        assert not names & {"workspace", "environment", "database", "schema"}, tool.name
        # No argument's own schema offers one either.
        assert "workspace" not in json.dumps(properties)
        assert "environment" not in json.dumps(properties)


@then(parsers.parse('a filter named "{name}" is refused as unknown'))
def _(name: str) -> None:
    found = where_of({name: "another"})
    assert isinstance(found, Refused)
    assert "unknown filter" in found.reason
    assert isinstance(where_of({"workspace": "another"}), Refused)
