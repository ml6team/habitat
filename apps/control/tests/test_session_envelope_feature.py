"""Step definitions for features/session_envelope.feature (design note 065). Offline: fake env,
rollout and grader; the fake env answers each department's offer."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.harness import HarnessProfile, HarnessSettings, profile_id
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import HarnessRequest, HarnessResult, ProposedHarness
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.contexts import operator, propose_profile, propose_settings
from habitat_control.shell.gate import GateRun, reward_policy, run_gate
from habitat_control.shell.improve import improve_harness
from habitat_control.shell.jobs import Ledger, create_jobs_app
from habitat_control.shell.offers import offers_for
from habitat_control.shell.runner import EpisodeError, manifest, run_episode

from .fake_services import HARNESS, REGISTRY, FakeServices, copy_reference, settings_for

scenarios("session_envelope.feature")

RUN = "commerce-demo"
TOKEN = "round-token"
SEED_PROFILE = HarnessProfile(agent="ava", harness=HARNESS)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.candidate = SEED_PROFILE
        self.result: GateRun | None = None
        self.error: Exception | None = None
        self.client: TestClient | None = None
        self.response: Any = None
        self.request: HarnessRequest | None = None
        self.profile = "local"

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def loaded(self) -> Loaded:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def candidate(ctx: Ctx, settings: HarnessSettings) -> None:
    ctx.candidate = SEED_PROFILE.model_copy(update={"settings": settings})
    propose_profile(
        ctx.settings(), RUN, "ava", ctx.candidate, parent=profile_id(SEED_PROFILE),
        improver="optimize_anything", round_id="h1",
    )  # fmt: skip


# --- Given ---------------------------------------------------------------------------------


@given(parsers.parse('a run in which "{agent}" has her seed context and seed harness active'))
def seeds_active(ctx: Ctx, agent: str) -> None:
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="1", agent=agent, seed=0,
        run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip


@given(parsers.parse('a harness candidate for "{agent}" that hides "{tool:w}"'))
def hides(ctx: Ctx, agent: str, tool: str) -> None:
    candidate(ctx, HarnessSettings(hidden_tools=(tool,)))


@given(parsers.parse('a harness candidate for "{agent}" that chooses the retrieval "{variant:w}"'))
def chooses(ctx: Ctx, agent: str, variant: str) -> None:
    candidate(ctx, HarnessSettings.model_validate({"retrieval": variant}))


@given(
    parsers.parse(
        '"{agent}"\'s departments offer the retrieval "{variant}" with a policy of {chars:d} '
        "characters"
    )
)
def offers_variant(ctx: Ctx, agent: str, variant: str, chars: int) -> None:
    ctx.fakes.variants = {"retail": {variant: chars}}


@given(parsers.parse('a job API for agent "{agent}"'))
def job_api(ctx: Ctx, agent: str) -> None:
    settings = ctx.settings()
    app = create_jobs_app(
        settings, REGISTRY, run_id=RUN, agent=manifest(settings, agent), token=TOKEN,
        reward=reward_policy(settings), ledger=Ledger(), client=ctx.fakes.client,
    )  # fmt: skip
    ctx.client = TestClient(app)


# --- When ----------------------------------------------------------------------------------


@when("the harness gate is asked about it")
def asked(ctx: Ctx) -> None:
    ctx.fakes.calls.clear()
    ctx.result = run_gate(
        ctx.settings(), REGISTRY, agent="ava", candidate=profile_id(ctx.candidate), run_id=RUN,
        approve=lambda _: None, person=operator(), layer="harness", client=ctx.fakes.client,
    )  # fmt: skip


def job(ctx: Ctx, settings: HarnessSettings) -> None:
    assert ctx.client is not None
    ctx.fakes.calls.clear()
    profile = SEED_PROFILE.model_copy(update={"settings": settings})
    body = {"department": "retail", "task_id": "1", "profile": profile.model_dump(mode="json")}
    ctx.response = ctx.client.post(
        "/jobs/episodes", json=body, headers={"authorization": f"Bearer {TOKEN}"}
    )


@when(
    parsers.parse(
        'a job asks for train task "{task}" with a profile that notes the tool "{tool:w}"'
    )
)
def job_notes(ctx: Ctx, task: str, tool: str) -> None:
    job(ctx, HarnessSettings(tool_notes={tool: "Renew before the due date."}))


@when(parsers.parse('a job asks for train task "{task}" with a profile that hides "{tool:w}"'))
def job_hides(ctx: Ctx, task: str, tool: str) -> None:
    job(ctx, HarnessSettings(hidden_tools=(tool,)))


@when(parsers.parse('a person proposes settings for "{agent}" that hide "{tool:w}"'))
def person_proposes(ctx: Ctx, agent: str, tool: str) -> None:
    settings = ctx.settings()
    try:
        propose_settings(
            settings, RUN, agent, f'{{"hidden_tools": ["{tool}"]}}', actor=operator(),
            offers=offers_for(settings, manifest(settings, agent), REGISTRY, ctx.fakes.client),
        )  # fmt: skip
    except EpisodeError as error:
        ctx.error = error


@when(parsers.parse('a harness round starts for "{agent}" on the profile "{profile}"'))
def round_starts(ctx: Ctx, agent: str, profile: str) -> None:
    assert profile == ctx.profile

    def learner(request: HarnessRequest, token: str) -> HarnessResult:
        ctx.request = request
        seed = ProposedHarness(settings=request.active.settings, parents=())
        return HarnessResult(candidates=(seed,), best=0, episodes=0)

    improve_harness(
        ctx.settings(), REGISTRY, agent=agent, run_id=RUN, learner=learner, budget=12,
        client=ctx.fakes.client,
    )  # fmt: skip


# --- Then ----------------------------------------------------------------------------------


@then(parsers.parse('the decision is "{outcome}" naming "{text}"'))
def decision(ctx: Ctx, outcome: str, text: str) -> None:
    assert ctx.result is not None
    found = ctx.result.decision
    assert found.outcome == outcome, found.reasons
    envelope = next(r for r in found.reasons if r.rule == "envelope")
    assert envelope.verdict == "reject"
    assert text in envelope.text, envelope.text


@then("no session was opened and no episode ran")
def no_episode(ctx: Ctx) -> None:
    assert not any(call.endswith("/sessions") for call in ctx.fakes.calls), ctx.fakes.calls
    assert not any(call.endswith("/episodes") for call in ctx.fakes.calls), ctx.fakes.calls
    assert any(call.endswith("/offer") for call in ctx.fakes.calls), ctx.fakes.calls


@then(parsers.parse('it is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert ctx.response.status_code == 422, ctx.response.text
    assert text in ctx.response.text


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert not any(call.endswith("/sessions") for call in ctx.fakes.calls), ctx.fakes.calls


@then("the job ran one episode")
def ran(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    assert sum(call.endswith("/episodes") for call in ctx.fakes.calls) == 1


@then(parsers.parse('the proposal is refused naming "{text}"'))
def proposal_refused(ctx: Ctx, text: str) -> None:
    assert ctx.error is not None
    assert text in str(ctx.error)


@then("no harness candidate is proposed")
def nothing_proposed(ctx: Ctx) -> None:
    proposed = [
        e
        for e in ctx.loaded().log
        if e.payload.type == "CandidateProposed" and e.payload.layer == "harness"
    ]
    assert proposed == []


@then(parsers.parse('the learner\'s request holds the offers of "{first}" and "{second}"'))
def request_offers(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.request is not None
    assert ctx.request.sessions is not None
    departments = {o.department for o in ctx.request.sessions.offers}
    assert departments == {first, second}
    assert all(o.tools for o in ctx.request.sessions.offers)


@then(parsers.parse("the learner's request holds a context window of {tokens:d} tokens"))
def request_window(ctx: Ctx, tokens: int) -> None:
    assert ctx.request is not None
    assert ctx.request.sessions is not None
    assert ctx.request.sessions.context_window == tokens
