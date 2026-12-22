"""Step definitions for features/pool_supply.feature (design note 176, part 1b: eligible
supply in a pool)."""

from dataclasses import dataclass, field

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.pool_supply import PoolTask, Supply, fault_kinds, faults_of, group_of, supply

scenarios("../features/pool_supply.feature")


@dataclass
class Ctx:
    tasks: tuple[PoolTask, ...] = ()
    catalogue: frozenset[str] = frozenset()
    found: tuple[Supply, ...] = ()
    caps: tuple[int, ...] = field(default_factory=tuple[int, ...])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _fixes(cell: str) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for part in cell.split(","):
        requestor, name = part.split()
        found.append((requestor, name))
    return tuple(found)


@given("these tasks with their required fixes:")
def tasks(ctx: Ctx, datatable: list[list[str]]) -> None:
    _, *rows = datatable
    ctx.tasks = tuple(PoolTask(id=task, fixes=_fixes(fixes)) for task, fixes in rows)


@given(parsers.parse('the catalogue holds "{task}"'))
def catalogue(ctx: Ctx, task: str) -> None:
    ctx.catalogue = ctx.catalogue | {task}


@when(parsers.parse("the supply is counted with caps {caps}"))
def counted(ctx: Ctx, caps: str) -> None:
    ctx.caps = tuple(int(c) for c in caps.replace(" and ", ", ").split(", "))
    ctx.found = supply(ctx.tasks, ctx.catalogue, ctx.caps)


@then(parsers.parse('no group of the supply is "{group}"'))
def no_group(ctx: Ctx, group: str) -> None:
    for counted in ctx.found:
        assert group not in counted.members


@then(parsers.parse('the group of "{task}" is "{group}"'))
def group(task: str, group: str) -> None:
    assert group_of(task) == group


@then(parsers.parse("under cap {cap:d} the supply holds {groups:d} groups"))
def holds(ctx: Ctx, cap: int, groups: int) -> None:
    (found,) = [s for s in ctx.found if s.cap == cap]
    assert found.groups == groups


@then(parsers.parse('the faults of "{task}" are "{faults}"'))
def faults(task: str, faults: str) -> None:
    assert faults_of(task) == tuple(faults.split(", "))


@then(parsers.parse('the fault "{fault}" is of the kind "{kind}"'))
def kind(ctx: Ctx, fault: str, kind: str) -> None:
    assert fault_kinds(ctx.tasks)[fault] == frozenset({kind})


@then("the supply reads:")
def reads(ctx: Ctx, datatable: list[list[str]]) -> None:
    header, *rows = datatable
    for row in rows:
        cells = dict(zip(header, row, strict=True))
        (found,) = [s for s in ctx.found if s.cap == int(cells["cap"])]
        assert found.groups == int(cells["groups"])
        for kind in ("toggle", "customer action", "line fix", "transfer"):
            assert found.by_kind.get(kind, 0) == int(cells[kind]), (cells["cap"], kind)
