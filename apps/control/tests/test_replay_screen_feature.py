"""Step definitions for features/replay_screen.feature (design note 141 §1, §2). Offline: the
reference workspace on fake env, rollout and grader services whose grader locates turns,
whose rollout answers `/step` from the resolve instructions it was sent, and whose judge
classes an answer by its kind and task."""

import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.context import context_id
from habitat_core.domain import Message, ModelEndpoint, ToolCall, ToolResult, Turn
from habitat_core.episodes import Outcome, Usage
from habitat_core.lab_types import LabConfig, LocatedTurn, ScreenPoint, TurnKind
from habitat_core.screen import ActionCall, ProposedAction, StepAnswer
from habitat_core.traces import meter_tag_of
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell import lab_stack
from habitat_control.shell.lab import (
    Diagnosed,
    LoadedLab,
    ScreenAsk,
    Screened,
    StepFailedError,
    StepStoppedError,
    load_layers,
    spec_file,
)
from habitat_control.shell.lab_stack import SCREEN_IN_FLIGHT, LabLearners, StackExecutor
from habitat_control.shell.meter import episode_tag
from habitat_control.shell.runner import TransientError, ensure_run, store_context

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("replay_screen.feature")

SPEC = "layers-screen"
RUN = f"exp-{SPEC}-layers-s0"
START = "Follow the policy."
ASKS_FIRST = "Ask the customer before you cancel anything."
CANCELS_TOO = "Cancel what the customer asks you to cancel."
GREETING = Message(role="agent", content="Hi!")


def transcript(order: str) -> tuple[Turn, ...]:
    return (
        GREETING,
        Message(role="customer", content=f"Cancel my order {order}."),
        ToolCall(id="a0", name="get_order_details", arguments={"order_id": order}),
        ToolResult(call_id="a0", content="pending"),
        ToolCall(id="a1", name="cancel_pending_order", arguments={"order_id": order}),
        ToolResult(call_id="a1", content="cancelled"),
    )


def located(kind: TurnKind, seat: str | None = None) -> LocatedTurn:
    return LocatedTurn(
        kind=kind, action=2, turn=4, seat=seat, tool="cancel_pending_order", text=f"a {kind}"
    )


