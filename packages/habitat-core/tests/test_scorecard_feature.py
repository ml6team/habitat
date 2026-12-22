"""Step definitions for features/scorecard.feature (design notes 059 and 062)."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from hypothesis import given as given_
from hypothesis import settings
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.canonical import sha256_hex
from habitat_core.events import (
    Actor,
    CandidateProposed,
    CaseHandedOff,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeReviewed,
    EpisodeStarted,
    Log,
    Payload,
    PersonKind,
    PersonRequested,
    RequestAcknowledged,
    RequestSubject,
    RequestWithdrawn,
    TaskQueued,
    append,
)
from habitat_core.floor_types import UsageTotals
from habitat_core.jsonl import Loaded, load
from habitat_core.people import (
    Decline,
    PeopleRouting,
    Review,
    alarm_request,
    answer_request,
    due_requests,
)
from habitat_core.problems import Problem
from habitat_core.scorecard import (
    LayerShare,
    PersonCall,
    RouteLoop,
    Scorecard,
    ScorecardView,
    scorecard,
)
from habitat_core.state import check
from tests import layer_logs as lg
from tests.factories import RUN

scenarios("scorecard.feature")

SIMULATED = Actor(kind="simulated_person", id="person.scripted")
FIXTURE = Path(__file__).resolve().parents[3] / "web" / "tests" / "fixtures" / "people-run"
LAB = PeopleRouting.model_validate(
    {"version": 0, "routes": {"review_desk": {"simulated": True}, "gate": {"simulated": True}}}
)


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started()
        self.view: ScorecardView | None = None
        self.again: ScorecardView | None = None
        self.n = 0
        self.decisions: list[int] = []
        # Design note 093: the requests the simulated people's calls name, and the calls.
        self.requests: dict[str, int] = {}
        self.calls: list[PersonCall] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def add(ctx: Ctx, payload: Payload, actor: Actor = lg.SYSTEM, seconds: float = 1.0) -> int:
    at = ctx.log[-1].at + timedelta(seconds=seconds)
    ctx.log = append(ctx.log, run=RUN, at=at, actor=actor, payload=payload)
    return ctx.log[-1].seq


def episode(
    ctx: Ctx,
    agent: str,
    *,
    passed: bool,
    handed_off: bool = False,
    warranted: bool | None = None,
    usage: int | None = None,
    seconds: float | None = None,
    graded: bool = True,
    termination: str | None = "agent_closed",
    department: str = "retail",
) -> str:
    """One episode with its own task; returns its id."""
    ctx.n += 1
    task, ep = str(ctx.n), f"ep-{ctx.n}"
    add(ctx, TaskQueued(department=department, task_id=task))
    add(
        ctx,
        EpisodeStarted(agent=agent, department=department, task_id=task, split="train", seed=0),
    )
    if graded:
        add(
            ctx,
            EpisodeGraded(
                episode_id=ep, agent=agent, department=department, task_id=task,
                outcome="pass" if passed else "fail", basis=("DB",), checks=(), reported=(),
                termination=termination or "agent_closed", governed=True,
                trajectory="sha256:" + sha256_hex(ep), handoff_warranted=warranted,
            ),
            lg.GRADER,
        )  # fmt: skip
    add(
        ctx,
        EpisodeCompleted(
            agent=agent, department=department, task_id=task, passed=passed,
            reward_basis=("DB",), handed_off=handed_off or None, episode_id=ep,
            usage=None if usage is None else UsageTotals(calls=1, input_tokens=usage),
            seconds=seconds,
        ),
    )  # fmt: skip
    return ep


def scope(ctx: Ctx, name: str) -> Scorecard:
    assert ctx.view is not None
    if name == "the environment":
        return ctx.view.environment
    return next(s for s in (*ctx.view.agents, *ctx.view.departments) if s.id == name.strip('"'))


# --- Given -----------------------------------------------------------------------------------


@given(
    parsers.parse(
        'a run in which "{agent}" completed {count:d} retail episodes, {passes:d} of them passed'
    )
)
def completed(ctx: Ctx, agent: str, count: int, passes: int) -> None:
    for n in range(count):
        episode(ctx, agent, passed=n < passes)


@given(
    parsers.parse(
        'a run in which "{agent}" completed {count:d} retail episodes, {passes:d} of them passed, '
        "without judges, prices or terminations"
    )
)
def bare(ctx: Ctx, agent: str, count: int, passes: int) -> None:
    for n in range(count):
        episode(ctx, agent, passed=n < passes, graded=False, termination=None)


@given(
    parsers.parse(
        'a run in which "{agent}" completed {count:d} retail episodes, {passes:d} of them passed, '
        "using {tokens:d} tokens and {seconds:d} seconds each"
    )
)
def costed(ctx: Ctx, agent: str, count: int, passes: int, tokens: int, seconds: int) -> None:
    for n in range(count):
        episode(ctx, agent, passed=n < passes, usage=tokens, seconds=float(seconds))


@given(parsers.parse('"{agent}" completed {count:d} retail episodes, {passes:d} of them passed'))
def more_completed(ctx: Ctx, agent: str, count: int, passes: int) -> None:
    completed(ctx, agent, count, passes)


@given(parsers.parse('"{agent}" completed 1 more retail episode that failed'))
def one_failed(ctx: Ctx, agent: str) -> None:
    episode(ctx, agent, passed=False)


@given(parsers.parse('a simulated person reviewed {count:d} of them, both "{verdict}"'))
def simulated_reviews(ctx: Ctx, count: int, verdict: str) -> None:
    done = [e.payload for e in ctx.log if isinstance(e.payload, EpisodeGraded)][:count]
    routing = LAB
    for graded in done:
        request = PersonRequested(
            route="review_desk", loop="on", purpose="verification", reason="autonomy_sample",
            subject=RequestSubject(kind="episode", id=graded.episode_id),
            answerers=routing.answerers("review_desk"), agent=graded.agent,
            department=graded.department,
        )  # fmt: skip
        seq = add(ctx, request)
        review = EpisodeReviewed(
            episode_id=graded.episode_id, agent=graded.agent, department=graded.department,
            task_id=graded.task_id, verdict=verdict,  # type: ignore[arg-type]
            request=seq,
        )  # fmt: skip
        add(ctx, review, SIMULATED)
    assert check(ctx.log) == ()


@given("a person in the agent's seat completed 1 retail episode that passed")
def human_seat(ctx: Ctx) -> None:
    episode(ctx, "human", passed=True)


@given(
    parsers.parse(
        'a run in which "{agent}" handed off two passed retail episodes, one on a task whose gold '
        "has a handoff"
    )
)
def handed_two(ctx: Ctx, agent: str) -> None:
    episode(ctx, agent, passed=True, handed_off=True, warranted=True)
    episode(ctx, agent, passed=True, handed_off=True, warranted=False)


def person_review(ctx: Ctx, ep: str, verdict: str, actor: Actor = lg.PERSON) -> None:
    graded = next(
        e.payload
        for e in ctx.log
        if isinstance(e.payload, EpisodeGraded) and e.payload.episode_id == ep
    )
    add(
        ctx,
        EpisodeReviewed(
            episode_id=ep, agent=graded.agent, department=graded.department,
            task_id=graded.task_id, verdict=verdict,  # type: ignore[arg-type]
        ),
        actor,
    )  # fmt: skip


@given(
    parsers.parse(
        'a run in which "{agent}" completed 5 retail episodes, reviewed by a person as "ok" on a '
        'pass, "rework" on a fail, "ok" on a fail, "rework" on a pass and "grade_wrong" on a pass'
    )
)
def five_reviews(ctx: Ctx, agent: str) -> None:
    for passed, verdict in (
        (True, "ok"),
        (False, "rework"),
        (False, "ok"),
        (True, "rework"),
        (True, "grade_wrong"),
    ):
        person_review(ctx, episode(ctx, agent, passed=passed), verdict)
    assert check(ctx.log) == ()


def handoff_case(ctx: Ctx, case: str) -> int:
    """A handed-off case on the floor and its request; returns the request's seq."""
    ctx.n += 1
    task = str(ctx.n)
    add(ctx, TaskQueued(department="retail", task_id=task, case=case))
    add(
        ctx,
        EpisodeStarted(
            agent="ava", department="retail", task_id=task, split="free_play", seed=0, case=case
        ),
    )
    add(ctx, CaseHandedOff(agent="ava", department="retail", task_id=task, case=case))
    add(
        ctx,
        EpisodeCompleted(
            agent="ava", department="retail", task_id=task, passed=False, reward_basis=("DB",),
            case=case,
        ),
    )  # fmt: skip
    due = due_requests(ctx.log, LAB)
    assert len(due) == 1
    return add(ctx, due[0])


