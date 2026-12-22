"""Step definitions for features/located_turns.feature (design note 141 §1, §2). Offline: the
in-memory shop pack for grades, the desk pack with drawn splits for the judge."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import ToolCall
from habitat_core.episodes import EpisodeRecord, GradeReport
from habitat_core.screen import ActionCall, ActionJudgeRequest, ProposedAction
from habitat_core.splits import LOCK_FILE, SplitLock
from habitat_core.weakness import agent_actions
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.api import create_app
from habitat_grader.shell import selftest
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.replay import grade, scripted_record

from .desk_pack import make_desk_workspace, module_with_gold
from .desk_pack import module as desk_module
from .memory_pack import module as shop_module
from .memory_workspace import make_workspace

scenarios("located_turns.feature")


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.context: GraderContext | None = None
        self.lock: SplitLock | None = None
        self.record: EpisodeRecord | None = None
        self.report: GradeReport | None = None
        self.response: Any = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def shop(ctx: Ctx) -> GraderContext:
    if ctx.context is None:
        loaded = load_context(make_workspace(ctx.root / "shop"), importer=lambda _: shop_module())
        assert isinstance(loaded, GraderContext), loaded
        ctx.context = loaded
    return ctx.context


@given("the desk workspace with its splits drawn")
def desk(ctx: Ctx) -> None:
    workspace = make_desk_workspace(ctx.root / "desk")
    first = load_context(workspace, importer=lambda _: desk_module())
    assert isinstance(first, GraderContext), first
    lock = selftest.draw_splits(first)
    assert isinstance(lock, SplitLock)
    (workspace / "constitution" / LOCK_FILE).write_text(lock.model_dump_json())
    found = load_context(workspace, importer=lambda _: desk_module())
    assert isinstance(found, GraderContext), found
    ctx.context, ctx.lock = found, lock


def action_of(text: str) -> ProposedAction:
    """`calling <tool>[ on order "<id>"]`, `replying "<text>"` or `none`."""
    if text == "none":
        return ProposedAction(kind="none")
    if text.startswith("replying "):
        return ProposedAction(kind="reply", reply=text.removeprefix("replying ").strip('"'))
    name, _, order = text.removeprefix("calling ").partition(' on order "')
    arguments: dict[str, Any] = {"order": order.rstrip('"')} if order else {}
    call = ActionCall.model_validate({"name": name, "arguments": arguments})
    return ProposedAction(kind="calls", calls=(call,))


def judge(ctx: Ctx, action: str, task_id: str) -> None:
    assert ctx.context is not None
    request = ActionJudgeRequest(department="desk", task_id=task_id, action=action_of(action))
    client = TestClient(create_app(ctx.context))
    ctx.response = client.post("/actions/judge", json=request.model_dump(mode="json"))


@when(parsers.parse('an action {action} is judged on the sealed task "{task_id}"'))
def judged_sealed(ctx: Ctx, action: str, task_id: str) -> None:
    judge(ctx, action, task_id)


@when(parsers.parse('an action {action} is judged on the task "{task_id}"'))
def judged_unknown(ctx: Ctx, action: str, task_id: str) -> None:
    judge(ctx, action, task_id)


@when(parsers.parse("an action {action} is judged on a train task"))
def judged_train(ctx: Ctx, action: str) -> None:
    assert ctx.lock is not None
    judge(ctx, action, ctx.lock.departments["desk"].train[0])


@when(parsers.parse('a hand-over to "{to}" is judged on a train task with the owners "{owners}"'))
def handover_judged(ctx: Ctx, to: str, owners: str) -> None:
    assert ctx.context is not None
    assert ctx.lock is not None
    call = ActionCall.model_validate({"name": "hand_over", "arguments": {"to": to, "note": "x"}})
    request = ActionJudgeRequest(
        department="desk",
        task_id=ctx.lock.departments["desk"].train[0],
        action=ProposedAction(kind="calls", calls=(call,)),
        owners=tuple(owners.split(", ")),
    )
    client = TestClient(create_app(ctx.context))
    ctx.response = client.post("/actions/judge", json=request.model_dump(mode="json"))


@given(
    parsers.parse(
        'the desk workspace with its splits drawn, its tasks expecting cancel of order "{order}"'
    )
)
def desk_with_gold(ctx: Ctx, order: str) -> None:
    gold = (ToolCall(id="gold-0", name="cancel", arguments={"order": order}),)
    workspace = make_desk_workspace(ctx.root / "desk")
    first = load_context(workspace, importer=lambda _: module_with_gold(gold))
    assert isinstance(first, GraderContext), first
    lock = selftest.draw_splits(first)
    assert isinstance(lock, SplitLock)
    (workspace / "constitution" / LOCK_FILE).write_text(lock.model_dump_json())
    found = load_context(workspace, importer=lambda _: module_with_gold(gold))
    assert isinstance(found, GraderContext), found
    ctx.context, ctx.lock = found, lock


def _proposed(answer: str) -> ProposedAction:
    """`a reply "<text>"`, `a lookup of order "<id>"` or `a cancel of order "<id>"`."""
    if answer.startswith("a reply "):
        return ProposedAction(kind="reply", reply=answer.removeprefix("a reply ").strip('"'))
    name = "lookup" if answer.startswith("a lookup") else "cancel"
    order = answer.rsplit(" ", 1)[1].strip('"')
    call = ActionCall.model_validate({"name": name, "arguments": {"order": order}})
    return ProposedAction(kind="calls", calls=(call,))


GIVEN = (
    "with the due write (?P<due>\\S+)|without a due write|after the conversation looked it up"
    "|after the conversation made no call|without the calls made"
)


@when(parsers.re(rf"(?P<answer>.+) is judged on a train task (?P<given>{GIVEN})"))
def judged_with(ctx: Ctx, answer: str, given: str, due: str | None) -> None:
    assert ctx.context is not None
    assert ctx.lock is not None
    lookup = ActionCall.model_validate({"name": "lookup", "arguments": {"order": "ORD7731"}})
    made: tuple[ActionCall, ...] | None = (
        None if given == "without the calls made"
        else (lookup,) if given == "after the conversation looked it up" else ()
    )  # fmt: skip
    request = ActionJudgeRequest(
        department="desk", task_id=ctx.lock.departments["desk"].train[0],
        action=_proposed(answer), due=due if given.startswith("with the due") else "cancel",
        made=made,
    )  # fmt: skip
    if given == "without a due write":
        request = request.model_copy(update={"due": None})
    client = TestClient(create_app(ctx.context))
    ctx.response = client.post("/actions/judge", json=request.model_dump(mode="json"))


@then("a judge request naming neither a due write nor the calls made serialises without them")
def older_form() -> None:
    request = ActionJudgeRequest(
        department="desk", task_id="v1", action=ProposedAction(kind="reply", reply="Hi")
    )
    assert set(request.model_dump(mode="json")) == {"department", "task_id", "action"}


@then(parsers.parse("the judge refuses with {status:d}"))
def refused(ctx: Ctx, status: int) -> None:
    assert ctx.response.status_code == status, ctx.response.text


@then(parsers.parse('the judge answers "{judged_class}"'))
def answers(ctx: Ctx, judged_class: str) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    assert ctx.response.json() == {"judged": judged_class}


@given(parsers.parse('a record of the gold calls on the shop\'s task "{task}"'))
def gold_record(ctx: Ctx, task: str) -> None:
    department = shop(ctx).departments["shop"]
    ctx.record = scripted_record(department.environment, "shop", task, department.suite.gold(task))


@given(parsers.parse('a record that cancels order "{order}" on the shop\'s task "{task}"'))
def wrong_record(ctx: Ctx, order: str, task: str) -> None:
    department = shop(ctx).departments["shop"]
    call = ToolCall(id="a0", name="cancel", arguments={"order": order})
    ctx.record = scripted_record(department.environment, "shop", task, (call,))


@given(
    parsers.parse(
        'a record that only looks up order "{order}" on the shop\'s task "{task}", which '
        "expects a cancel naming its order id"
    )
)
def looked_up_only(ctx: Ctx, order: str, task: str) -> None:
    """Design note 144 §10.1 (B144.36): the expected write names its order by an id argument,
    so the locator can tell when its ids appeared; the record ends on the lookup's result."""
    gold = (ToolCall(id="gold-0", name="cancel", arguments={"order_id": order}),)
    loaded = load_context(make_workspace(ctx.root / "shop"), importer=lambda _: shop_module(gold))
    assert isinstance(loaded, GraderContext), loaded
    ctx.context = loaded
    department = loaded.departments["shop"]
    call = ToolCall(id="a0", name="look", arguments={"order": order})
    ctx.record = scripted_record(department.environment, "shop", task, (call,))


