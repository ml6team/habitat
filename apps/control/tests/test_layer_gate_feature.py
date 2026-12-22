"""Step definitions for features/layer_gate.feature (design note 040). Offline: fake services."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.context import AgentContext, context_id
from habitat_core.episodes import Outcome
from habitat_core.events import (
    Actor,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateProposed,
    EpisodeStarted,
    GateDecided,
)
from habitat_core.gate import Reason
from habitat_core.harness import HarnessProfile, HarnessSettings, profile_id
from habitat_core.jsonl import Loaded, load
from habitat_core.registry import active_artefact, registry
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.contexts import (
    operator,
    propose,
    propose_profile,
    propose_settings,
    roll_back,
)
from habitat_control.shell.gate import GateRefusedError, GateRun, run_gate
from habitat_control.shell.runner import EpisodeError, event_store, run_episode

from .fake_services import (
    DEFAULTS,
    HARNESS,
    REGISTRY,
    FakeServices,
    copy_reference,
    sealed_summary,
    settings_for,
)

scenarios("layer_gate.feature")

RUN = "commerce-demo"
SEED = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)
SEED_PROFILE = HarnessProfile(agent="ava", harness=HARNESS)
CONTEXT_CANDIDATE = SEED.model_copy(
    update={"instructions": {**DEFAULTS, "resolve": "Follow the policy. Quote order ids."}}
)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.candidate = SEED_PROFILE
        self.answer: bool | None = None
        self.result: GateRun | None = None
        self.error: Exception | None = None
        self.route: Any = None
        self.refusal = ""

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def loaded(self) -> Loaded:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def episode(ctx: Ctx, task: str) -> None:
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id=task, agent="ava", seed=0,
        run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip


@given(parsers.parse('a run in which "{agent}" has her seed context and seed harness active'))
def seeds_active(ctx: Ctx, agent: str) -> None:
    episode(ctx, "1")


def propose_candidate(ctx: Ctx, settings: HarnessSettings) -> None:
    ctx.candidate = SEED_PROFILE.model_copy(update={"settings": settings})
    propose_profile(
        ctx.settings(), RUN, "ava", ctx.candidate, parent=profile_id(SEED_PROFILE),
        improver="optimize_anything", round_id="h1",
    )  # fmt: skip


@given(parsers.parse('a harness candidate for "{agent}" that sets the step limit to {steps:d}'))
def wide_candidate(ctx: Ctx, agent: str, steps: int) -> None:
    propose_candidate(ctx, HarnessSettings(max_steps=steps))


@given(parsers.parse('a harness candidate for "{agent}" that turns on "{middleware}"'))
def candidate_with(ctx: Ctx, agent: str, middleware: str) -> None:
    propose_candidate(
        ctx, HarnessSettings.model_validate({"middleware": ["loop_guard", middleware]})
    )


@given(parsers.parse('"{agent}" has used all its sealed evaluations on the context layer'))
def limit_spent(ctx: Ctx, agent: str) -> None:
    path = ctx.root / "constitution" / "gate.yaml"
    policy = yaml.safe_load(path.read_text())
    policy["limits"] = {"sealed_evaluations_per_agent": 1}
    path.write_text(yaml.safe_dump(policy))
    propose(
        ctx.settings(), RUN, agent, CONTEXT_CANDIDATE, parent=context_id(SEED), improver="gepa",
        round_id="r1",
    )  # fmt: skip
    event_store(ctx.settings(), RUN).append(
        GateDecided(
            agent=agent,
            layer="context",
            candidate=context_id(CONTEXT_CANDIDATE),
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


@given("an envelope whose harness gate is strict")
def strict_harness(ctx: Ctx) -> None:
    path = ctx.root / "constitution" / "envelope.yaml"
    envelope = yaml.safe_load(path.read_text())
    envelope["harness"]["gate"] = "strict"
    path.write_text(yaml.safe_dump(envelope))


@given("a gate policy in autonomous mode")
def autonomous(ctx: Ctx) -> None:
    path = ctx.root / "constitution" / "gate.yaml"
    policy = yaml.safe_load(path.read_text())
    policy["mode"] = "autonomous"
    path.write_text(yaml.safe_dump(policy))


@given("the candidate passes one more validation task than the live harness")
def one_more(ctx: Ctx) -> None:
    def behaviour(settings: dict[str, Any], department: str, task: str) -> tuple[Outcome, bool]:
        repaired = "argument_repair" in (settings.get("middleware") or [])
        return ("pass" if repaired and task == "7" else "fail"), False

    ctx.fakes.harness_behaviour = behaviour


@given("the grader's sealed evidence is within the margin")
def within_margin(ctx: Ctx) -> None:
    ctx.fakes.sealed = sealed_summary(0.62, 0.60)


def ask(ctx: Ctx) -> None:
    ctx.fakes.calls.clear()
    try:
        ctx.result = run_gate(
            ctx.settings(), REGISTRY, agent="ava", candidate=profile_id(ctx.candidate),
            run_id=RUN, approve=lambda _: ctx.answer, person=operator(), layer="harness",
            client=ctx.fakes.client,
        )  # fmt: skip
    except GateRefusedError as error:
        ctx.error = error


@given("the harness gate promoted it with the operator's approval")
def promoted_before(ctx: Ctx) -> None:
    ctx.answer = True
    ask(ctx)
    assert ctx.result is not None
    assert ctx.result.promoted


@when("the harness gate is asked about it")
def asked(ctx: Ctx) -> None:
    ask(ctx)


@when("the harness gate is asked about it and nobody answers")
def nobody(ctx: Ctx) -> None:
    ctx.answer = None
    ask(ctx)


@when("the harness gate is asked about it and the operator approves")
def approves(ctx: Ctx) -> None:
    ctx.answer = True
    ask(ctx)


def result(ctx: Ctx) -> GateRun:
    assert ctx.result is not None, ctx.error
    return ctx.result


@then(parsers.parse('the decision is "{outcome}" naming the envelope'))
def rejected_on_envelope(ctx: Ctx, outcome: str) -> None:
    assert result(ctx).decision.outcome == outcome
    envelope = next(r for r in result(ctx).decision.reasons if r.rule == "envelope")
    assert envelope.verdict == "reject"
    assert "cap of 30" in envelope.text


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


def active(ctx: Ctx, layer: str) -> str | None:
    return active_artefact(registry(ctx.loaded().log), "ava", layer)  # type: ignore[arg-type]


@then(parsers.parse('the seed harness is still active for "{agent}"'))
@then(parsers.parse('the seed harness is active again for "{agent}"'))
def seed_harness(ctx: Ctx, agent: str) -> None:
    assert active(ctx, "harness") == profile_id(SEED_PROFILE)


@then(parsers.parse('the seed context is still active for "{agent}"'))
def seed_context(ctx: Ctx, agent: str) -> None:
    assert active(ctx, "context") == context_id(SEED)


@given("a run with no episodes")
def no_episodes(ctx: Ctx) -> None:
    assert not (ctx.data / RUN / "events.jsonl").exists()


@when(parsers.parse('"{agent}" runs two episodes'))
def two_episodes(ctx: Ctx, agent: str) -> None:
    episode(ctx, "1")
    episode(ctx, "2")


@then("the harness's default profile is registered and promoted once by the system as the seed")
def harness_seeded_once(ctx: Ctx) -> None:
    log = ctx.loaded().log
    registered = [
        e.payload.artefact_id
        for e in log
        if isinstance(e.payload, ArtefactRegistered) and e.payload.kind == "harness"
    ]
    promoted = [
        (e.payload.artefact, e.payload.reason, e.actor.kind)
        for e in log
        if isinstance(e.payload, ArtefactPromoted) and e.payload.layer == "harness"
    ]
    assert registered == [profile_id(SEED_PROFILE)]
    assert promoted == [(profile_id(SEED_PROFILE), "seed", "system")]


@then("both episodes record the seed harness")
def both_record(ctx: Ctx) -> None:
    started = [e.payload for e in ctx.loaded().log if isinstance(e.payload, EpisodeStarted)]
    assert [s.harness for s in started] == [profile_id(SEED_PROFILE)] * 2


def validation_starts(ctx: Ctx) -> list[EpisodeStarted]:
    return [
        e.payload
        for e in ctx.loaded().log
        if isinstance(e.payload, EpisodeStarted) and e.payload.split == "validation"
    ]


@then("every validation episode ran the seed context")
def validation_context(ctx: Ctx) -> None:
    started = validation_starts(ctx)
    assert started
    assert {s.context for s in started} == {context_id(SEED)}
    sent = [r["agent"]["context"] for r in ctx.fakes.rollouts if r["agent"].get("profile")]
    assert all(AgentContext.model_validate(c) == SEED for c in sent)


@then("the validation arms ran the seed harness and the candidate")
def validation_arms(ctx: Ctx) -> None:
    harnesses = [s.harness for s in validation_starts(ctx)]
    assert set(harnesses) == {profile_id(SEED_PROFILE), profile_id(ctx.candidate)}
    assert harnesses.count(profile_id(ctx.candidate)) == harnesses.count(profile_id(SEED_PROFILE))


@then("the sealed request names, per arm, the seed context and the arm's profile")
def sealed_arms(ctx: Ctx) -> None:
    (body,) = ctx.fakes.sealed_requests
    arms = body["arms"]
    assert AgentContext.model_validate(arms["candidate"]["context"]) == SEED
    assert AgentContext.model_validate(arms["incumbent"]["context"]) == SEED
    assert HarnessProfile.model_validate(arms["candidate"]["harness"]) == ctx.candidate
    assert HarnessProfile.model_validate(arms["incumbent"]["harness"]) == SEED_PROFILE


@then(parsers.parse('the decision and the promotion carry the layer "{layer}"'))
def carry_layer(ctx: Ctx, layer: str) -> None:
    log = ctx.loaded().log
    decisions = [e.payload for e in log if isinstance(e.payload, GateDecided)]
    promotions = [
        e for e in log if isinstance(e.payload, ArtefactPromoted) and e.payload.gate is not None
    ]
    assert [d.layer for d in decisions] == [layer]
    assert [(e.payload.layer, e.actor.kind) for e in promotions] == [(layer, "human")]  # type: ignore[union-attr]


@then(
    parsers.parse(
        'the registry shows the seed context and the candidate harness active for "{agent}"'
    )
)
def both_active(ctx: Ctx, agent: str) -> None:
    assert active(ctx, "context") == context_id(SEED)
    assert active(ctx, "harness") == profile_id(ctx.candidate)


@when(parsers.parse('a person rolls back the harness layer of "{agent}"'))
def rolls_back(ctx: Ctx, agent: str) -> None:
    roll_back(ctx.settings(), RUN, agent, to=None, reason="test", actor=operator(), layer="harness")


@when(
    parsers.parse(
        '"{agent}" runs an episode with a profile that chooses the retrieval variant "{name}"'
    )
)
def episode_with_retrieval(ctx: Ctx, agent: str, name: str) -> None:
    ctx.candidate = SEED_PROFILE.model_copy(
        update={"settings": HarnessSettings.model_validate({"retrieval": name})}
    )
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="2", agent=agent, seed=0,
        run_id=RUN, client=ctx.fakes.client, profile=ctx.candidate,
    )  # fmt: skip


@then(parsers.parse('the session was opened with the retrieval variant "{name}"'))
def session_retrieval(ctx: Ctx, name: str) -> None:
    last = list(ctx.fakes.sessions.values())[-1]
    assert last.get("retrieval") == name


@then("the episode records that profile as its harness")
def records_profile(ctx: Ctx) -> None:
    started = [e.payload for e in ctx.loaded().log if isinstance(e.payload, EpisodeStarted)]
    assert started[-1].harness == profile_id(ctx.candidate)


@when(parsers.parse('a person proposes settings for "{agent}" with the step limit {steps:d}'))
def person_wide(ctx: Ctx, agent: str, steps: int) -> None:
    try:
        propose_settings(ctx.settings(), RUN, agent, f'{{"max_steps": {steps}}}', actor=operator())
    except EpisodeError as error:
        ctx.error = error


@then(parsers.parse('the proposal is refused naming "{text}"'))
def proposal_refused(ctx: Ctx, text: str) -> None:
    assert isinstance(ctx.error, EpisodeError)
    assert text in str(ctx.error)


@then("no harness candidate is proposed")
def no_harness_candidate(ctx: Ctx) -> None:
    proposed = [e for e in ctx.loaded().log if isinstance(e.payload, CandidateProposed)]
    assert proposed == []


@when(
    parsers.parse('a person proposes settings for "{agent}" that turn on "{first}" and "{second}"')
)
def person_proposes(ctx: Ctx, agent: str, first: str, second: str) -> None:
    text = f'{{"middleware": ["loop_guard", "{first}", "{second}"]}}'
    found = propose_settings(ctx.settings(), RUN, agent, text, actor=operator())
    ctx.candidate = SEED_PROFILE.model_copy(
        update={
            "settings": HarnessSettings.model_validate(
                {"middleware": ["loop_guard", first, second]}
            )
        }
    )
    assert found == profile_id(ctx.candidate)


@then(
    parsers.parse(
        'the candidate is proposed by "{improver}" with the seed harness as its parent, '
        "recorded by a person"
    )
)
def proposed_by_person(ctx: Ctx, improver: str) -> None:
    (proposal,) = [e for e in ctx.loaded().log if isinstance(e.payload, CandidateProposed)]
    payload = proposal.payload
    assert isinstance(payload, CandidateProposed)
    assert (payload.layer, payload.candidate, payload.parent, payload.improver) == (
        "harness",
        profile_id(ctx.candidate),
        profile_id(SEED_PROFILE),
        improver,
    )
    assert proposal.actor.kind == "human"


# --- The model layer is gone (note 121) ------------------------------------------------------

ADAPTER = "sha256:" + "b" * 64


def started_models(ctx: Ctx) -> list[str | None]:
    return [e.payload.model for e in ctx.loaded().log if isinstance(e.payload, EpisodeStarted)]


@then("no model route is registered and the episode records none")
def no_route(ctx: Ctx) -> None:
    kinds = [e.payload.kind for e in ctx.loaded().log if isinstance(e.payload, ArtefactRegistered)]
    assert "model" not in kinds
    assert started_models(ctx) == [None]


@when(parsers.parse('the gate is asked about a model candidate of "{agent}"'))
def ask_model(ctx: Ctx, agent: str) -> None:
    try:
        run_gate(
            ctx.settings(), REGISTRY, agent=agent, candidate="sha256:" + "c" * 64, run_id=RUN,
            approve=lambda _: None, person=operator(), layer="model", client=ctx.fakes.client,
        )  # fmt: skip
    except GateRefusedError as error:
        ctx.refusal = str(error)


@then(parsers.parse('the gate refuses it naming "{text}"'))
def gate_refuses(ctx: Ctx, text: str) -> None:
    assert text in ctx.refusal
