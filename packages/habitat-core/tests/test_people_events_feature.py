"""Step definitions for features/people_events.feature (design note 060)."""

from pathlib import Path

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.events import (
    Actor,
    ArtefactPromoted,
    CaseHandedOff,
    ConstitutionChanged,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeReviewed,
    EpisodeStarted,
    EvaluationScored,
    Log,
    Payload,
    PersonKind,
    PersonRequested,
    PluginApproved,
    PromotionDeclined,
    RequestAcknowledged,
    RequestSubject,
    RequestWithdrawn,
    RolledBack,
    TaskQueued,
    append,
    envelope_hash,
)
from habitat_core.jsonl import Loaded, load
from habitat_core.state import check
from tests import layer_logs as lg
from tests.factories import RUN, T0

scenarios("people_events.feature")

SIMULATED = Actor(kind="simulated_person", id="person.desk_reviewer")
AGENT = Actor(kind="agent", id="ava")
ACTORS = {
    "an agent": AGENT,
    "the system": lg.SYSTEM,
    "the grader": lg.GRADER,
    "a learner": lg.LEARNER,
    "a simulated person": SIMULATED,
}
BOTH: tuple[PersonKind, ...] = ("human", "simulated_person")
SAMPLE_RUN = Path(__file__).resolve().parents[3] / "fixtures" / "sample-run" / "events.jsonl"
CASE = "case-1"
EPISODE = "ep-1"


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started()
        self.candidate = ""
        self.incumbent = ""
        self.decision = -1
        self.request: int | None = None
        self.refused: Exception | None = None
        self.legacy: tuple[Payload, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def codes_at(log: Log, seq: int) -> set[str]:
    return {p.code for p in check(log) if p.seq == seq}


# --- Given ---------------------------------------------------------------------------------


@given(parsers.parse('a run with a supervised recommendation for "{agent}"'))
def recommendation(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.seed(ctx.log, agent, "context")
    ctx.incumbent = lg.art("context", agent, 1)
    ctx.candidate = lg.art("context", agent, 2)
    ctx.log = lg.propose(ctx.log, agent, "context", ctx.candidate, ctx.incumbent)
    ctx.log = lg.decide(ctx.log, agent, "context", ctx.candidate, ctx.incumbent, "promote")
    ctx.decision = lg.last_seq(ctx.log)
    assert check(ctx.log) == ()


@given(parsers.parse('a run with a handed-off case for "{agent}"'))
def handed_off(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.add(ctx.log, TaskQueued(department="retail", task_id="7", case=CASE))
    ctx.log = lg.add(
        ctx.log,
        EpisodeStarted(
            agent=agent, department="retail", task_id="7", split="free_play", seed=0, case=CASE
        ),
    )
    ctx.log = lg.add(
        ctx.log,
        CaseHandedOff(agent=agent, department="retail", task_id="7", case=CASE, episode_id=EPISODE),
    )
    assert check(ctx.log) == ()


@given(parsers.parse('a run with a graded train episode for "{agent}"'))
def graded_episode(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.add(ctx.log, TaskQueued(department="retail", task_id="3"))
    ctx.log = lg.episode(ctx.log, agent, "3", True, graded=EPISODE)
    assert check(ctx.log) == ()


def _raise(ctx: Ctx, answerers: tuple[PersonKind, ...]) -> None:
    on_case = any(e.payload.type == "CaseHandedOff" for e in ctx.log)
    request = (
        PersonRequested(
            route="review_desk", loop="in", purpose="intervention", reason="handoff",
            subject=RequestSubject(kind="case", id=CASE), answerers=answerers, agent="ava",
            department="retail",
        )
        if on_case
        else PersonRequested(
            route="gate", loop="in", purpose="decision", reason="supervised_gate",
            subject=RequestSubject(kind="decision", id=str(ctx.decision)), answerers=answerers,
            agent="ava", layer="context",
        )
    )  # fmt: skip
    ctx.log = lg.add(ctx.log, request)
    ctx.request = lg.last_seq(ctx.log)
    assert check(ctx.log) == ()


@given(
    parsers.parse("an open request on the {subject} that a real or a simulated person may answer")
)
def open_request_both(ctx: Ctx, subject: str) -> None:
    _raise(ctx, BOTH)


@given(parsers.parse("an open request on the {subject} that only a real person may answer"))
def open_request_human(ctx: Ctx, subject: str) -> None:
    _raise(ctx, ("human",))


@given("a person declined the decision naming the request")
def declined_naming(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _decline(ctx, ctx.request), lg.PERSON)
    assert check(ctx.log) == ()


@given(
    "an episode completion, a grade, a promotion, a decline, a rollback and a plugin approval "
    "without the new fields"
)
def legacy_payloads(ctx: Ctx) -> None:
    ctx.legacy = (
        EpisodeCompleted(
            agent="ava", department="retail", task_id="1", passed=True, reward_basis=("DB",)
        ),
        EpisodeGraded(
            episode_id=EPISODE, agent="ava", department="retail", task_id="1", outcome="pass",
            basis=("DB",), checks=(), reported=(), termination="agent_closed", governed=True,
            trajectory="sha256:" + sha256_hex("t"),
        ),
        ArtefactPromoted(
            agent="ava", layer="context", artefact="a", previous="b", gate=4, reason="approved"
        ),
        PromotionDeclined(agent="ava", layer="context", candidate="a", gate=4, reason="no"),
        RolledBack(agent="ava", layer="context", undone="a", restored="b", reason="asked"),
        PluginApproved(plugin="argument_repair", candidate="c", test=3, reason="read it"),
    )  # fmt: skip


# --- When ----------------------------------------------------------------------------------


def _decline(ctx: Ctx, request: int | None, gate: int | None = None) -> PromotionDeclined:
    return PromotionDeclined(
        agent="ava", layer="context", candidate=ctx.candidate or lg.art("context", "ava", 2),
        gate=ctx.decision if gate is None else gate, reason="not now", request=request,
    )  # fmt: skip


def _promote(ctx: Ctx, request: int | None) -> ArtefactPromoted:
    return ArtefactPromoted(
        agent="ava", layer="context", artefact=ctx.candidate, previous=ctx.incumbent,
        gate=ctx.decision, reason="approved", request=request,
    )  # fmt: skip


def _review(request: int | None, *, case: str | None = None) -> EpisodeReviewed:
    return EpisodeReviewed(
        episode_id=EPISODE, agent="ava", department="retail", task_id="7", verdict="ok",
        note="handled", case=case, request=request,
    )  # fmt: skip


@when("an agent raises a request on the decision")
def agent_raises(ctx: Ctx) -> None:
    request = PersonRequested(
        route="gate", loop="in", purpose="decision", reason="supervised_gate",
        subject=RequestSubject(kind="decision", id=str(ctx.decision)), answerers=("human",),
        agent="ava", layer="context",
    )  # fmt: skip
    ctx.log = lg.add(ctx.log, request, AGENT)


@when("the system raises a request on a decision at a seq that is not a gate decision")
def raises_unknown(ctx: Ctx) -> None:
    request = PersonRequested(
        route="gate", loop="in", purpose="decision", reason="supervised_gate",
        subject=RequestSubject(kind="decision", id="1"), answerers=("human",),
    )  # fmt: skip
    ctx.log = lg.add(ctx.log, request)


@when("a person promotes the decision naming a seq that is not a request")
def promotes_unknown_request(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _promote(ctx, request=1), lg.PERSON)


@when("a simulated person reviews an episode naming the same request")
def simulated_reviews_same(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _review(ctx.request), SIMULATED)


@when("a person declines a gate decision naming the case's request")
def declines_with_case_request(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _decline(ctx, ctx.request, gate=0), lg.PERSON)


@when("a simulated person declines the decision naming the request")
def simulated_declines_naming(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _decline(ctx, ctx.request), SIMULATED)


@when("a simulated person declines the decision without naming a request")
def simulated_declines_bare(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _decline(ctx, None), SIMULATED)


@when("a simulated person reviews the case without naming a request")
def simulated_reviews_bare(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _review(None, case=CASE), SIMULATED)


@when(parsers.parse("an envelope holding {event} is built for {actor}"))
def recorded_by(ctx: Ctx, event: str, actor: str) -> None:
    payloads: dict[str, Payload] = {
        "an episode review": _review(None),
        "an acknowledgement": RequestAcknowledged(request=1, verdict="acknowledged"),
        "a plugin approval": PluginApproved(
            plugin="argument_repair", candidate="c", test=3, reason="read it"
        ),
        "a constitution change": ConstitutionChanged(
            path="gate.yaml", digest_before="a", digest_after="b", reason="v1"
        ),
    }
    try:
        append(ctx.log, run=RUN, at=T0, actor=ACTORS[actor], payload=payloads[event])
    except ValidationError as error:
        ctx.refused = error


@when("a person promotes the decision without naming the request")
def promotes_bare(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _promote(ctx, None), lg.PERSON)


@when("a person withdraws the request")
def person_withdraws(ctx: Ctx) -> None:
    assert ctx.request is not None
    ctx.log = lg.add(ctx.log, RequestWithdrawn(request=ctx.request, reason="no"), lg.PERSON)


@when("the system withdraws the request")
def system_withdraws(ctx: Ctx) -> None:
    assert ctx.request is not None
    ctx.log = lg.add(ctx.log, RequestWithdrawn(request=ctx.request, reason="superseded"))


@when("a judge's score on the episode is recorded by an agent")
def judge_by_agent(ctx: Ctx) -> None:
    scored = EvaluationScored(
        episode_id=EPISODE, agent="ava", department="retail", task_id="3", rubric="completion",
        rubric_digest="sha256:" + sha256_hex("rubric"), judge="judge.completion",
        host="scripted", score=0.5, feedback="half done",
    )  # fmt: skip
    ctx.log = lg.add(ctx.log, scored, AGENT)


@when("a simulated person promotes the decision naming the request")
def simulated_promotes_naming(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _promote(ctx, ctx.request), SIMULATED)


@when("a simulated person promotes the decision without naming a request")
def simulated_promotes_bare(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _promote(ctx, None), SIMULATED)


@when("a simulated person reviews the case naming the request")
def simulated_reviews_naming(ctx: Ctx) -> None:
    ctx.log = lg.add(ctx.log, _review(ctx.request, case=CASE), SIMULATED)


# --- Then ----------------------------------------------------------------------------------


@then(parsers.parse('checking the log reports "{code}" at that event'))
def reports_at_last(ctx: Ctx, code: str) -> None:
    assert code in codes_at(ctx.log, lg.last_seq(ctx.log)), check(ctx.log)


@then("the event is refused")
def refused(ctx: Ctx) -> None:
    assert isinstance(ctx.refused, ValidationError)


@then("the log checks clean")
def clean(ctx: Ctx) -> None:
    assert check(ctx.log) == ()


@then("the request is closed")
def closed(ctx: Ctx) -> None:
    # A second answer naming the same request is refused as closed (B060.4).
    again = lg.add(ctx.log, RequestWithdrawn(request=ctx.request or 0, reason="again"))
    assert "request_closed" in codes_at(again, lg.last_seq(again))


NEW_FIELDS = {"request", "episode_id", "seconds", "cost_usd", "handoff_warranted"}


@then("each serialises without the new field names")
def without_new_fields(ctx: Ctx) -> None:
    for payload in ctx.legacy:
        dumped = payload.model_dump(mode="json")
        added = NEW_FIELDS & dumped.keys()
        if payload.type == "EpisodeGraded":
            added -= {"episode_id"}  # a field since Phase 1
        assert not added, (payload.type, added)


@then("each hashes as before")
def hashes_as_before(ctx: Ctx) -> None:
    # The sample run was recorded before note 060: every envelope still checks against its hash.
    loaded = load(SAMPLE_RUN.read_text())
    assert isinstance(loaded, Loaded), loaded
    for payload in ctx.legacy:
        assert envelope_hash(0, RUN, T0, lg.PERSON, payload, "0" * 64) == sha256_hex(
            canonical_json(
                {
                    "seq": 0,
                    "run": RUN,
                    "at": "2026-10-07T09:00:00Z",
                    "actor": {"kind": "human", "id": "operator"},
                    "payload": payload.model_dump(mode="json", exclude=NEW_FIELDS - {"episode_id"}),
                    "prev": "0" * 64,
                }
            )
        )