def answered_after(ctx: Ctx, request: int, kind: PersonKind, seconds: float) -> None:
    found = answer_request(ctx.log, request, Review(verdict="ok"), kind)
    assert not isinstance(found, Problem), found
    actor = lg.PERSON if kind == "human" else SIMULATED
    add(ctx, found, actor, seconds)


@given(parsers.parse("a run with a handoff request answered by a real person after {s:d} seconds"))
def real_answer(ctx: Ctx, s: int) -> None:
    answered_after(ctx, handoff_case(ctx, "case-1"), "human", float(s))


@given(parsers.parse("a handoff request answered by a simulated person after {s:d} seconds"))
def simulated_answer(ctx: Ctx, s: int) -> None:
    answered_after(ctx, handoff_case(ctx, "case-2"), "simulated_person", float(s))


@given("a gate request withdrawn by the system")
def withdrawn(ctx: Ctx) -> None:
    ctx.log = lg.seed(ctx.log, "ava", "context")
    seed, cand = lg.art("context", "ava", 1), lg.art("context", "ava", 2)
    ctx.log = lg.propose(ctx.log, "ava", "context", cand, seed)
    ctx.log = lg.decide(ctx.log, "ava", "context", cand, seed, "promote")
    seq = add(ctx, due_requests(ctx.log, LAB)[0])
    add(ctx, RequestWithdrawn(request=seq, reason="superseded"))
    assert check(ctx.log) == ()


