"""Step definitions for features/workbench_agent.feature (design note 150 §6)."""

from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.organisation import Organisation
from pytest_bdd import given, scenarios, then, when

from habitat_control.core.workbench import types as t
from habitat_control.core.workbench.agents import agent_cases, failure_bars
from habitat_control.core.workbench.cases import Played
from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.experiments import Record
from habitat_control.core.workbench.reading import read_run

from .workbench_world import BASELINE, EXPERIMENT, LOOPS, World, world

scenarios("workbench_agent.feature")

# The fixture is the frontend's recorded export, which an app's image does not hold.
pytestmark = pytest.mark.checkout

AGENT = "dev"
ADDED_IN_LOOP_1 = "If a tool returns a payment validation error"


class Ctx:
    def __init__(self) -> None:
        self.world: World = world()
        self.client: TestClient | None = None
        self.answer: Any = None
        self.view: t.AgentDetail | None = None
        self.bars: tuple[tuple[t.FailureBar, ...], int] | None = None
        self.record: Record | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _client(ctx: Ctx) -> TestClient:
    if ctx.client is None:
        ctx.client = ctx.world.client()
    return ctx.client


def _view(ctx: Ctx) -> t.AgentDetail:
    assert ctx.view is not None
    return ctx.view


def _record(ctx: Ctx) -> Record:
    stores = ctx.world.stores
    readings = {}
    for run in (BASELINE, *LOOPS):
        log = stores.runs.log(run)
        assert log is not None
        readings[run] = read_run(run, log.read())
    return Record(rows=stores.runs.experiments(), readings=readings)


@given("the recorded experiment with four learning loops")
def _recorded() -> None:
    pass