def outcomes(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
    del resolve, department
    return ("pass" if task == "3" else "fail"), False


PROPOSAL = "Shall I cancel #W2?"


def answered(body: dict[str, Any]) -> StepAnswer:
    """The start and the second variant cancel; the first variant asks the customer first,
    naming the order it proposes to cancel."""
    resolve = ((body["agent"].get("context") or {}).get("instructions") or {}).get("resolve")
    action = (
        ProposedAction(kind="reply", reply=PROPOSAL)
        if resolve == ASKS_FIRST
        else ProposedAction(
            kind="calls",
            calls=(ActionCall(name="cancel_pending_order", arguments={"order_id": "#W1"}),),
        )
    )
    usage = Usage(role=f"agent.{body['agent']['id']}.resolve", calls=1, input_tokens=100,
                  output_tokens=10)  # fmt: skip
    return StepAnswer(action=action, usage=(usage,))


def judged(body: dict[str, Any]) -> str:
    """A cancel is wrong on task 1 and expected on task 3; a reply naming #W2 proposes the
    due cancel (design note 144 §4a, as the grader's judge would on a task expecting #W2's),
    any other reply is a message."""
    if body["action"]["kind"] == "reply":
        proposed = body.get("due") == "cancel_pending_order" and "#W2" in body["action"]["reply"]
        return "expected_proposal" if proposed else "message"
    return "expected_write" if body["task_id"] == "3" else "wrong_write"


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.settings = dataclasses.replace(settings_for(self.root, tmp / "runs"), judges=None)
        self.fakes = FakeServices(behaviour=outcomes, step_answer=answered, judge_answer=judged)
        self.fakes.intent = "cancel"
        self.executor: StackExecutor | None = None
        self.diagnosis: Diagnosed | None = None
        self.start: LabConfig | None = None
        self.variants: tuple[LabConfig, ...] = ()
        self.screened: Screened | None = None
        self.error: BaseException | None = None
        self.sessions_before = 0


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def write_spec(root: Path) -> LoadedLab:
    spec = {
        "version": 0, "kind": "layers", "profile": "local", "agent": "gus",
        "departments": ["retail"], "seeds": [0], "budget": {"tokens": 50_000_000},
        "panel": {"tasks": 2, "repeats": 1},
        "layers": {"prompt": {"budget": 8, "minibatch": 2, "validation_limit": 1,
                              "components": ["resolve"], "attempts": 2}},
        "policy": {"schedule": "phases", "diagnose": 3, "promote_probability": 0.6},
        "priors": {"episode_usd": 0.01, "episode_tokens": 1_000, "round_tokens": 100},
        "measure": False,
    }  # fmt: skip
    path = spec_file(root, "constitution", SPEC)
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    workspace = load_workspace(root)
    assert isinstance(workspace, Workspace), workspace
    found = load_layers(path, SPEC, models=workspace.models, profile="local")
    assert isinstance(found, LoadedLab), found
    return found


def executor(ctx: Ctx) -> StackExecutor:
    if ctx.executor is None:
        learners = LabLearners(
            context=lambda _: None,  # type: ignore[arg-type,return-value]
            harness=lambda _: None,  # type: ignore[arg-type,return-value]
            searcher=None,  # type: ignore[arg-type]
        )
        ensure_run(ctx.settings, RUN, 0)
        ctx.executor = StackExecutor(
            settings=ctx.settings, services=REGISTRY, run_id=RUN, spec=write_spec(ctx.root).spec,
            seed=0, learners=learners, client=ctx.fakes.client,
        )  # fmt: skip
    return ctx.executor


def diagnosed(ctx: Ctx) -> Diagnosed:
    if ctx.diagnosis is None:
        found = executor(ctx)
        ctx.start = found.plan().baseline
        ctx.diagnosis = found.diagnose(ctx.start, 3, 0)
    return ctx.diagnosis


def variant(ctx: Ctx, resolve: str) -> LabConfig:
    assert ctx.start is not None
    found = executor(ctx)
    start = found.context_of(ctx.start)
    changed = start.model_copy(update={"instructions": {**start.instructions, "resolve": resolve}})
    store_context(ctx.settings, found.store(), changed)
    return ctx.start.model_copy(update={"context": context_id(changed)})


@given(
    parsers.parse(
        'a diagnosis on fake services with a wrong write on task "{wrong}" and a decisive '
        'write on task "{decisive}"'
    )
)
def diagnosis_setup(ctx: Ctx, wrong: str, decisive: str) -> None:
    ctx.fakes.transcripts = {wrong: transcript("#W1"), decisive: transcript("#W3")}
    ctx.fakes.grade_turns = {wrong: located("wrong_write"), decisive: located("decisive_write")}


@given(parsers.parse('the grader locates a missing write on task "{task}"'))
def missing_write(ctx: Ctx, task: str) -> None:
    ctx.fakes.transcripts[task] = transcript("#W2")
    ctx.fakes.grade_turns[task] = located("missing_write")


@given("a rollout whose step answers that the agent's key is past its gateway budget")
def step_budget(ctx: Ctx) -> None:
    ctx.fakes.step_statuses = [409] * 20
    ctx.fakes.step_detail = (
        "GatewayBudgetError: agent.gus.resolve's key is past its gateway budget: spent"
    )


@then(parsers.parse('the screen\'s step stops for the gateway budget of "{role}"'))
def stopped_for_budget(ctx: Ctx, role: str) -> None:
    assert isinstance(ctx.error, StepStoppedError), ctx.error
    assert ctx.error.cause == "gateway_budget"
    assert role in ctx.error.text


@given("a rollout whose step answers 503")
def step_unavailable(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    # Every ask, however often it is asked again (B141.6: a 503 may be asked again), with
    # the waits between asks made instant.
    ctx.fakes.step_statuses = [503] * 10_000
    monkeypatch.setattr(lab_stack, "SCREEN_BUSY_WAITS", (0.0, 0.0))


@given(parsers.parse('the wrong write on task "{task}" was Jun\'s, after Gus handed over'))
def juns(ctx: Ctx, task: str) -> None:
    ctx.fakes.record_seats[task] = ("gus", "jun")
    ctx.fakes.grade_turns[task] = located("wrong_write", seat="jun")


@when("the start is diagnosed")
def diagnose(ctx: Ctx) -> None:
    diagnosed(ctx)


def screen(ctx: Ctx, points: tuple[ScreenPoint, ...], variants: tuple[str, ...], asks: int) -> None:
    diagnosed(ctx)
    assert ctx.start is not None
    ctx.variants = tuple(variant(ctx, resolve) for resolve in variants)
    ctx.sessions_before = len(ctx.fakes.sessions)
    ask = ScreenAsk(step=1, start=ctx.start, variants=ctx.variants, points=points, asks=asks)
    try:
        ctx.screened = executor(ctx).screen(ask)
    except (StepFailedError, StepStoppedError, TransientError) as error:
        ctx.error = error


@when("a point naming an episode the run never played is screened")
def screen_unknown(ctx: Ctx) -> None:
    diagnosis = diagnosed(ctx)
    point = diagnosis.points[0].model_copy(update={"episode": "never-played"})
    screen(ctx, (point,), (ASKS_FIRST,), 3)


@when("the diagnosis's points are screened with one variant")
def screen_one(ctx: Ctx) -> None:
    screen(ctx, diagnosed(ctx).points, (ASKS_FIRST,), 3)


@when("the diagnosis's points are screened with two variants, asking three times")
def screen_two(ctx: Ctx) -> None:
    screen(ctx, diagnosed(ctx).points, (ASKS_FIRST, CANCELS_TOO), 3)


def screened(ctx: Ctx) -> Screened:
    assert ctx.error is None, ctx.error
    assert ctx.screened is not None
    return ctx.screened


@then("the screen fails naming that episode")
def fails_naming(ctx: Ctx) -> None:
    assert isinstance(ctx.error, StepFailedError), ctx.error
    assert "never-played" in str(ctx.error)


@then("the rollout's step was never asked")
def never_asked(ctx: Ctx) -> None:
    assert ctx.fakes.steps == []


@then("the screen stops as the infrastructure's failure")
def infrastructure(ctx: Ctx) -> None:
    assert isinstance(ctx.error, TransientError), ctx.error
    assert ctx.fakes.judged == []


@then("the diagnosis names the located turn of each of its three episodes")
def turns_named(ctx: Ctx) -> None:
    diagnosis = diagnosed(ctx)
    by_task = {run.task_id: run.episode_id for run in diagnosis.runs}
    assert set(by_task) == {"1", "2", "3"}
    kinds = {task: diagnosis.turns[episode].kind for task, episode in by_task.items()}
    assert kinds == {"1": "wrong_write", "2": "missing_write", "3": "decisive_write"}


@then(
    parsers.parse(
        'its points are the wrong write on task "{wrong}", then the decisive write on task '
        '"{decisive}"'
    )
)
def points_are(ctx: Ctx, wrong: str, decisive: str) -> None:
    points = diagnosed(ctx).points
    assert [(p.task_id, p.turn.kind, p.failure) for p in points] == [
        (wrong, "wrong_write", True),
        (decisive, "decisive_write", False),
    ]
    assert all(p.department == "retail" and p.seed == 0 for p in points)


@then(
    parsers.parse(
        "the rollout's step was asked {count:d} times and no session opened during the screen"
    )
)
def asked_count(ctx: Ctx, count: int) -> None:
    screened(ctx)
    assert len(ctx.fakes.steps) == count
    assert len(ctx.fakes.judged) == count
    assert len(ctx.fakes.sessions) == ctx.sessions_before


@then("every ask carried the recorded prefix before its turn and the episode's triage label")
def prefix_carried(ctx: Ctx) -> None:
    orders = {"#W1", "#W3"}
    for body in ctx.fakes.steps:
        prefix = body["prefix"]
        assert len(prefix) == 4
        order = prefix[1]["content"].split()[-1].rstrip(".")
        assert order in orders
        assert prefix == [t.model_dump(mode="json") for t in transcript(order)[:4]]
        assert body["intent"] == "cancel"
        assert body["department"] == "retail"
        assert body["policy"] == ctx.fakes.policy
        assert [t["name"] for t in body["tools"]] == ["cancel_pending_order"]


@then(parsers.parse("every ask's models carried the run's meter tag under the work \"{work}\""))
def meter_tag(ctx: Ctx, work: str) -> None:
    expected = episode_tag(RUN, work, "s1")
    for body in ctx.fakes.steps:
        assert set(body["models"]) == {"triage", "resolve"}
        for endpoint in body["models"].values():
            assert meter_tag_of(ModelEndpoint.model_validate(endpoint)) == expected


@then(
    "the first variant fixes the wrong write and breaks the decisive write, the second does neither"
)
def fixes_and_breaks(ctx: Ctx) -> None:
    first, second = screened(ctx).answers
    wrong, decisive = first
    assert (wrong.point, wrong.asks, wrong.start_right, wrong.candidate_right) == (0, 3, 0, 3)
    # Design note 144 §4a (B144.6): at a wrong write only a reply proposing the due write is
    # right; B141.6 counted any reply.
    assert wrong.candidate_classes == ("expected_proposal",) * 3
    assert (decisive.point, decisive.start_right, decisive.candidate_right) == (1, 3, 0)
    assert [(a.start_right, a.candidate_right) for a in second] == [(0, 0), (3, 3)]


@then("every judge request named the point's due write and the calls its prefix made")
def due_and_made(ctx: Ctx) -> None:
    screened(ctx)
    assert ctx.fakes.judged
    for body in ctx.fakes.judged:
        assert body["due"] == "cancel_pending_order"
        (call,) = body["made"]
        assert call["name"] == "get_order_details"
        assert call["arguments"]["order_id"] in ("#W1", "#W3")


@then("each ask's answer is on record beside its class, in ask order")
def answers_on_record(ctx: Ctx) -> None:
    first, _ = screened(ctx).answers
    wrong, decisive = first
    cancel = 'cancel_pending_order {"order_id": "#W1"}'
    assert wrong.start_answers == (cancel,) * 3
    assert wrong.candidate_answers == (PROPOSAL,) * 3
    assert decisive.candidate_answers == (PROPOSAL,) * 3
    assert len(decisive.start_answers) == len(decisive.start_classes) == 3


@then("both variants' answers hold the same start answers")
def same_start(ctx: Ctx) -> None:
    first, second = screened(ctx).answers
    for one, other in zip(first, second, strict=True):
        assert (one.start_right, one.start_classes, one.start_tokens) == (
            other.start_right,
            other.start_classes,
            other.start_tokens,
        )


@then("the screen counts the tokens of every answer")
def tokens_counted(ctx: Ctx) -> None:
    found = screened(ctx)
    assert found.tokens == 18 * 110
    assert all(a.start_tokens == a.candidate_tokens == 330 for v in found.answers for a in v)


@then(parsers.parse("more than one and at most {most:d} steps were in flight at once"))
def in_flight(ctx: Ctx, most: int) -> None:
    screened(ctx)
    assert most == SCREEN_IN_FLIGHT
    assert 1 < ctx.fakes.most_in_flight <= most


@then(parsers.parse('the asks at task "{task}" played Jun with Jun\'s own context for both arms'))
def jun_played(ctx: Ctx, task: str) -> None:
    screened(ctx)
    at = [b for b in ctx.fakes.steps if b["prefix"][1]["content"].endswith("#W1.")]
    assert task == "1"
    assert len(at) == 6
    assert {b["agent"]["id"] for b in at} == {"jun"}
    assert {b["agent"]["context"]["agent"] for b in at} == {"jun"}
    assert {b["agent"]["context"]["instructions"]["resolve"] for b in at} == {START}


@then(parsers.parse('the asks at task "{task}" played Gus with each arm\'s context'))
def gus_played(ctx: Ctx, task: str) -> None:
    at = [b for b in ctx.fakes.steps if b["prefix"][1]["content"].endswith("#W3.")]
    assert task == "3"
    assert {b["agent"]["id"] for b in at} == {"gus"}
    assert sorted(b["agent"]["context"]["instructions"]["resolve"] for b in at) == sorted(
        [START] * 3 + [ASKS_FIRST] * 3
    )
