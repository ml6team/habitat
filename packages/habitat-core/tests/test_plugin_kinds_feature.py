"""Step definitions for features/plugin_kinds.feature (design note 108 §1, §9). Pure."""

import json

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.plugin_kinds import Manifest, manifest_problems, provided_problems
from habitat_core.plugins import Plugin, plugin_content, plugin_id, source_problems
from tests.plugin_samples import COMPOSITE_SOURCE, FIND_ORDER_TOOL, GUARD_SOURCE

scenarios("plugin_kinds.feature")

# The seed argument_repair plugin as recorded before version 2: its content's keys and its id
# (computed at c678bb3, before note 108).
SEED_KEYS = ["entrypoint", "hooks", "name", "protocol", "source"]


class Ctx:
    def __init__(self) -> None:
        self.cases: list[tuple[Manifest, tuple[str, ...], frozenset[str] | None]] = []
        self.answers: object = None
        self.problems: list[tuple[str, ...]] = []
        self.plugin: Plugin | None = None
        self.recorded = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def manifest(**fields: object) -> Manifest:
    return Manifest.model_validate(fields)


@given(
    parsers.parse('a version 2 plugin of the kind "{kind}" that defines "{first}" and "{second}"')
)
def two_hooks(ctx: Ctx, kind: str, first: str, second: str) -> None:
    ctx.cases.append((manifest(kind=kind), (first, second), None))


@given(
    parsers.parse(
        'a version 2 composite tool whose tools() offers "{offered}" and whose manifest '
        'provides "{declared}"'
    )
)
def mismatch(ctx: Ctx, offered: str, declared: str) -> None:
    ctx.cases.append(
        (
            manifest(kind="composite_tool", provides=[{**FIND_ORDER_TOOL, "name": declared}]),
            ("run", "tools"),
            None,
        )
    )
    ctx.answers = [{**FIND_ORDER_TOOL, "name": offered}]


@given(
    parsers.parse('a version 2 composite tool that provides "{name}", which the department offers')
)
def shadows(ctx: Ctx, name: str) -> None:
    ctx.cases.append(
        (
            manifest(kind="composite_tool", provides=[{**FIND_ORDER_TOOL, "name": name}]),
            ("run", "tools"),
            frozenset({name, "cancel_pending_order"}),
        )
    )


@given(
    parsers.parse(
        'a version 2 plugin of the kind "{kind}" whose manifest declares {writes:d} write'
    )
)
def one_write(ctx: Ctx, kind: str, writes: int) -> None:
    ctx.cases.append((manifest(kind=kind, writes=writes), ("on_result",), None))


@given(parsers.parse("a version 2 composite tool whose manifest declares {writes:d} writes"))
def two_writes(ctx: Ctx, writes: int) -> None:
    write_tool = {**FIND_ORDER_TOOL, "effect": "write"}
    ctx.cases.append(
        (
            manifest(kind="composite_tool", writes=writes, provides=[write_tool]),
            ("run", "tools"),
            None,
        )
    )


@given(parsers.parse("a version 2 plugin whose manifest caps its state at {size:d} bytes"))
def state_cap(ctx: Ctx, size: int) -> None:
    ctx.cases.append((manifest(kind="prerequisite_guard", state_bytes=size), ("on_call",), None))


@given(parsers.parse('a version 2 plugin of the kind "{kind}"'))
def reserved(ctx: Ctx, kind: str) -> None:
    ctx.cases.append((manifest(kind=kind, provides=[FIND_ORDER_TOOL]), ("run", "tools"), None))


@when("it is checked")
@when("they are checked")
def check(ctx: Ctx) -> None:
    ctx.problems = [manifest_problems(m, hooks) for m, hooks, _ in ctx.cases]
    if ctx.answers is not None:
        ctx.problems[0] = (*ctx.problems[0], *provided_problems(ctx.cases[0][0], ctx.answers))


@when("it is checked against the department's tools")
def check_tools(ctx: Ctx) -> None:
    ctx.problems = [manifest_problems(m, hooks, tools) for m, hooks, tools in ctx.cases]


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    (problems,) = ctx.problems
    assert any(name in p for p in problems), problems


@then(parsers.parse('both are refused naming "{name}"'))
def both_refused(ctx: Ctx, name: str) -> None:
    assert len(ctx.problems) == 2
    for problems in ctx.problems:
        assert any(name in p for p in problems), problems


@given(parsers.parse('the seed plugin "{name}" as recorded before version 2'))
def seed(ctx: Ctx, name: str) -> None:
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[3]
        / "examples"
        / "commerce-demo"
        / "plugins"
        / f"{name}.py"
    ).read_text(encoding="utf-8")
    ctx.plugin = Plugin(name=name, hooks=("on_call",), source=source)
    ctx.recorded = plugin_id(ctx.plugin)


@when("its id is computed now")
def id_now(ctx: Ctx) -> None:
    assert ctx.plugin is not None
    ctx.plugin = Plugin.model_validate(json.loads(plugin_content(ctx.plugin)))


@then("it equals the recorded id")
def same_id(ctx: Ctx) -> None:
    assert ctx.plugin is not None
    assert plugin_id(ctx.plugin) == ctx.recorded
    assert source_problems(ctx.plugin) == ()


@then(parsers.parse('its content holds no "{first}" or "{second}" key'))
def no_keys(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.plugin is not None
    content = json.loads(plugin_content(ctx.plugin))
    assert sorted(content) == SEED_KEYS
    assert first not in content and second not in content  # noqa: PT018


def test_the_samples_are_well_formed() -> None:
    """The test sources themselves pass the rules, so a refusal above is the manifest's."""
    from tests.plugin_samples import v2

    guard = v2("guard", GUARD_SOURCE, {"kind": "prerequisite_guard"})
    composite = v2(
        "find_order", COMPOSITE_SOURCE,
        {"kind": "composite_tool", "tools": ["find_user_id_by_email", "get_order_details"],
         "provides": [FIND_ORDER_TOOL]},
    )  # fmt: skip
    assert source_problems(guard) == ()
    assert source_problems(composite) == ()