@when("an agent the experiment does not name is asked")
def _unknown_agent(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get(f"/api/agents/nobody?experiment={EXPERIMENT}")


@when("an agent is asked of an experiment that is not on record")
def _unknown_experiment(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get(f"/api/agents/{AGENT}?experiment=no-such-experiment")


@then("the answer is 404")
def _refused(ctx: Ctx) -> None:
    assert ctx.answer.status_code == 404


@when("the agent the first and third loops changed is asked")
def _ask(ctx: Ctx) -> None:
    ctx.client = None
    ctx.answer = _client(ctx).get(f"/api/agents/{AGENT}?experiment={EXPERIMENT}")
    assert ctx.answer.status_code == 200, ctx.answer.text
    ctx.view = t.AgentDetail.model_validate(ctx.answer.json())


@then("its instructions are numbered lines of what it is told as it stands")
def _instructions(ctx: Ctx) -> None:
    lines = _view(ctx).instructions
    assert [line.n for line in lines] == list(range(1, len(lines) + 1))
    assert lines[0].text == "You are a customer service agent."
    assert all(line.text and "\n" not in line.text for line in lines)
    assert any(line.text.startswith("Read the start of a customer service") for line in lines)


@then("the lines its first loop's adopted instructions added say loop 1")
def _new_lines(ctx: Ctx) -> None:
    new = [line for line in _view(ctx).instructions if line.new_in_loop is not None]
    assert {line.new_in_loop for line in new} == {1}
    assert len(new) == 3
    assert new[0].text.startswith(ADDED_IN_LOOP_1)


@then("the lines it started with name no loop")
def _old_lines(ctx: Ctx) -> None:
    old = [line for line in _view(ctx).instructions if line.new_in_loop is None]
    assert len(old) >= 5
    assert not any(line.text.startswith(ADDED_IN_LOOP_1) for line in old)
    assert old[0].n == 1


@then("its failures are bars by located kind and tool, most first, each with its tool's title")
def _bars(ctx: Ctx) -> None:
    bars = _view(ctx).failures
    assert bars
    assert [bar.count for bar in bars] == sorted((bar.count for bar in bars), reverse=True)
    assert len({(bar.kind, bar.tool) for bar in bars}) == len(bars)
    kinds = {"missing_write", "wrong_write", "tool_error", "transfer", "misroute"}
    assert {bar.kind for bar in bars} <= kinds
    # As the runs of the processes recorded Dev's twelve failed visits.
    assert {(bar.kind, bar.tool, bar.count) for bar in bars} == {
        ("transfer", "transfer_to_human_agents", 3),
        ("wrong_write", "cancel_reservation", 3),
        ("tool_error", "book_reservation", 2),
        ("missing_write", "book_reservation", 1),
        ("missing_write", "update_reservation_flights", 1),
        ("tool_error", "update_reservation_flights", 1),
        ("wrong_write", "update_reservation_flights", 1),
    }
    assert bars[0].title == "Transfer the user to a human agent, with a summary of the user's issue"
    assert all(bar.title for bar in bars if bar.tool)


@then("the bars and the count not located sum to its failed steps in its last cases")
def _sum(ctx: Ctx) -> None:
    view = _view(ctx)
    cases = t.CasesPage.model_validate(
        _client(ctx).get(f"/api/cases?experiment={EXPERIMENT}&agent={AGENT}&limit=500").json()
    ).cases
    assert [(c.run, c.case) for c in cases[:20]] == [(c.run, c.case) for c in view.last_cases]
    failed = sum(
        step.agent == AGENT and step.outcome == "wrong"
        for case in cases[:20]
        for step in case.steps
    )
    assert failed == 12
    assert sum(bar.count for bar in view.failures) + view.not_located == failed


@given("the same record without the visits' located failures or the archives' located turns")
def _unlocated(ctx: Ctx) -> None:
    ctx.record = _record(ctx)


@when("that agent's failures are counted")
def _count(ctx: Ctx) -> None:
    assert ctx.record is not None
    cases = [case for case, _ in agent_cases(EXPERIMENT, ctx.record, AGENT)[:20]]
    ctx.bars = failure_bars(cases, AGENT, "airline", Played(), {}, Declared())
    ctx.answer = sum(s.agent == AGENT and s.outcome == "wrong" for c in cases for s in c.steps)


@then("every failed step counts as not located and there is no bar")
def _all_unlocated(ctx: Ctx) -> None:
    assert ctx.bars is not None
    bars, unlocated = ctx.bars
    assert bars == ()
    assert unlocated == ctx.answer > 0


@then("it asks nobody")
def _asks_nobody(ctx: Ctx) -> None:
    assert _view(ctx).asks == ()


@given("an organisation document with a control on its role's actions")
def _control(ctx: Ctx) -> None:
    ctx.world = replace(
        ctx.world,
        controls=Organisation.model_validate(
            {
                "units": {
                    "airline": {
                        "roles": {
                            "reservations": {"charter": "Books and cancels.", "agents": [AGENT]},
                            "controller": {"person": True},
                        },
                        "steps": [{"id": "serve", "role": "reservations"}],
                        "controls": [
                            {
                                "actions": ["cancel_reservation", "send_certificate"],
                                "above_eur": 250,
                                "requires": "controller",
                            }
                        ],
                    }
                }
            }
        ),
    )


@then("it asks the role the control names, above its limit, and no person is named")
def _asks(ctx: Ctx) -> None:
    assert _view(ctx).asks == (
        t.Asks(
            role="controller",
            actions=("cancel_reservation", "send_certificate"),
            above=250.0,
            unit="EUR",
        ),
    )
    # Another agent of the experiment, whose role has no control, still asks nobody.
    other = _client(ctx).get(f"/api/agents/fatima?experiment={EXPERIMENT}").json()
    assert other["asks"] == []


@then("its headline counts its steps in its last cases and at the baseline condition")
def _headline(ctx: Ctx) -> None:
    view = _view(ctx)
    # Dev serves a step of each journey: 15 cases in the five runs, 3 at the baseline.
    assert (view.headline.last.of, view.headline.last.cases) == (15, 15)
    assert (view.headline.baseline.right, view.headline.baseline.of) == (1, 3)
    assert view.headline.baseline.cases == 3
    assert view.headline.last.right == 3
    assert (view.agent, view.name, view.department) == (AGENT, "Dev", "airline")
    assert view.title


@then("its last cases are its cases in the runs of the processes, newest first")
def _last(ctx: Ctx) -> None:
    last = _view(ctx).last_cases
    assert len(last) == 15
    assert [case.run for case in last[:3]] == [LOOPS[3]] * 3
    assert [case.run for case in last[-3:]] == [BASELINE] * 3
    assert sum(case.outcome == "right" for case in last) == 1


@then(
    "its changes are listed newest first, each adopted or tried with its loop, and the start last"
)
def _changes(ctx: Ctx) -> None:
    changes = _view(ctx).changes
    assert [(c.loop, c.what, c.mark) for c in changes] == [
        (4, "model", "tried"),
        (4, "instructions", "tried"),
        (3, "model", "now"),
        (3, "instructions", "tried"),
        (3, "tools", "now"),
        (1, "model", "tried"),
        (1, "instructions", "now"),
        (None, "instructions", "start"),
    ]
    assert changes[2].sentence == "A new model for Dev: Qwen3.5 2B, low reasoning"
    assert changes[6].sentence == "New instructions for Dev"


@then("its model is the option its latest adopted model change put it on")
def _model(ctx: Ctx) -> None:
    assert _view(ctx).model == "Qwen3.5 2B, low reasoning"
    tools = {tool.tool: tool for tool in _view(ctx).tools}
    assert tools["cancel_reservation"].kind == "irreversible_write"
    assert tools["cancel_reservation"].title == "Cancel the whole reservation"


@then("no run is live, so it is doing nothing now")
def _now(ctx: Ctx) -> None:
    assert _view(ctx).now is None


@when("an agent is asked with no experiment named")
def _default(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get(f"/api/agents/{AGENT}")


@then("the answer is the same as with the recorded experiment named")
def _same(ctx: Ctx) -> None:
    assert ctx.answer.status_code == 200
    named = _client(ctx).get(f"/api/agents/{AGENT}?experiment={EXPERIMENT}")
    assert ctx.answer.json() == named.json()
