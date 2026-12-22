"""Step definitions for features/people.feature (design note 061)."""

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.approvals import answer as answer_decision
from habitat_core.canonical import sha256_hex
from habitat_core.events import (
    Actor,
    ArtefactPromoted,
    ArtefactRegistered,
    CaseHandedOff,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeReviewed,
    EpisodeStarted,
    Log,
    Payload,
    PersonKind,
    PersonRequested,
    PluginProposed,
    PluginTested,
    RequestWithdrawn,
    TaskQueued,
)
from habitat_core.floor_view import floor_view
from habitat_core.people import (
    Acknowledge,
    Approve,
    ApprovePlugin,
    Decline,
    Keep,
    PeopleRouting,
    PersonAnswer,
    Review,
    RollBack,
    ScriptedPerson,
    ScriptedRound,
    answer_request,
    due_requests,
    review,
    sampled,
    scripted_answers,
)
from habitat_core.problems import Problem
from habitat_core.state import check
from tests import layer_logs as lg

scenarios("people.feature")

SIMULATED = Actor(kind="simulated_person", id="person.scripted")
ACTORS: dict[PersonKind, Actor] = {"human": lg.PERSON, "simulated_person": SIMULATED}
# The lab's routing (decision 5): simulated people answer cases, reviews and gate decisions.
LAB = PeopleRouting.model_validate(
    {
        "version": 0,
        "routes": {"review_desk": {"simulated": True}, "gate": {"simulated": True}},
    }
)
SCRIPT = ScriptedPerson.model_validate(
    {
        "version": 0,
        "rules": [
            {"route": "gate", "answer": {"kind": "approve", "reason": "fine"}},
            {"route": "review_desk", "answer": {"kind": "review", "verdict": "ok"}},
        ],
    }
)


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started()
        self.routing = LAB
        self.decision = -1
        self.candidate = ""
        self.incumbent = ""
        self.subject = ""
        self.due: tuple[PersonRequested | RequestWithdrawn, ...] = ()
        self.result: Payload | Problem | None = None
        self.round: ScriptedRound | None = None
        self.refused: Exception | None = None
        self.episodes: list[str] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def request_seq(ctx: Ctx, kind: str | None = None) -> int:
    found = [
        e.seq
        for e in ctx.log
        if isinstance(e.payload, PersonRequested)
        and (kind is None or e.payload.subject.kind == kind)
    ]
    assert found, "no request raised"
    return found[-1]


def apply(ctx: Ctx, payload: Payload, actor: Actor) -> None:
    ctx.log = lg.add(ctx.log, payload, actor)


# --- Given -----------------------------------------------------------------------------------