@when("the hash of its first call is altered and it is graded")
def altered(ctx: Ctx) -> None:
    assert ctx.record is not None
    calls = list(ctx.record.calls)
    calls[0] = calls[0].model_copy(update={"hash": "0" * 64})
    ctx.record = ctx.record.model_copy(update={"calls": tuple(calls)})
    ctx.report = grade(shop(ctx), ctx.record)


@when("it is graded")
def graded(ctx: Ctx) -> None:
    assert ctx.record is not None
    ctx.report = grade(shop(ctx), ctx.record)


def report(ctx: Ctx) -> GradeReport:
    assert ctx.report is not None
    return ctx.report


@then(parsers.parse('the outcome is "{outcome}" and the grade names no turn'))
def no_turn(ctx: Ctx, outcome: str) -> None:
    assert report(ctx).outcome == outcome
    assert report(ctx).turn is None
    assert "turn" not in report(ctx).model_dump(mode="json")


@then(parsers.parse('the outcome is "{outcome}"'))
def outcome_is(ctx: Ctx, outcome: str) -> None:
    assert report(ctx).outcome == outcome


@then(parsers.parse('the grade\'s turn is "{kind}" at action {action:d} on "{tool}"'))
def turn_is(ctx: Ctx, kind: str, action: int, tool: str) -> None:
    turn = report(ctx).turn
    assert turn is not None
    assert (turn.kind, turn.action, turn.tool) == (kind, action, tool), turn


@then(parsers.parse('the grade\'s turn reads "{text}"'))
def turn_reads(ctx: Ctx, text: str) -> None:
    turn = report(ctx).turn
    assert turn is not None
    assert turn.text == text


@then("the grade's turn is the decision after the record's last turn")
def turn_at_the_end(ctx: Ctx) -> None:
    """B144.36: the decision at the transcript's end: its index is the transcript's length
    (the prefix a screen asks again is the whole record), its action the next number."""
    assert ctx.record is not None
    turn = report(ctx).turn
    assert turn is not None
    transcript = ctx.record.transcript
    assert turn.turn == len(transcript)
    assert turn.action == len(agent_actions(transcript)) + 1
    assert transcript[: turn.turn] == transcript
