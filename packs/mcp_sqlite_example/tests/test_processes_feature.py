"""Step definitions for features/processes.feature (design note 044)."""

import pytest
from habitat_core.domain import ToolCall
from habitat_core.triage import process_problems
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_pack_library.core.tasks import TASKS
from habitat_pack_library.processes import PROCESSES, process_of
from habitat_pack_library.suite import LibrarySuite

scenarios("processes.feature")


class Ctx:
    def __init__(self) -> None:
        self.calls: tuple[ToolCall, ...] = ()
        self.label = ""
        self.problems: tuple[str, ...] = ()
        self.labels: dict[str, str] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse("gold calls {calls}"))
def gold(ctx: Ctx, calls: str) -> None:
    names = [c.strip().strip('"') for c in calls.split('", "')]
    ctx.calls = tuple(ToolCall(id=f"g{i}", name=n, arguments={}) for i, n in enumerate(names))


@given("the library pack")
def library() -> None:
    assert len(TASKS) >= 8


@when("the library pack labels them")
def labels(ctx: Ctx) -> None:
    ctx.label = process_of(ctx.calls)


@when("its catalogue is checked and every task's gold is labelled")
def every_task(ctx: Ctx) -> None:
    ctx.problems = process_problems(PROCESSES)
    suite = LibrarySuite()
    ctx.labels = {t.id: process_of(suite.gold(t.id)) for t in TASKS}


@then(parsers.parse('the label is "{label}"'))
def is_label(ctx: Ctx, label: str) -> None:
    assert ctx.label == label


@then("the catalogue has no problem")
def sound(ctx: Ctx) -> None:
    assert ctx.problems == ()


@then("every label is declared")
def declared(ctx: Ctx) -> None:
    known = {p.label for p in PROCESSES}
    assert set(ctx.labels.values()) <= known
    assert len(ctx.labels) == len(TASKS)
    # The catalogue exercises every process (32 tasks at the time of writing).
    assert set(ctx.labels.values()) == known, sorted(set(ctx.labels.values()))
