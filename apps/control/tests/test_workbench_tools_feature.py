"""Step definitions for features/workbench_tools.feature (design note 150 §6)."""

from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from habitat_core.verification_types import VerificationMap, VerificationRow
from pytest_bdd import given, scenarios, then, when

from habitat_control.core.workbench import types as t
from habitat_control.shell.verification import load_policy

from .workbench_world import (
    BASELINE,
    CONSTITUTION,
    EXPERIMENT,
    LOOPS,
    TRACED,
    TRACED_RUN,
    World,
    world,
)

scenarios("workbench_tools.feature")

# The fixture is the frontend's recorded export, which an app's image does not hold.
pytestmark = pytest.mark.checkout

TRACED_CASE = "shopping_trip~j5361c007#87"


class Ctx:
    def __init__(self) -> None:
        self.world: World | None = None
        self.client: TestClient | None = None
        self.answer: Any = None
        self.lines: tuple[t.ActionLine, ...] = ()
        self.calls: list[t.Call] = []
        self.change: t.VerificationChange | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _world(ctx: Ctx) -> World:
    assert ctx.world is not None
    return ctx.world


def _client(ctx: Ctx) -> TestClient:
    if ctx.client is None:
        ctx.client = _world(ctx).client()
    return ctx.client


@given("the recorded experiment served with no verification policy")
def _no_policy(ctx: Ctx) -> None:
    ctx.world = world(policy=False)


@given("the recorded experiment served with the workspace's verification policy")
def _policy(ctx: Ctx) -> None:
    ctx.world = world()


