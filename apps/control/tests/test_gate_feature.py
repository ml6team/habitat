"""Step definitions for features/gate.feature (design note 021). Offline: fake services."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.context import AgentContext, context_id
from habitat_core.episodes import Outcome
from habitat_core.events import (
    Actor,
    AgentRef,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateProposed,
    DepartmentRef,
    EpisodeGraded,
    EpisodeReviewed,
    GateDecided,
    PersonRequested,
    PromotionDeclined,
)
from habitat_core.gate import Reason
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.people import review
from habitat_core.registry import active_artefact, registry
from habitat_core.requests import request_rows
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner, Result

from habitat_control.shell.artefacts import put_context
from habitat_control.shell.contexts import operator, propose
from habitat_control.shell.gate import GateRefusedError, GateRun, run_gate
from habitat_control.shell.runner import artefact_store, event_store, run_episode

from .fake_services import (
    DEFAULTS,
    HARNESS,
    REGISTRY,
    FakeServices,
    copy_reference,
    sealed_summary,
    settings_for,
)

scenarios("gate.feature")

RUN = "commerce-demo"
SEED = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)
CANDIDATE = AgentContext(
    agent="ava",
    harness=HARNESS,
    instructions={**DEFAULTS, "resolve": "Follow the policy. Quote order ids with their #."},
)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.candidate = CANDIDATE
        self.answer: bool | None = None
        self.result: GateRun | None = None
        self.error: Exception | None = None
        self.tmp = tmp
        self.recorded_log = tmp / "recorded.jsonl"
        self.recorded_seq = -1
        self.cli: Result | None = None
        # B081.11: a log built in memory, and the decision it records.
        self.extra_log: tuple[Any, ...] = ()
        self.extra_decision: Any = None

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def loaded(self) -> Loaded:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('a run in which "{agent}" has the seed context active'))
def seed_active(ctx: Ctx, agent: str) -> None:
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="1", agent=agent, seed=0,
        run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip


@given(parsers.parse('a context for "{owner}" registered as a candidate for "{agent}"'))
def foreign_candidate(ctx: Ctx, owner: str, agent: str) -> None:
    foreign = CANDIDATE.model_copy(update={"agent": owner})
    put_context(artefact_store(ctx.settings()), foreign)
    store = event_store(ctx.settings(), RUN)
    now = datetime.now(UTC)
    system = Actor(kind="system", id="control")
    store.append(
        ArtefactRegistered(artefact_id=context_id(foreign), kind="context", level=0, parents=()),
        system,
        now,
    )
    store.append(
        CandidateProposed(
            agent=agent,
            layer="context",
            candidate=context_id(foreign),
            parent=context_id(SEED),
            improver="buggy",
            round="r1",
        ),
        Actor(kind="learner", id="buggy"),
        now,
    )
    ctx.candidate = foreign


@given(parsers.parse('a candidate context proposed for "{agent}"'))
def proposed(ctx: Ctx, agent: str) -> None:
    propose(
        ctx.settings(), RUN, agent, CANDIDATE,
        parent=context_id(SEED), improver="gepa", round_id="r1",
    )  # fmt: skip


@given(parsers.parse('"{agent}" has used all its sealed evaluations'))
def limit_spent(ctx: Ctx, agent: str) -> None:
    path = ctx.root / "constitution" / "gate.yaml"
    policy = yaml.safe_load(path.read_text())
    policy["limits"] = {"sealed_evaluations_per_agent": 1}
    path.write_text(yaml.safe_dump(policy))
    event_store(ctx.settings(), RUN).append(
        GateDecided(
            agent=agent,
            layer="context",
            candidate=context_id(CANDIDATE),
            incumbent=context_id(SEED),
            outcome="reject",
            mode="supervised",
            reasons=(Reason(rule="sealed", verdict="reject", text="worse"),),
            validation=None,
            sealed=sealed_summary(0.4, 0.6),
        ),
        Actor(kind="system", id="gate"),
        datetime.now(UTC),
    )


@given("the candidate and the live context pass the same validation tasks")
def same(ctx: Ctx) -> None:
    def behaviour(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        return ("pass" if task == "8" else "fail"), False

    ctx.fakes.behaviour = behaviour


@given("the candidate passes one more validation task than the live context")
def one_more(ctx: Ctx) -> None:
    def behaviour(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        better = resolve == CANDIDATE.instructions["resolve"] and task == "7"
        return ("pass" if better else "fail"), False

    ctx.fakes.behaviour = behaviour


@given("the grader's sealed evidence is within the margin")
def within_margin(ctx: Ctx) -> None:
    ctx.fakes.sealed = sealed_summary(0.62, 0.60)


def ask(ctx: Ctx) -> None:
    ctx.fakes.calls.clear()
    try:
        ctx.result = run_gate(
            ctx.settings(), REGISTRY, agent="ava", candidate=context_id(ctx.candidate),
            run_id=RUN, approve=lambda _: ctx.answer, person=operator(), client=ctx.fakes.client,
        )  # fmt: skip
    except GateRefusedError as error:
        ctx.error = error


@when("the gate is asked about it")
def asked(ctx: Ctx) -> None:
    ask(ctx)


@when("the gate is asked about it and the operator approves")
def approves(ctx: Ctx) -> None:
    ctx.answer = True
    ask(ctx)


@when("the gate is asked about it and the operator declines")
def declines(ctx: Ctx) -> None:
    ctx.answer = False
    ask(ctx)


def result(ctx: Ctx) -> GateRun:
    assert ctx.result is not None, ctx.error
    return ctx.result


NAMES = {
    "the envelope": "envelope",
    "the validation gain": "validation",
    "the ceiling": "ceiling",
    "the autonomy precondition": "autonomy",
}


@then(parsers.parse('the decision is "{outcome}" naming {what}'))
def decision_naming(ctx: Ctx, outcome: str, what: str) -> None:
    assert result(ctx).decision.outcome == outcome, result(ctx).decision.reasons
    rule = NAMES[what]
    verdict = "reject" if outcome == "reject" else "hold"
    assert any(r.rule == rule and r.verdict == verdict for r in result(ctx).decision.reasons)


@then(parsers.parse('the decision is "{outcome}"'))
def decision_is(ctx: Ctx, outcome: str) -> None:
    assert result(ctx).decision.outcome == outcome, result(ctx).decision.reasons


@then("no service was called")
def no_calls(ctx: Ctx) -> None:
    assert ctx.fakes.calls == []


@then("the gate refuses naming the limit")
def refuses_limit(ctx: Ctx) -> None:
    assert isinstance(ctx.error, GateRefusedError)
    assert "sealed evaluations" in str(ctx.error)


@then("the grader was never asked for sealed evidence")
def no_sealed(ctx: Ctx) -> None:
    assert ctx.fakes.sealed_requests == []


@then(parsers.parse('the candidate is the active context of "{agent}"'))
def candidate_active(ctx: Ctx, agent: str) -> None:
    assert active_artefact(registry(ctx.loaded().log), agent, "context") == context_id(CANDIDATE)


@then("the promotion is recorded by a person")
def by_person(ctx: Ctx) -> None:
    promotions = [
        e for e in ctx.loaded().log if isinstance(e.payload, ArtefactPromoted) and e.payload.gate
    ]
    assert [e.actor.kind for e in promotions] == ["human"]


@then(parsers.parse('the seed is still the active context of "{agent}"'))
def seed_still(ctx: Ctx, agent: str) -> None:
    assert active_artefact(registry(ctx.loaded().log), agent, "context") == context_id(SEED)


@then("the log records the decline by a person")
def decline_by_person(ctx: Ctx) -> None:
    declined = [e for e in ctx.loaded().log if isinstance(e.payload, PromotionDeclined)]
    assert [e.actor.kind for e in declined] == ["human"]


# --- The balanced gate and people in the loop (notes 059 and 061) ------------------------------


def edit_constitution(ctx: Ctx, name: str, change: dict[str, object]) -> None:
    path = ctx.root / "constitution" / name
    found = yaml.safe_load(path.read_text())
    found.update(change)
    path.write_text(yaml.safe_dump(found))


@given(parsers.parse("the per-episode ceiling in budgets.yaml is {tokens:d} tokens"))
def ceiling(ctx: Ctx, tokens: int) -> None:
    edit_constitution(ctx, "budgets.yaml", {"episode": {"tokens": tokens}})


@given(
    "the candidate hands off on every validation task, where the grader says no task's gold "
    "has a handoff"
)
def candidate_hands_off(ctx: Ctx) -> None:
    def behaviour(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        return "fail", resolve == CANDIDATE.instructions["resolve"]

    ctx.fakes.behaviour = behaviour
    ctx.fakes.warranted = False


@then(
    parsers.parse(
        "the decision's validation evidence gives the candidate an unwarranted handoff rate of "
        "{candidate:f} and the live context {incumbent:f}"
    )
)
def unwarranted_rates(ctx: Ctx, candidate: float, incumbent: float) -> None:
    validation = result(ctx).evidence.validation
    assert validation is not None
    assert validation.candidate.unwarranted_handoff_rate == candidate
    assert validation.incumbent.unwarranted_handoff_rate == incumbent


@when("the gate is asked about it and the operator defers")
def defers(ctx: Ctx) -> None:
    ctx.answer = None
    ask(ctx)


def requests_of(ctx: Ctx) -> list[tuple[int, PersonRequested]]:
    return [(e.seq, e.payload) for e in ctx.loaded().log if isinstance(e.payload, PersonRequested)]


LOOPS = {"in the loop": "in", "on the loop": "on"}


@then(parsers.parse("the log holds a request on the gate, {loop}, for the {subject}"))
def gate_request(ctx: Ctx, loop: str, subject: str) -> None:
    found = [r for _, r in requests_of(ctx) if r.route == "gate" and r.subject.kind == subject]
    assert len(found) == 1, requests_of(ctx)
    assert found[0].loop == LOOPS[loop]
    if subject == "decision":
        assert found[0].subject.id == str(result(ctx).seq)


@then("the promotion names that request and the log checks clean")
def promotion_names(ctx: Ctx) -> None:
    (seq, _) = next((s, r) for s, r in requests_of(ctx) if r.subject.kind == "decision")
    promoted = [
        e.payload
        for e in ctx.loaded().log
        if isinstance(e.payload, ArtefactPromoted) and e.payload.gate is not None
    ]
    assert [p.request for p in promoted] == [seq]


@then("the request is open")
def request_open(ctx: Ctx) -> None:
    rows = request_rows(ctx.loaded().log)
    assert [r.state for r in rows if r.subject.kind == "decision"] == ["open"]


@given("the gate runs in autonomous mode")
def autonomous(ctx: Ctx) -> None:
    edit_constitution(ctx, "gate.yaml", {"mode": "autonomous"})


@given(
    parsers.parse('a person reviewed every one of "{agent}"\'s episodes, agreeing with the grader')
)
def reviewed_all(ctx: Ctx, agent: str) -> None:
    store = event_store(ctx.settings(), RUN)
    graded = [
        e.payload
        for e in store.read()
        if isinstance(e.payload, EpisodeGraded) and e.payload.agent == agent
    ]
    assert graded
    for found in graded:
        verdict = "ok" if found.outcome == "pass" else "rework"
        reviewed = review(store.read(), found.episode_id, verdict, "checked")
        assert isinstance(reviewed, EpisodeReviewed), reviewed
        store.append(reviewed, operator(), datetime.now(UTC))


RECORDED = (
    Path(__file__).resolve().parents[3]
    / "packages"
    / "habitat-core"
    / "tests"
    / "fixtures"
    / "library-desk-harness-decision.json"
)
LIBRARY = Path(__file__).resolve().parents[3] / "fixtures" / "library-desk"


@given("a run's log holding last night's harness decision for the library desk")
def recorded_log(ctx: Ctx) -> None:
    import json

    from habitat_core.events import RunStarted, append
    from habitat_core.town import default_layout

    recorded = json.loads(RECORDED.read_text())["payload"]
    decision = GateDecided.model_validate(recorded)
    system = Actor(kind="system", id="control")
    log: tuple[Any, ...] = ()
    now = datetime(2026, 10, 8, 23, 0, tzinfo=UTC)

    def add(payload: Any, actor: Actor = system) -> None:
        nonlocal log
        log = append(log, run="library-desk-night", at=now, actor=actor, payload=payload)

    add(
        RunStarted(
            run_id="library-desk-night", workspace="library-desk", profile="local", seed=0,
            departments=(DepartmentRef(id="desk", name="Front desk", domain="library"),),
            agents=(AgentRef(id="robin", name="Robin", badges=("desk",)),),
            layout=default_layout(("desk",)),
        )
    )  # fmt: skip
    for artefact in (decision.incumbent, decision.candidate):
        add(ArtefactRegistered(artefact_id=artefact, kind="harness", level=0, parents=()))
    add(
        ArtefactPromoted(
            agent="robin", layer="harness", artefact=decision.incumbent, previous=None, gate=None,
            reason="seed",
        )
    )  # fmt: skip
    add(
        CandidateProposed(
            agent="robin", layer="harness", candidate=decision.candidate,
            parent=decision.incumbent, improver="optimize_anything", round="r3",
        ),
        Actor(kind="learner", id="optimize_anything"),
    )  # fmt: skip
    add(decision, Actor(kind="system", id="gate"))
    ctx.recorded_log = ctx.tmp / "library-desk-night.jsonl"
    ctx.recorded_log.write_text(export_jsonl(log))
    ctx.recorded_seq = len(log) - 1


@when("habitat rescore runs on that decision under note 059's version 1 policy")
def rescore(ctx: Ctx) -> None:
    from habitat_control.cli import app

    ctx.cli = CliRunner().invoke(
        app,
        [
            "rescore", "--log", str(ctx.recorded_log), "--decision", str(ctx.recorded_seq),
            "--workspace", str(LIBRARY),
        ],
    )  # fmt: skip


@then("it exits 0")
def exits_zero(ctx: Ctx) -> None:
    assert ctx.cli is not None
    assert ctx.cli.exit_code == 0, ctx.cli.output


@then('it prints "reject" with the validation tie as the only reject reason')
def prints_reject(ctx: Ctx) -> None:
    assert ctx.cli is not None
    after = ctx.cli.output.split("re-scored under gate.yaml version 1: ", 1)[1]
    assert after.startswith("reject"), ctx.cli.output
    rejects = [line.split()[1] for line in after.splitlines() if line.strip().startswith("reject ")]
    assert rejects == ["validation"], ctx.cli.output
    assert "tokens per resolved task 48,930 against 65,486" in after


# --- B081.11: re-scoring reads the calibration from before the decision -----------------------


def _completion_fell(before: float, after: float) -> Any:
    found = sealed_summary(0.62, 0.60)
    pooled = found.pooled.model_copy(
        update={
            "candidate": found.pooled.candidate.model_copy(update={"completion": after}),
            "incumbent": found.pooled.incumbent.model_copy(update={"completion": before}),
        }
    )
    return found.model_copy(update={"pooled": pooled})


def _add(ctx: Ctx, payload: Any, actor: Actor | None = None) -> None:
    from habitat_core.events import append

    ctx.extra_log = append(
        ctx.extra_log, run=RUN, at=datetime(2026, 10, 10, 9, 0, tzinfo=UTC),
        actor=actor or Actor(kind="system", id="control"), payload=payload,
    )  # fmt: skip


def _reviews(ctx: Ctx, verdict: str) -> None:
    from habitat_core.events import EvaluationScored

    from habitat_control.shell.judges import read_rubrics

    rubrics = read_rubrics(ctx.root, ctx.settings().workspace)
    assert rubrics is not None
    assert not isinstance(rubrics, tuple)
    completion = rubrics.get("completion")
    assert completion is not None
    from habitat_core.judging import rubric_digest

    for index in range(50):
        episode = f"calibration-{index:03d}"
        if verdict == "ok":
            _add(
                ctx,
                EvaluationScored(
                    episode_id=episode, agent="ava", department="retail", task_id="1",
                    rubric="completion", rubric_digest=rubric_digest(completion),
                    judge=completion.judge, host="scripted", score=0.9, feedback="done",
                ),
            )  # fmt: skip
        _add(
            ctx,
            EpisodeReviewed(
                episode_id=episode, agent="ava", department="retail", task_id="1",
                verdict=verdict,  # type: ignore[arg-type]
                note="checked",
            ),
            Actor(kind="human", id="jo"),
        )  # fmt: skip


@given(
    parsers.parse(
        "a run's log holding a decision whose sealed completion fell from {before:g} to {after:g}"
    )
)
def decision_with_completion(ctx: Ctx, before: float, after: float) -> None:
    from habitat_core.events import RunStarted
    from habitat_core.town import default_layout

    ctx.extra_log = ()
    _add(
        ctx,
        RunStarted(
            run_id=RUN, workspace="commerce-demo", profile="local", seed=0,
            departments=(DepartmentRef(id="retail", name="Retail", domain="retail"),),
            agents=(AgentRef(id="ava", name="Ava", badges=("retail",)),),
            layout=default_layout(("retail",)),
        ),
    )  # fmt: skip
    seed, candidate = context_id(SEED), context_id(CANDIDATE)
    for artefact in (seed, candidate):
        _add(ctx, ArtefactRegistered(artefact_id=artefact, kind="context", level=0, parents=()))
    _add(
        ctx,
        ArtefactPromoted(
            agent="ava", layer="context", artefact=seed, previous=None, gate=None, reason="seed"
        ),
    )
    _add(
        ctx,
        CandidateProposed(
            agent="ava", layer="context", candidate=candidate, parent=seed, improver="gepa",
            round="r1",
        ),
        Actor(kind="learner", id="gepa"),
    )  # fmt: skip
    sealed = _completion_fell(before, after)
    ctx.extra_decision = GateDecided(
        agent="ava", layer="context", candidate=candidate, incumbent=seed, outcome="promote",
        mode="supervised", reasons=(Reason(rule="sealed", verdict="pass", text="recorded"),),
        validation=sealed.pooled, sealed=sealed,
    )  # fmt: skip


@given(
    "50 episodes reviewed by real people in agreement with the completion judge before the decision"
)
def agreeing_before(ctx: Ctx) -> None:
    _reviews(ctx, "ok")
    _add(ctx, ctx.extra_decision, Actor(kind="system", id="gate"))
    ctx.recorded_seq = len(ctx.extra_log) - 1


@given("the same episodes reviewed again by real people against the completion judge after it")
def disagreeing_after(ctx: Ctx) -> None:
    _reviews(ctx, "rework")
    ctx.recorded_log.write_text(export_jsonl(ctx.extra_log))


@when("habitat rescore runs on that decision under the reference workspace's policy")
def rescore_reference(ctx: Ctx) -> None:
    from habitat_control.cli import app

    ctx.cli = CliRunner().invoke(
        app,
        [
            "rescore", "--log", str(ctx.recorded_log), "--decision", str(ctx.recorded_seq),
            "--workspace", str(ctx.root),
        ],
    )  # fmt: skip


@then(parsers.parse('its completion reason is "{verdict}" and says "{text}"'))
def rescored_completion(ctx: Ctx, verdict: str, text: str) -> None:
    assert ctx.cli is not None
    after = ctx.cli.output.split("re-scored under gate.yaml version 1: ", 1)[1]
    (line,) = [line for line in after.splitlines() if line.split()[1:2] == ["completion"]]
    assert line.split()[0] == verdict, ctx.cli.output
    assert text in line, ctx.cli.output
