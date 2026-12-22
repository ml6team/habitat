"""Step definitions for features/tool_lock.feature (design note 076). Offline."""

from pathlib import Path

import pytest
from habitat_core.domain import ToolSpec
from habitat_core.tool_grants import TOOL_LOCK_FILE, ToolLock
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.__main__ import main
from habitat_grader.core.tool_lock import offered_tools
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.tool_lock import tool_lock

from .memory_pack import module
from .memory_workspace import make_workspace

scenarios("tool_lock.feature")


class CounterEnvironment:
    """A pack whose customer has a tool of their own, as τ's telecom customers do."""

    def retrievals(self) -> tuple[str, ...]:
        return ()

    def catalogue(self) -> tuple[object, ...]:
        return ()

    def tools(self, task_id: str) -> tuple[ToolSpec, ...]:
        return (
            ToolSpec(name="reset_line", description="", parameters={}, kind="write"),
            ToolSpec(name="check_signal", description="", parameters={}, kind="read"),
            ToolSpec(
                name="toggle_airplane_mode",
                description="",
                parameters={},
                kind="write",
                side="customer",
            ),
        )


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.lock: ToolLock | None = None
        self.offered: tuple[str, ...] = ()


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path / "workspace")


def context_of(ctx: Ctx) -> GraderContext:
    loaded = load_context(ctx.root, importer=lambda _: module())
    assert isinstance(loaded, GraderContext), loaded
    return loaded


@given("the in-memory workspace, whose shop offers a search variant with one more tool")
def workspace(ctx: Ctx) -> None:
    make_workspace(ctx.root)


@given("a department whose pack offers a customer-side tool")
def counter(ctx: Ctx) -> None:
    pass


@when("the tool lock is written")
def write_lock(ctx: Ctx) -> None:
    ctx.lock = tool_lock(context_of(ctx))


@when("its tools are locked")
def lock_counter(ctx: Ctx) -> None:
    ctx.offered = offered_tools(CounterEnvironment())  # type: ignore[arg-type]


@when("the tool lock is written with the command line")
def write_with_cli(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    import habitat_grader.__main__ as cli

    monkeypatch.setattr(
        cli, "load_context", lambda root: load_context(root, importer=lambda _: module())
    )
    assert main(["tools", "lock", "--workspace", str(ctx.root)]) == 0


@then(parsers.parse('"{department}" grants "{a}", "{b}", "{c}" and "{d}", in that order'))
def grants(ctx: Ctx, department: str, a: str, b: str, c: str, d: str) -> None:
    assert ctx.lock is not None
    assert ctx.lock.departments == {department: (a, b, c, d)}


@then("only its agent-side tools are granted")
def agent_side_only(ctx: Ctx) -> None:
    assert ctx.offered == ("check_signal", "reset_line")


@then(
    parsers.parse(
        'the constitution holds tools.lock.json, which loads as a tool lock naming "{department}"'
    )
)
def lock_file(ctx: Ctx, department: str) -> None:
    path = ctx.root / "constitution" / TOOL_LOCK_FILE
    lock = ToolLock.model_validate_json(path.read_text(encoding="utf-8"))
    assert set(lock.departments) == {department}
    assert lock.departments[department] == ("cancel", "count", "look", "search")