@given("a sampled review request still open")
def sampled_open(ctx: Ctx) -> None:
    ep = episode(ctx, "ava", passed=True)
    add(
        ctx,
        PersonRequested(
            route="review_desk", loop="on", purpose="verification", reason="autonomy_sample",
            subject=RequestSubject(kind="episode", id=ep), answerers=("human",), agent="ava",
            department="retail",
        ),
    )  # fmt: skip
    assert check(ctx.log) == ()


@given(
    parsers.parse(
        'a run in which "{agent}" has the seed context and a harness candidate a person drafted '
        "promoted"
    )
)
def drafted_by_person(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.seed(ctx.log, agent, "context")
    ctx.log = lg.seed(ctx.log, agent, "harness")
    seed, cand = lg.art("harness", agent, 1), lg.art("harness", agent, 2)
    ctx.log = lg.register(ctx.log, cand, "harness", (seed,))
    add(
        ctx,
        CandidateProposed(
            agent=agent, layer="harness", candidate=cand, parent=seed, improver="person",
            round="by-hand",
        ),
        lg.PERSON,
    )  # fmt: skip
    ctx.log = lg.decide(ctx.log, agent, "harness", cand, seed, "promote")
    ctx.log = lg.promote(ctx.log, agent, "harness", cand, seed, lg.last_seq(ctx.log))
    assert check(ctx.log) == ()


@given(parsers.parse('"{agent}" has a learned context promoted over its seed'))
def learned(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.seed(ctx.log, agent, "context")
    ctx.log, _ = lg.improve(ctx.log, agent, "context", lg.art("context", agent, 1), 2)
    assert check(ctx.log) == ()


@given(parsers.parse('a run in which "{agent}" has two context candidates recommended by the gate'))
def two_candidates(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.seed(ctx.log, agent, "context")
    seed = lg.art("context", agent, 1)
    for n in (2, 3):
        cand = lg.art("context", agent, n)
        ctx.log = lg.propose(ctx.log, agent, "context", cand, seed)
        ctx.log = lg.decide(ctx.log, agent, "context", cand, seed, "promote")
        ctx.decisions.append(lg.last_seq(ctx.log))


@given("a person promoted the first and later rolled it back")
def promoted_then_rolled_back(ctx: Ctx) -> None:
    seed, first = lg.art("context", "ava", 1), lg.art("context", "ava", 2)
    ctx.log = lg.promote(ctx.log, "ava", "context", first, seed, ctx.decisions[0])
    ctx.log = lg.roll_back(ctx.log, "ava", "context", first, seed)
    assert check(ctx.log) == ()


@given("a simulated person declined the second through its request")
def simulated_decline(ctx: Ctx) -> None:
    for payload in due_requests(ctx.log, LAB):
        add(ctx, payload)
    request = next(
        e.seq
        for e in ctx.log
        if isinstance(e.payload, PersonRequested) and e.payload.subject.id == str(ctx.decisions[1])
    )
    found = answer_request(ctx.log, request, Decline(reason="no"), "simulated_person")
    assert not isinstance(found, Problem), found
    add(ctx, found, SIMULATED)
    assert check(ctx.log) == ()


@given("the people fixture run")
def fixture_run(ctx: Ctx) -> None:
    loaded = load((FIXTURE / "events.jsonl").read_text(encoding="utf-8"))
    assert isinstance(loaded, Loaded), loaded
    ctx.log = loaded.log


# --- When ------------------------------------------------------------------------------------


@when("the scorecard is folded")
def folded(ctx: Ctx) -> None:
    ctx.view = scorecard(ctx.log)


@when("the scorecard is folded twice")
def folded_twice(ctx: Ctx) -> None:
    ctx.view = scorecard(ctx.log)
    ctx.again = scorecard(ctx.log)


# --- Then ------------------------------------------------------------------------------------

SPLITS = {"counting all answers": "all", "counting real people only": "real"}


def number(text: str) -> float | None:
    return None if text == "none" else float(text)


@then(
    parsers.re(
        r"^(?P<who>the environment|\"\w+\")'s (?P<measure>verification|agreement|observed rework) "
        r"(?P<split>counting all answers|counting real people only) is (?P<value>[\w.]+)$"
    )
)
def split_measure(ctx: Ctx, who: str, measure: str, split: str, value: str) -> None:
    found = getattr(scope(ctx, who), measure.replace(" ", "_"))
    assert getattr(found, SPLITS[split]) == number(value), found


@then(parsers.parse("the environment counts {count:d} episodes with success {success:f}"))
def environment_counts(ctx: Ctx, count: int, success: float) -> None:
    found = scope(ctx, "the environment")
    assert (found.episodes, found.success) == (count, success)


@then(parsers.parse('no scope is named "{name}"'))
def no_scope(ctx: Ctx, name: str) -> None:
    assert ctx.view is not None
    assert name not in {s.id for s in (*ctx.view.agents, *ctx.view.departments)}


@then(parsers.parse('"{agent}"\'s completion, quality, token cost and closure are none'))
def none_measures(ctx: Ctx, agent: str) -> None:
    found = scope(ctx, agent)
    assert found.completion.mean is None
    assert found.quality.mean is None
    assert found.cost_usd is None
    assert found.closure is None
    assert found.tokens.per_episode is None
    assert found.seconds.total is None


@then(parsers.parse('"{agent}"\'s tokens per resolved task and seconds per resolved task are none'))
def none_per_resolved(ctx: Ctx, agent: str) -> None:
    found = scope(ctx, agent)
    assert found.tokens.per_resolved is None
    assert found.seconds.per_resolved is None


@then(parsers.parse('"{agent}"\'s tokens per episode are {tokens:d}'))
def per_episode(ctx: Ctx, agent: str, tokens: int) -> None:
    assert scope(ctx, agent).tokens.per_episode == tokens


@then(parsers.parse('"{agent}"\'s rework rate is {hits:d} of {total:d}'))
def rework_rate(ctx: Ctx, agent: str, hits: int, total: int) -> None:
    assert scope(ctx, agent).rework == pytest.approx(hits / total)


ROUTE = (
    r"^the environment's (?P<route>review desk|gate|alarms) (?P<loop>in the loop|on the loop) "
    r"shows "
)


@then(
    parsers.re(
        ROUTE + r"(?P<raised>\d+) raised, (?P<real>\d+) answered by a real person, "
        r"(?P<simulated>\d+) by a simulated person, (?P<open_>\d+) open, (?P<waited>\d+) "
        r"seconds waited$"
    )
)
def route_counts(
    ctx: Ctx, route: str, loop: str, raised: str, real: str, simulated: str, open_: str, waited: str
) -> None:
    row = route_loop(ctx, route, loop)
    assert (row.raised, row.answered_real, row.answered_simulated, row.open) == (
        int(raised), int(real), int(simulated), int(open_),
    )  # fmt: skip
    assert row.waited == int(waited)


def route_loop(ctx: Ctx, route: str, loop: str) -> RouteLoop:
    names = {"review desk": "review_desk", "gate": "gate", "alarms": "alarms"}
    loops = {"in the loop": "in", "on the loop": "on"}
    return next(
        r
        for r in scope(ctx, "the environment").requests
        if (r.route, r.loop) == (names[route], loops[loop])
    )


@then(
    parsers.re(
        ROUTE + r"(?P<raised>\d+) raised, (?P<withdrawn>\d+) withdrawn, (?P<open_>\d+) open$"
    )
)
def route_withdrawn(
    ctx: Ctx, route: str, loop: str, raised: str, withdrawn: str, open_: str
) -> None:
    row = route_loop(ctx, route, loop)
    assert (row.raised, row.withdrawn, row.open) == (int(raised), int(withdrawn), int(open_))


@then(parsers.re(ROUTE + r"(?P<raised>\d+) raised, (?P<open_>\d+) open$"))
def route_open(ctx: Ctx, route: str, loop: str, raised: str, open_: str) -> None:
    row = route_loop(ctx, route, loop)
    assert (row.raised, row.open) == (int(raised), int(open_))


@then(
    parsers.parse(
        "the environment's time waiting for a person is {all_:d} seconds counting all answers and "
        "{real:d} seconds counting real people only"
    )
)
def waiting(ctx: Ctx, all_: int, real: int) -> None:
    found = scope(ctx, "the environment").waiting
    assert (found.all, found.real) == (all_, real)


def layer_of(ctx: Ctx, who: str, layer: str) -> LayerShare:
    return next(share for share in scope(ctx, who).layers if share.layer == layer)


@then(
    parsers.parse(
        '"{agent}"\'s origination share on the context layer is {context:f} and on the harness '
        "layer is {harness:f}"
    )
)
def origination_two(ctx: Ctx, agent: str, context: float, harness: float) -> None:
    assert layer_of(ctx, agent, "context").origination == context
    assert layer_of(ctx, agent, "harness").origination == harness


@then(parsers.parse('"{agent}"\'s origination share on the context layer is {share:f}'))
def origination_agent(ctx: Ctx, agent: str, share: float) -> None:
    assert layer_of(ctx, agent, "context").origination == share


@then(parsers.parse("the environment's origination share on the context layer is {share:f}"))
def origination_environment(ctx: Ctx, share: float) -> None:
    assert layer_of(ctx, "the environment", "context").origination == share


@then(
    parsers.parse(
        '"{agent}"\'s artefact rework on the context layer is {all_:f} counting all answers and '
        "{real:f} counting real people only"
    )
)
def artefact_rework(ctx: Ctx, agent: str, all_: float, real: float) -> None:
    found = layer_of(ctx, agent, "context").artefact_rework
    assert (found.all, found.real) == (all_, real)


@then(
    parsers.parse(
        '"{agent}"\'s decided share is {all_:f} counting all answers and {real:f} counting real '
        "people only"
    )
)
def decided(ctx: Ctx, agent: str, all_: float, real: float) -> None:
    found = scope(ctx, agent).decided
    assert (found.all, found.real) == (all_, real)


@then(parsers.parse('the department "{department}" has success {success:f}'))
def department_success(ctx: Ctx, department: str, success: float) -> None:
    assert scope(ctx, department).success == success


@then(parsers.parse("the environment has success {success:f}"))
def environment_success(ctx: Ctx, success: float) -> None:
    assert scope(ctx, "the environment").success == success
    assert ctx.view is not None
    rates = [a.success for a in ctx.view.agents if a.success is not None]
    assert sum(rates) / len(rates) != success  # not the mean of the agents' rates


@then("both results are equal")
def equal(ctx: Ctx) -> None:
    assert ctx.view is not None
    assert ctx.again is not None
    assert ctx.view.model_dump_json() == ctx.again.model_dump_json()


@then("they equal the golden numbers the web's fold is checked against")
def golden(ctx: Ctx) -> None:
    assert ctx.view is not None
    expected = json.loads((FIXTURE / "expected-scorecard.json").read_text(encoding="utf-8"))
    assert ctx.view.model_dump(mode="json") == expected
    assert check(ctx.log) == ()


@given(
    parsers.parse(
        'a run with a canary alarm "{alarm}" acknowledged by a real person after {s:d} seconds'
    )
)
def canary(ctx: Ctx, alarm: str, s: int) -> None:
    """Built as the governance work (M4) raises canary alarms, with the public builder."""
    request = alarm_request(PeopleRouting(version=0), alarm, note="the key canary was used")
    assert request.answerers == ("human",)
    seq = add(ctx, request)
    add(ctx, RequestAcknowledged(request=seq, verdict="acknowledged"), lg.PERSON, float(s))
    assert check(ctx.log) == ()


# --- Design note 093: the simulated people's tokens and cost ----------------------------------

CALL_USAGE = UsageTotals(calls=1, input_tokens=400, output_tokens=30)


@given(
    parsers.parse("a run with a handoff request answered by a simulated person after {s:d} seconds")
)
def simulated_handoff(ctx: Ctx, s: int) -> None:
    request = handoff_case(ctx, "case-9")
    ctx.requests["handoff"] = request
    answered_after(ctx, request, "simulated_person", float(s))


@given(parsers.parse('a gate request for "{agent}" that is still open'))
def gate_open(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.seed(ctx.log, agent, "context")
    seed, cand = lg.art("context", agent, 1), lg.art("context", agent, 2)
    ctx.log = lg.propose(ctx.log, agent, "context", cand, seed)
    ctx.log = lg.decide(ctx.log, agent, "context", cand, seed, "promote")
    ctx.requests["gate"] = add(ctx, due_requests(ctx.log, LAB)[0])
    assert check(ctx.log) == ()


def person_call(ctx: Ctx, request: str, cost: float | None) -> PersonCall:
    return PersonCall(
        request=ctx.requests[request], at=ctx.log[-1].at, role="person.desk_reviewer",
        usage=CALL_USAGE, cost_usd=cost,
    )  # fmt: skip


@given(
    parsers.parse("a simulated-person call priced at {dollars:g} dollars on the handoff request")
)
def priced_call(ctx: Ctx, dollars: float) -> None:
    ctx.calls.append(person_call(ctx, "handoff", dollars))


@given("an unpriced simulated-person call on the gate request")
def unpriced_call(ctx: Ctx) -> None:
    ctx.calls.append(person_call(ctx, "gate", None))


@when("the scorecard is folded with the simulated people's calls")
def folded_with_calls(ctx: Ctx) -> None:
    ctx.view = scorecard(ctx.log, people=ctx.calls)


@then(
    parsers.parse(
        "{name}'s people cost is {calls:d} calls, {priced:d} priced, at {dollars:g} dollars"
    )
)
def people_cost(ctx: Ctx, name: str, calls: int, priced: int, dollars: float) -> None:
    found = scope(ctx, name).people_cost
    assert found is not None
    assert (found.calls, found.priced) == (calls, priced)
    assert found.input == CALL_USAGE.input_tokens * calls
    assert found.output == CALL_USAGE.output_tokens * calls
    assert found.cost_usd == pytest.approx(dollars, abs=1e-12)


@then("the environment's token cost is the agent's alone")
def agent_cost_alone(ctx: Ctx) -> None:
    assert ctx.view is not None
    alone = scorecard(ctx.log)
    assert ctx.view.environment.cost_usd == alone.environment.cost_usd
    assert ctx.view.environment.tokens == alone.environment.tokens


@then("no scope has a people cost")
def no_people_cost(ctx: Ctx) -> None:
    assert ctx.view is not None
    cards = (ctx.view.environment, *ctx.view.departments, *ctx.view.agents)
    assert all(card.people_cost is None for card in cards)


@settings(max_examples=40, deadline=None)
@given_(
    st.lists(
        st.tuples(st.sampled_from(("handoff", "gate", "elsewhere")), st.booleans()),
        max_size=12,
    )
)
def test_b093_11_the_environment_counts_every_call_on_a_request_in_the_log(
    calls: list[tuple[str, bool]],
) -> None:
    """B093.11 as a law: the environment counts exactly the calls on requests in the log, and
    no agent or department counts more than the environment."""
    ctx = Ctx()
    simulated_handoff(ctx, 30)
    gate_open(ctx, "ava")
    ctx.requests["elsewhere"] = 10_000  # a request the log never raised
    found = [person_call(ctx, request, 0.001 if priced else None) for request, priced in calls]
    view = scorecard(ctx.log, people=found)
    environment = view.environment.people_cost
    assert environment is not None
    on_log = [c for c in found if c.request != 10_000]
    assert environment.calls == len(on_log)
    assert environment.priced == sum(c.cost_usd is not None for c in on_log)
    for card in (*view.departments, *view.agents):
        assert card.people_cost is not None
        assert card.people_cost.calls <= environment.calls
