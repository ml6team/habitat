"""Design note 174 (B174.5): the chain's summary counts the learning loops it played."""

from dataclasses import dataclass, field

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.lab_report import scenario_chain_lines
from habitat_core.scenarios_report import ScenariosReport, scenarios_report

from .test_experiment_pages_feature import _stop_run, ended_seed

scenarios("../features/chain_summary.feature")


@dataclass
class Ctx:
    loops: list[ScenariosReport] = field(default_factory=list[ScenariosReport])
    lines: tuple[str, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('a learning loop played as "{name}" over {minutes:d} minutes'))
def played(ctx: Ctx, name: str, minutes: int) -> None:
    ctx.loops.append(
        ScenariosReport(loop=1, agent="kai", store="telecom", name=name, minutes=float(minutes))
    )


@given("two seed jobs that recorded only that the chain stopped before learning loop 3")
def two_seeds(ctx: Ctx) -> None:
    ctx.loops.extend(scenarios_report(ended_seed()) for _ in range(2))
    assert all(loop.not_played for loop in ctx.loops[-2:])


@given("the run that recorded the chain's stop and played only the final checkpoint")
def stop_run(ctx: Ctx) -> None:
    found = scenarios_report(_stop_run(ended=True, searches=False))
    assert found.chain is not None
    assert found.name is None
    assert found.not_played is None
    ctx.loops.append(found)


@given(parsers.parse('a loop that stopped because "{why}"'))
def stopped_loop(ctx: Ctx, why: str) -> None:
    ctx.loops.append(ScenariosReport(loop=2, stopped=why))


@when("the chain's summary is written")
def written(ctx: Ctx) -> None:
    ctx.lines = scenario_chain_lines("harness-x", ctx.loops)


@then(parsers.parse("it counts {n:d} learning loop"))
@then(parsers.parse("it counts {n:d} learning loops"))
def counts(ctx: Ctx, n: int) -> None:
    assert ctx.lines[0] == f"# Chain `harness-x`: {n} learning loops", ctx.lines


@then('no line names a loop "None"')
def no_none(ctx: Ctx) -> None:
    assert not any(line.startswith("- None") for line in ctx.lines), ctx.lines


@then("its lines are, in order:")
def lines_in_order(ctx: Ctx, datatable: list[list[str]]) -> None:
    expected = [row[0] for row in datatable[1:]]
    assert [line for line in ctx.lines if line] == expected, ctx.lines


@then(parsers.parse('a line reads "{text}"'))
def a_line(ctx: Ctx, text: str) -> None:
    assert text in ctx.lines, ctx.lines
