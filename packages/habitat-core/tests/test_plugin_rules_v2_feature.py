"""Step definitions for features/plugin_rules_v2.feature (design note 108 §1). Pure."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core import plugin_rules

scenarios("plugin_rules_v2.feature")

STORES = """
KEPT = []


def run(event, state, broker):
    KEPT.append(broker)
    return {"content": "x"}
"""
RETURNS = """
def run(event, state, broker):
    return broker
"""
PASSES = """
def helper(found):
    return found


def run(event, state, broker):
    return helper(broker)
"""
ONE_PARAMETER = """
def on_call(event):
    return None
"""
REACHES = """
import os


def on_call(event, state):
    open("/etc/passwd")
    return None
"""
COMPOSITE = """
def tools():
    return []


def run(event, state, broker):
    first = broker.call("find_user_id_by_email", {"email": "a@b.c"})
    second = broker.call("get_order_details", {"order_id": "#W1"})
    return {"content": first["content"] + second["content"]}
"""


class Ctx:
    def __init__(self) -> None:
        self.sources: list[tuple[str, tuple[str, ...]]] = []
        self.problems: list[list[plugin_rules.Problem]] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("version 2 source whose run() assigns broker to a module-level name")
def stores(ctx: Ctx) -> None:
    ctx.sources.append((STORES, ("run",)))


@given("version 2 source whose run() returns broker")
def returns(ctx: Ctx) -> None:
    ctx.sources.append((RETURNS, ("run",)))


@given("version 2 source whose run() passes broker to a helper")
def passes(ctx: Ctx) -> None:
    ctx.sources.append((PASSES, ("run",)))


@given("version 2 source whose on_call takes one parameter")
def one_parameter(ctx: Ctx) -> None:
    ctx.sources.append((ONE_PARAMETER, ("on_call",)))


@given(parsers.parse('version 2 source that imports "{module}" and calls "{name}"'))
def reaches(ctx: Ctx, module: str, name: str) -> None:
    ctx.sources.append((REACHES, ("on_call",)))


@given("version 2 source of a composite tool whose run() calls broker.call twice")
def composite(ctx: Ctx) -> None:
    ctx.sources.append((COMPOSITE, ("run", "tools")))


@when("it is checked")
@when("they are checked")
def check(ctx: Ctx) -> None:
    ctx.problems = [plugin_rules.source_problems_v2(s, hooks) for s, hooks in ctx.sources]


def rules_of(problems: list[plugin_rules.Problem]) -> set[str]:
    return {str(p["rule"]) for p in problems}


@then(parsers.parse('it is refused by the rule "{rule}" naming the line'))
def refused_line(ctx: Ctx, rule: str) -> None:
    (problems,) = ctx.problems
    found = [p for p in problems if p["rule"] == rule]
    assert found, problems
    assert all(int(p["line"]) > 1 for p in found)


@then(parsers.parse('both are refused by the rule "{rule}"'))
def both_refused(ctx: Ctx, rule: str) -> None:
    assert len(ctx.problems) == 2
    for problems in ctx.problems:
        assert rule in rules_of(problems), problems


@then(parsers.parse('it is refused by the rule "{rule}"'))
def refused(ctx: Ctx, rule: str) -> None:
    (problems,) = ctx.problems
    assert rule in rules_of(problems), problems


@then(parsers.parse('it is refused by the rules "{first}" and "{second}"'))
def refused_two(ctx: Ctx, first: str, second: str) -> None:
    (problems,) = ctx.problems
    assert {first, second} <= rules_of(problems), problems


@then("it has no problems")
def no_problems(ctx: Ctx) -> None:
    (problems,) = ctx.problems
    assert problems == []


def test_the_workspace_plugins_pass_the_rules() -> None:
    """The workspace's composite tool and guard are well-formed version 2 plugins."""
    from habitat_core.plugins import source_problems
    from tests.plugin_samples import workspace_plugin

    for name in ("find_order", "lookup_before_write"):
        assert source_problems(workspace_plugin(name)) == (), name


def test_answers_mean_what_the_protocol_says() -> None:
    answer = plugin_rules.answer_v2
    assert answer("on_call", None, 100) == ("pass", None, None)
    assert answer("on_call", {"refusal": "no"}, 100) == ("refuse", "no", None)
    assert answer("on_call", {"state": {"a": 1}}, 100) == ("pass", None, {"a": 1})
    assert answer("on_call", {"arguments": {"x": 1}}, 100)[0] == "call"
    assert answer("on_call", {"state": {"a": "x" * 200}}, 100)[0] == "error"
    assert answer("on_call", {"state": [1]}, 100)[0] == "error"
    assert answer("on_reply", {"note": "check"}, 100) == ("note", "check", None)
    assert answer("on_reply", {"content": "rewritten"}, 100)[0] == "error"
    assert answer("run", {"content": "x", "error": True}, 100) == (
        "result",
        {"content": "x", "error": True},
        None,
    )
    assert answer("before_model", {"edits": []}, 100) == ("edits", [], None)
    assert answer("tools", [], 100) == ("tools", [], None)