@when("the tools are asked")
def _tools(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get("/api/tools")
    assert ctx.answer.status_code == 200


@then("there is none")
def _none(ctx: Ctx) -> None:
    assert t.ToolsView.model_validate(ctx.answer.json()) == t.ToolsView()


@when("a case's actions and a session's calls are asked")
def _actions(ctx: Ctx) -> None:
    client = _client(ctx)
    case = client.get(f"/api/cases/{quote(TRACED_CASE, safe='')}?run={TRACED_RUN}")
    detail = t.CaseDetail.model_validate(case.json())
    assert detail.decided is not None
    assert detail.other_way is not None
    ctx.lines = (*detail.decided.lines, *detail.other_way.lines)
    trace = client.get(f"/api/episodes/{TRACED}/trace?run={TRACED_RUN}")
    ctx.calls = [
        call for turn in t.SessionTrace.model_validate(trace.json()).turns for call in turn.calls
    ]


def _acted(ctx: Ctx) -> list[t.ActionLine]:
    found = [line for line in ctx.lines if line.kind == "action"]
    assert len(found) > 3
    return found


@then("each action is the tool's own name with its arguments, with no title")
def _own_names(ctx: Ctx) -> None:
    for line in _acted(ctx):
        assert line.tool is not None
        assert line.title is None
        assert line.text.split(":")[0] == line.tool
    first = next(line for line in _acted(ctx) if line.tool == "get_user_details")
    assert first.text == "get_user_details: kofi_verbeek_3668"


@then("none says whether it can be undone")
def _no_claim(ctx: Ctx) -> None:
    assert all(line.undoable is None for line in ctx.lines)
    tools = [call for call in ctx.calls if call.kind == "tool"]
    assert tools
    assert all(call.title is None and call.undoable is None for call in tools)


@then("an agent's tools are named with no title and no kind")
def _agent_tools(ctx: Ctx) -> None:
    view = t.AgentDetail.model_validate(_client(ctx).get("/api/agents/dev").json())
    assert view.tools
    assert all(tool.title is None and tool.kind is None for tool in view.tools)
    assert all(bar.title is None for bar in view.failures)


@then("each department's tools have the policy's titles and kinds")
def _titled(ctx: Ctx) -> None:
    view = t.ToolsView.model_validate(ctx.answer.json())
    policy = load_policy(CONSTITUTION)
    assert policy is not None
    assert [d.department for d in view.departments] == list(policy.departments)
    for department in view.departments:
        declared = policy.departments[department.department].tools
        assert [tool.tool for tool in department.tools] == list(declared)
        for tool in department.tools:
            assert tool.kind == declared[tool.tool].kind
            assert tool.title == (declared[tool.tool].title or tool.tool)
    airline = next(d for d in view.departments if d.department == "airline")
    cancel = next(tool for tool in airline.tools if tool.tool == "cancel_reservation")
    assert (cancel.title, cancel.kind) == ("Cancel the whole reservation", "irreversible_write")


@then("each action of a tool the policy names is its title with its main arguments")
def _titles(ctx: Ctx) -> None:
    policy = load_policy(CONSTITUTION)
    assert policy is not None
    airline = policy.departments["airline"].tools
    for line in _acted(ctx):
        assert line.tool in airline
        assert line.title == airline[line.tool].title
        assert line.text.startswith(str(line.title))
    first = next(line for line in _acted(ctx) if line.tool == "get_user_details")
    assert first.text == (
        "Get the details of a user, including their reservations: kofi_verbeek_3668"
    )


@then("it can be undone unless its kind is an irreversible write")
def _undoable(ctx: Ctx) -> None:
    policy = load_policy(CONSTITUTION)
    assert policy is not None
    airline = policy.departments["airline"].tools
    for line in _acted(ctx):
        assert line.tool is not None
        assert line.undoable == (airline[line.tool].kind != "irreversible_write")
    kinds = {airline[line.tool].kind for line in _acted(ctx) if line.tool}
    # The lines hold both: a search that can be undone, a booking that cannot.
    assert "irreversible_write" in kinds
    assert "read" in kinds
    tool = next(call for call in ctx.calls if call.kind == "tool")
    assert tool.undoable is True


def _row(department: str, kind: str, tool: str | None, check: str) -> VerificationRow:
    return VerificationRow(
        department=department,
        kind=kind,  # type: ignore[arg-type]
        tool=tool,
        title="Cancel the whole reservation" if tool else None,
        risk="irreversible" if tool else "reversible",
        tolerance=0.02 if tool else 0.1,
        decisions=12,
        failures=3,
        recommendation=check,  # type: ignore[arg-type]
    )


def _map(run: str, cancel: str) -> VerificationMap:
    return VerificationMap(
        run=run,
        experiment=EXPERIMENT,
        confidence=0.95,
        episodes=7,
        policy_digest="sha256:p",
        episodes_digest="sha256:e",
        rows=(
            _row("airline", "irreversible_write", "cancel_reservation", cancel),
            _row("airline", "hand_over", None, "none"),
            _row("airline", "final_reply", None, "person"),
        ),
    )


def _store(ctx: Ctx, found: VerificationMap) -> None:
    _world(ctx).stores.reports.put(found.run, "verification-map", "json", found.model_dump_json())


@when("the verification change is asked")
def _ask_change(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get(f"/api/experiments/{EXPERIMENT}/verification")
    if ctx.answer.status_code == 200:
        ctx.change = t.VerificationChange.model_validate(ctx.answer.json())


@when("the verification change of an experiment that is not on record is asked")
def _ask_unknown(ctx: Ctx) -> None:
    ctx.answer = _client(ctx).get("/api/experiments/no-such-experiment/verification")


@then("the answer is 404")
def _refused(ctx: Ctx) -> None:
    assert ctx.answer.status_code == 404


@given("verification maps stored for the baseline condition and for the latest learning loop")
def _two_maps(ctx: Ctx) -> None:
    _store(ctx, _map(BASELINE, "person"))
    _store(ctx, _map(LOOPS[3], "judge"))


@given("a verification map stored for the baseline condition alone")
def _one_map(ctx: Ctx) -> None:
    _store(ctx, _map(BASELINE, "person"))


@then(
    "it names both runs and has a row per kind of step, with its check at the baseline "
    "condition and now"
)
def _rows(ctx: Ctx) -> None:
    change = ctx.change
    assert change is not None
    assert (change.baseline_run, change.now_run) == (BASELINE, LOOPS[3])
    assert [
        (r.department, r.kind, r.title, r.check_baseline, r.check_now) for r in change.rows
    ] == [
        ("airline", "irreversible_write", "Cancel the whole reservation", "person", "judge"),
        ("airline", "hand_over", "A hand-over to a person", "none", "none"),
        ("airline", "final_reply", "The reply that ends it", "person", "person"),
    ]


@then("only the row whose check differs is marked changed")
def _changed(ctx: Ctx) -> None:
    assert ctx.change is not None
    assert [row.changed for row in ctx.change.rows] == [True, False, False]


@then("the experiment says where a person is asked now against the baseline condition")
def _people(ctx: Ctx) -> None:
    view = t.ExperimentView.model_validate(
        _client(ctx).get(f"/api/experiments/{EXPERIMENT}").json()
    )
    assert view.people == t.PeopleChange(
        asked_baseline=2, asked_now=1, changed=("Cancel the whole reservation",)
    )


@then("every row has its check at the baseline condition and none now")
def _one_side(ctx: Ctx) -> None:
    change = ctx.change
    assert change is not None
    assert (change.baseline_run, change.now_run) == (BASELINE, None)
    assert [row.check_baseline for row in change.rows] == ["person", "none", "person"]
    assert all(row.check_now is None and not row.changed for row in change.rows)


@then("the experiment says nothing of people")
def _no_people(ctx: Ctx) -> None:
    view = t.ExperimentView.model_validate(
        _client(ctx).get(f"/api/experiments/{EXPERIMENT}").json()
    )
    assert view.people is None