@given(parsers.parse('a run with a supervised recommendation for "{agent}"'))
def recommendation(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.seed(ctx.log, agent, "context")
    ctx.incumbent, ctx.candidate = lg.art("context", agent, 1), lg.art("context", agent, 2)
    ctx.log = lg.propose(ctx.log, agent, "context", ctx.candidate, ctx.incumbent)
    ctx.log = lg.decide(ctx.log, agent, "context", ctx.candidate, ctx.incumbent, "promote")
    ctx.decision = lg.last_seq(ctx.log)
    assert check(ctx.log) == ()


def _hold(ctx: Ctx, agent: str) -> None:
    held = lg.art("context", agent, 3)
    ctx.log = lg.propose(ctx.log, agent, "context", held, ctx.incumbent)
    ctx.log = lg.decide(ctx.log, agent, "context", held, ctx.incumbent, "hold", mode="autonomous")


def _queued_start(ctx: Ctx, agent: str, task: str, case: str | None = None) -> None:
    ctx.log = lg.add(ctx.log, TaskQueued(department="retail", task_id=task, case=case))
    ctx.log = lg.add(
        ctx.log,
        EpisodeStarted(
            agent=agent, department="retail", task_id=task, split="free_play" if case else "train",
            seed=0, case=case,
        ),
    )  # fmt: skip


def _grade(
    ctx: Ctx, agent: str, task: str, episode: str, outcome: str, case: str | None = None
) -> None:
    ctx.log = lg.add(
        ctx.log,
        EpisodeGraded(
            episode_id=episode, agent=agent, department="retail", task_id=task,
            outcome=outcome,  # type: ignore[arg-type]
            basis=("DB",), checks=(), reported=(), termination="agent_closed", governed=True,
            trajectory="sha256:" + sha256_hex(episode), case=case,
        ),
        lg.GRADER,
    )  # fmt: skip


def handed_off_case(ctx: Ctx, agent: str, case: str = "case-1") -> None:
    _queued_start(ctx, agent, "7", case)
    ctx.log = lg.add(
        ctx.log,
        CaseHandedOff(agent=agent, department="retail", task_id="7", case=case, episode_id=None),
    )
    ctx.log = lg.add(
        ctx.log,
        EpisodeCompleted(
            agent=agent, department="retail", task_id="7", passed=False, reward_basis=("DB",),
            case=case,
        ),
    )  # fmt: skip
    ctx.subject = case


def episode(
    ctx: Ctx,
    agent: str,
    task: str,
    episode_id: str,
    *,
    passed: bool = True,
    handed_off: bool | None = None,
    outcome: str | None = None,
) -> None:
    _queued_start(ctx, agent, task)
    _grade(ctx, agent, task, episode_id, outcome or ("pass" if passed else "fail"))
    ctx.log = lg.add(
        ctx.log,
        EpisodeCompleted(
            agent=agent, department="retail", task_id=task, passed=passed, reward_basis=("DB",),
            handed_off=handed_off, episode_id=episode_id,
        ),
    )  # fmt: skip


def autonomous_promotion(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.seed(ctx.log, agent, "harness")
    seed, cand = lg.art("harness", agent, 1), lg.art("harness", agent, 2)
    ctx.log = lg.propose(ctx.log, agent, "harness", cand, seed)
    ctx.log = lg.decide(ctx.log, agent, "harness", cand, seed, "promote", mode="autonomous")
    gate = lg.last_seq(ctx.log)
    promoted = ArtefactPromoted(
        agent=agent, layer="harness", artefact=cand, previous=seed, gate=gate,
        reason="autonomous gate",
    )  # fmt: skip
    ctx.log = lg.add(ctx.log, promoted, lg.GATE)


def passing_plugin(ctx: Ctx) -> None:
    candidate = "sha256:" + sha256_hex("plugin:argument_repair")
    ctx.log = lg.add(
        ctx.log, ArtefactRegistered(artefact_id=candidate, kind="plugin", level=0, parents=())
    )
    ctx.log = lg.add(
        ctx.log,
        PluginProposed(
            plugin="argument_repair", candidate=candidate, parent=None, improver="person",
            round="seed", agent="ava",
        ),
    )  # fmt: skip
    ctx.log = lg.add(
        ctx.log,
        PluginTested(
            plugin="argument_repair", candidate=candidate, passed=True, outcome="passed",
            suite="sha256:" + sha256_hex("suite"), cases=20, failed=0, runtime="runsc",
            seconds=0.2,
        ),
    )  # fmt: skip


@given(parsers.parse('a run with a handed-off case for "{agent}"'))
def given_handed_off_case(ctx: Ctx, agent: str) -> None:
    handed_off_case(ctx, agent)
    assert check(ctx.log) == ()


@given(parsers.parse('a run with an autonomous promotion for "{agent}"'))
def given_autonomous(ctx: Ctx, agent: str) -> None:
    autonomous_promotion(ctx, agent)
    assert check(ctx.log) == ()


@given(parsers.parse('a run with a tamper alarm for "{agent}"'))
def given_alarm(ctx: Ctx, agent: str) -> None:
    episode(ctx, agent, "3", "ep-tamper", passed=False, outcome="tamper")
    ctx.subject = "ep-tamper"
    assert check(ctx.log) == ()


@given("a run with a plugin that passed its suite and is not approved")
def given_plugin(ctx: Ctx) -> None:
    passing_plugin(ctx)
    assert check(ctx.log) == ()


@given(parsers.parse('a run with a graded train episode for "{agent}"'))
def given_graded(ctx: Ctx, agent: str) -> None:
    episode(ctx, agent, "3", "ep-3")
    assert check(ctx.log) == ()


@given(
    "a run with a handed-off case, a handed-off episode, a supervised recommendation, a hold, "
    "an autonomous promotion, a passing plugin and a tamper alarm"
)
def everything(ctx: Ctx) -> None:
    handed_off_case(ctx, "ava")
    episode(ctx, "ava", "4", "ep-handed", passed=True, handed_off=True)
    recommendation(ctx, "ben")
    _hold(ctx, "ben")
    autonomous_promotion(ctx, "cleo")
    passing_plugin(ctx)
    episode(ctx, "ava", "5", "ep-tamper", passed=False, outcome="tamper")
    assert check(ctx.log) == ()


@given(
    parsers.parse(
        'a run with {count:d} graded train episodes for "{agent}", one of them handed off'
    )
)
def many_episodes(ctx: Ctx, count: int, agent: str) -> None:
    for n in range(count):
        ctx.episodes.append(f"ep-{n}")
        episode(ctx, agent, str(n), f"ep-{n}", handed_off=n == 0 or None)


@given("the routing lets only real people answer the gate")
def only_real_on_gate(ctx: Ctx) -> None:
    ctx.routing = PeopleRouting(version=0)


@given("the routing sends no handoffs to the review desk")
def no_handoffs(ctx: Ctx) -> None:
    ctx.routing = PeopleRouting.model_validate(
        {"version": 0, "routes": {"review_desk": {"handoffs": False}}}
    )


@given(parsers.parse('the routing samples {percent:d}% of "{agent}"\'s episodes for review'))
def sample_rate(ctx: Ctx, percent: int, agent: str) -> None:
    ctx.routing = PeopleRouting.model_validate(
        {
            "version": 0,
            "routes": {"review_desk": {"sample": {"default": 0, "agents": {agent: percent / 100}}}},
        }
    )


@given("the due requests are raised")
def raised(ctx: Ctx) -> None:
    for payload in due_requests(ctx.log, ctx.routing):
        ctx.log = lg.add(ctx.log, payload)
    assert check(ctx.log) == ()


@given("a person approved the decision through its request")
def approved_through(ctx: Ctx) -> None:
    found = answer_request(ctx.log, request_seq(ctx, "decision"), Approve(), "human")
    assert not isinstance(found, Problem), found
    apply(ctx, found, lg.PERSON)
    assert check(ctx.log) == ()


@given(parsers.parse('another candidate was promoted for "{agent}" on the same layer since'))
def another_promoted(ctx: Ctx, agent: str) -> None:
    other = lg.art("context", agent, 9)
    ctx.log = lg.propose(ctx.log, agent, "context", other, ctx.incumbent)
    ctx.log = lg.decide(ctx.log, agent, "context", other, ctx.incumbent, "promote")
    gate = lg.last_seq(ctx.log)
    raised(ctx)  # the new decision's own request
    found = answer_decision(ctx.log, agent, "context", gate, approve=True, reason="this one")
    assert not isinstance(found, Problem), found
    apply(ctx, found, lg.PERSON)
    assert check(ctx.log) == ()


# --- When ------------------------------------------------------------------------------------


@when("a routing file letting simulated people answer the plugins route is loaded")
def load_bad_routing(ctx: Ctx) -> None:
    try:
        PeopleRouting.model_validate({"version": 0, "routes": {"plugins": {"simulated": True}}})
    except ValidationError as error:
        ctx.refused = error


@when("the scripted person answers approvals on the gate")
def scripted(ctx: Ctx) -> None:
    ctx.round = scripted_answers(ctx.log, SCRIPT)


@when("a person declines through the same request")
def decline_again(ctx: Ctx) -> None:
    ctx.result = answer_request(ctx.log, request_seq(ctx, "decision"), Decline(), "human")


@when("a person answers the decision's request with a review")
def review_a_decision(ctx: Ctx) -> None:
    ctx.result = answer_request(
        ctx.log, request_seq(ctx, "decision"), Review(verdict="ok"), "human"
    )


@when("a simulated person approves the plugin through its request")
def simulated_plugin(ctx: Ctx) -> None:
    routing = PeopleRouting(version=0)
    assert routing.answerers("plugins") == ("human",)
    ctx.result = answer_request(
        ctx.log, request_seq(ctx, "plugin"), ApprovePlugin(), "simulated_person"
    )


@when("the due requests are folded")
def fold_due(ctx: Ctx) -> None:
    ctx.due = due_requests(ctx.log, ctx.routing)


ANSWERS: dict[str, PersonAnswer] = {
    "an approval": Approve(),
    "a decline": Decline(),
    'a review "ok"': Review(verdict="ok", note="handled"),
    "keeping it": Keep(note="looks right"),
    "a rollback": RollBack(),
    "an acknowledgement": Acknowledge(note="looked into it"),
    "a plugin approval": ApprovePlugin(),
}


@when(parsers.parse("a person answers its request with {answer}"))
def answer_it(ctx: Ctx, answer: str) -> None:
    found = answer_request(ctx.log, request_seq(ctx), ANSWERS[answer], "human")
    ctx.result = found
    if not isinstance(found, Problem):
        apply(ctx, found, lg.PERSON)


@when(parsers.parse('a person approves the latest waiting decision of "{agent}"'))
def approve_latest(ctx: Ctx, agent: str) -> None:
    found = answer_decision(ctx.log, agent, "context", None, approve=True, reason="yes")
    assert not isinstance(found, Problem), found
    ctx.result = found
    apply(ctx, found, lg.PERSON)


@when(parsers.parse('a person reviews the episode as "{verdict}"'))
def person_reviews(ctx: Ctx, verdict: str) -> None:
    found = review(ctx.log, "ep-3", verdict, "a closer look")  # type: ignore[arg-type]
    assert not isinstance(found, Problem), found
    ctx.result = found
    apply(ctx, found, lg.PERSON)


# --- Then ------------------------------------------------------------------------------------


@then(parsers.parse('it is refused naming "{name}"'))
def refused_naming(ctx: Ctx, name: str) -> None:
    assert ctx.refused is not None
    assert name in str(ctx.refused)


@then("it answers nothing")
def answers_nothing(ctx: Ctx) -> None:
    assert ctx.round is not None
    assert ctx.round.answers == ()


@then("it reports the decision's request skipped")
def reports_skipped(ctx: Ctx) -> None:
    assert ctx.round is not None
    assert [s.request for s in ctx.round.skipped] == [request_seq(ctx, "decision")]
    assert "real person" in ctx.round.skipped[0].why


def refused(ctx: Ctx, code: str) -> Problem:
    assert isinstance(ctx.result, Problem), ctx.result
    assert ctx.result.code == code, ctx.result
    return ctx.result


@then("the answer is refused as closed")
def refused_closed(ctx: Ctx) -> None:
    refused(ctx, "request_closed")


@then("the answer is refused because it does not fit")
def refused_fit(ctx: Ctx) -> None:
    refused(ctx, "answer_does_not_fit")


@then("the answer is refused naming a real person")
def refused_real(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Problem), ctx.result
    assert "real person" in ctx.result.message or ctx.result.code == "answerer_not_allowed"


@then("a withdrawal of the decision's request is due")
def withdrawal_due(ctx: Ctx) -> None:
    withdrawn = [d for d in ctx.due if isinstance(d, RequestWithdrawn)]
    first = next(
        e.seq
        for e in ctx.log
        if isinstance(e.payload, PersonRequested) and e.payload.subject.id == str(ctx.decision)
    )
    assert [w.request for w in withdrawn] == [first], ctx.due
    for payload in ctx.due:
        ctx.log = lg.add(ctx.log, payload)
    assert check(ctx.log) == ()


@then("answering the decision's request is refused")
def answering_refused(ctx: Ctx) -> None:
    first = next(
        e.seq
        for e in ctx.log
        if isinstance(e.payload, PersonRequested) and e.payload.subject.id == str(ctx.decision)
    )
    found = answer_request(ctx.log, first, Approve(), "human")
    assert isinstance(found, Problem), found


@then("these requests are due:")
def requests_due(ctx: Ctx, datatable: list[list[str]]) -> None:
    header, *rows = datatable
    expected = [dict(zip(header, row, strict=True)) for row in rows]
    found = [
        {
            "route": r.route, "loop": r.loop, "purpose": r.purpose, "reason": r.reason,
            "subject": r.subject.kind,
        }
        for r in ctx.due
        if isinstance(r, PersonRequested)
    ]  # fmt: skip
    assert sorted(found, key=str) == sorted(expected, key=str)


@then("each names the routing's answerers for its route")
def answerers(ctx: Ctx) -> None:
    for request in ctx.due:
        assert isinstance(request, PersonRequested)
        assert request.answerers == ctx.routing.answerers(request.route)
    for payload in ctx.due:
        ctx.log = lg.add(ctx.log, payload)
    assert check(ctx.log) == ()
    assert due_requests(ctx.log, ctx.routing) == ()


@then("no request is due")
def none_due(ctx: Ctx) -> None:
    assert ctx.due == ()


@then("every sampled episode is one the hash of its id draws below 10%")
def sampled_by_hash(ctx: Ctx) -> None:
    drawn = {
        r.subject.id
        for r in ctx.due
        if isinstance(r, PersonRequested) and r.reason == "autonomy_sample"
    }
    expected = {e for e in ctx.episodes[1:] if sampled(e, 0.1)}
    assert drawn == expected
    assert 0 < len(drawn) < len(ctx.episodes)


@then("the handed-off episode is not sampled")
def handed_off_not_sampled(ctx: Ctx) -> None:
    drawn = {
        r.subject.id
        for r in ctx.due
        if isinstance(r, PersonRequested) and r.reason == "autonomy_sample"
    }
    assert "ep-0" not in drawn


@then(parsers.parse("the log gains {event} naming the request and checks clean"))
def gains(ctx: Ctx, event: str) -> None:
    assert not isinstance(ctx.result, Problem), ctx.result
    last = ctx.log[-1]
    assert last.payload.type == event
    assert getattr(last.payload, "request", None) == request_seq(ctx)
    assert check(ctx.log) == ()
    assert [r for r in due_requests(ctx.log, ctx.routing) if isinstance(r, PersonRequested)] == []


@then("the promotion names the decision's request")
def promotion_names(ctx: Ctx) -> None:
    assert ctx.log[-1].payload.type == "ArtefactPromoted"
    assert getattr(ctx.log[-1].payload, "request", None) == request_seq(ctx, "decision")
    assert check(ctx.log) == ()


@then("the floor's review desk holds no case file")
def desk_empty(ctx: Ctx) -> None:
    assert check(ctx.log) == ()
    assert floor_view(ctx.log).review == ()
    before = floor_view(ctx.log[:-1]).review
    assert [h.case for h in before] == [ctx.subject]


@then("the review names no request and the log checks clean")
def review_unasked(ctx: Ctx) -> None:
    assert isinstance(ctx.result, EpisodeReviewed)
    assert ctx.result.request is None
    assert check(ctx.log) == ()
