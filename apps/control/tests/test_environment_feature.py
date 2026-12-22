"""Step definitions for features/environment.feature (design note 027). Offline: fake env,
rollout and grader behind the job API, and a scripted search that calls it over HTTP."""

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from habitat_core.context import AgentContext
from habitat_core.environment import EnvVariant, variant_id
from habitat_core.episodes import Usage
from habitat_core.events import (
    Actor,
    ArtefactRegistered,
    EnvironmentProposed,
    EnvironmentScored,
    EnvironmentSearched,
    EpisodeStarted,
    VerifierTouchAttempted,
)
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import (
    ArmResult,
    Proposal,
    SearchBudget,
    SearchRequest,
    SearchResult,
    TaskList,
)
from habitat_core.splits import SplitLock, sealed_digest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.environment import CheckEntry
from habitat_control.shell.environments import (
    EnvironmentRound,
    adopt,
    improve_environment,
    record_search,
    search_command,
)
from habitat_control.shell.gate import reward_policy
from habitat_control.shell.jobs import Ledger, create_jobs_app
from habitat_control.shell.runner import ensure_run, manifest

from .fake_services import REFERENCE, REGISTRY, FakeServices, copy_reference, settings_for

scenarios("environment.feature")

RUN = "commerce-demo"
TOKEN = "round-token"
PERSON = Actor(kind="human", id="operator")


def variant(task: str, label: str = "a") -> EnvVariant:
    return EnvVariant(
        department="retail", task_id=task, rules=f"# {label}\nclass _Rules(Rules): pass\n"
    )


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.client: TestClient | None = None
        self.response: Any = None
        self.round: EnvironmentRound | None = None
        self.tasks: TaskList | None = None
        self.variant: EnvVariant | None = None

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def loaded(self) -> Loaded:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def api(ctx: Ctx) -> TestClient:
    assert ctx.client is not None
    return ctx.client


@given(parsers.parse('a round\'s job API for agent "{agent}"'))
def job_api(ctx: Ctx, agent: str) -> None:
    settings = ctx.settings()
    app = create_jobs_app(
        settings, REGISTRY, run_id=RUN, agent=manifest(settings, agent), token=TOKEN,
        reward=reward_policy(settings), ledger=Ledger(), client=ctx.fakes.client,
    )  # fmt: skip
    ctx.client = TestClient(app)


def episode(ctx: Ctx, task: str, found: EnvVariant) -> None:
    context = AgentContext(
        agent="ava",
        harness="habitat.dspy_react",
        instructions={"triage": "Name what the customer needs.", "resolve": "Follow the policy."},
    )
    ctx.variant = found
    ctx.response = api(ctx).post(
        "/jobs/episodes",
        headers={"authorization": f"Bearer {TOKEN}"},
        json={
            "department": "retail",
            "task_id": task,
            "context": context.model_dump(mode="json"),
            "variant": found.model_dump(mode="json"),
            "tag": "abmcts",
        },
    )


@when(parsers.parse('the search asks for an episode on a variant of the validation task "{task}"'))
@when(parsers.parse('the search asks for an episode on a variant of task "{task}"'))
def ask_episode(ctx: Ctx, task: str) -> None:
    episode(ctx, task, variant(task))


@when("the search asks for an episode on a variant of a sealed retail task")
def ask_sealed(ctx: Ctx) -> None:
    lock = SplitLock.model_validate_json(
        (REFERENCE / "constitution" / "splits.lock.json").read_text()
    )
    sealed = next(
        str(i)
        for i in range(200)
        if sealed_digest("retail", str(i)) in lock.departments["retail"].test
    )
    episode(ctx, sealed, variant(sealed))


@then("it is refused as forbidden")
def forbidden(ctx: Ctx) -> None:
    assert ctx.response.status_code == 403, ctx.response.text


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert ctx.fakes.sessions == {}


@given("an env runtime whose record of the next episode lists a verifier touch")
def touch_next(ctx: Ctx) -> None:
    ctx.fakes.touch_next = True


@then("the run records a verifier touch for that episode and variant")
def touch_recorded(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    assert ctx.variant is not None
    touches = [e.payload for e in ctx.loaded().log if isinstance(e.payload, VerifierTouchAttempted)]
    (touch,) = touches
    assert touch.environment == variant_id(ctx.variant)
    assert touch.episode_id == ctx.response.json()["episode_id"]


@given("a grader whose answer to the next check also carries the record it graded")
def grader_extra(ctx: Ctx) -> None:
    ctx.fakes.check_extra = {
        "record": {"calls": [{"name": "cancel_pending_order", "arguments": {"order_id": "#W1"}}]}
    }


@given("a grader that answers the next check with the env runtime's refusal of the variant's setup")
def grader_refuses(ctx: Ctx) -> None:
    ctx.fakes.refuse_check = (
        'the env runtime refused the variant: {"detail":"setup call 0 (get_reservation_details) '
        'failed: Error: Reservation RES001 not found"}'
    )


@then("the answer says it is not solvable, naming the refused setup")
def refused_setup(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    answer = ctx.response.json()
    assert answer["solvable"] is False
    assert any("setup call 0" in reason for reason in answer["reasons"])


@when(parsers.parse('the search asks whether a variant of task "{task}" is solvable'))
def ask_check(ctx: Ctx, task: str) -> None:
    ctx.response = api(ctx).post(
        "/jobs/variants/check",
        headers={"authorization": f"Bearer {TOKEN}"},
        json={"variant": variant(task).model_dump(mode="json"), "tag": "abmcts"},
    )


@then("the answer holds whether it is solvable and its reasons")
def verdict_fields(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    assert set(ctx.response.json()) == {"solvable", "outcome", "reasons"}


@then("it holds no tool call, argument or state")
def no_gold(ctx: Ctx) -> None:
    text = ctx.response.text
    assert "cancel_pending_order" not in text
    assert "#W1" not in text


# --- B027.9 ----------------------------------------------------------------------------------


FIRST = variant("1", "first")
SECOND = variant("1", "second")


@given(
    parsers.parse(
        'a scripted search that evaluates two variants of task "{task}" with {n:d} rollouts each '
        "and claims to have spent {claimed:d} rollout"
    )
)
def scripted_search(ctx: Ctx, task: str, n: int, claimed: int) -> None:
    ctx.fakes.unsolvable = set()
    ctx.requests = []  # type: ignore[attr-defined]

    def search(request: SearchRequest, token: str) -> SearchResult:
        ctx.requests.append(request)  # type: ignore[attr-defined]
        headers = {"authorization": f"Bearer {token}"}
        with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
            for found in (FIRST, SECOND):
                http.post(
                    "/jobs/variants/check",
                    headers=headers,
                    json={"variant": found.model_dump(mode="json"), "tag": "abmcts"},
                ).raise_for_status()
                for seed in range(n):
                    http.post(
                        "/jobs/episodes",
                        headers=headers,
                        json={
                            "department": "retail",
                            "task_id": task,
                            "seed": seed,
                            "context": request.context.model_dump(mode="json"),
                            "variant": found.model_dump(mode="json"),
                            "tag": "abmcts",
                        },
                    ).raise_for_status()
        proposals = (
            Proposal(variant=FIRST, parent=None, operator="write"),
            Proposal(variant=SECOND, parent=variant_id(FIRST), operator="revise"),
        )
        arm = ArmResult(arm="abmcts", proposals=proposals, curriculum=(), designs=claimed)
        return SearchResult(arms=(arm,))

    ctx.searcher = search  # type: ignore[attr-defined]


@given(parsers.parse('whose designer reported {calls:d} calls on "{role}"'))
def designer_reported(ctx: Ctx, calls: int, role: str) -> None:
    inner = ctx.searcher  # type: ignore[attr-defined]
    ctx.usage = (Usage(role=role, calls=calls, input_tokens=5400, output_tokens=900),)  # type: ignore[attr-defined]

    def search(request: SearchRequest, token: str) -> SearchResult:
        return inner(request, token).model_copy(update={"usage": ctx.usage})  # type: ignore[attr-defined]

    ctx.searcher = search  # type: ignore[attr-defined]


@then(parsers.parse('the round carries the search\'s usage on "{role}"'))
def search_usage(ctx: Ctx, role: str) -> None:
    assert ctx.round is not None
    assert ctx.round.usage == ctx.usage  # type: ignore[attr-defined]
    assert [u.role for u in ctx.round.usage] == [role]


CHECKOUT = Path("/checkout")


@when(parsers.parse('the search\'s command is built with HABITAT_ENVSEARCH_PYTHON "{python}"'))
def image_command(ctx: Ctx, python: str) -> None:
    ctx.command = search_command({"HABITAT_ENVSEARCH_PYTHON": python}, lambda: CHECKOUT)  # type: ignore[attr-defined]


@when("the search's command is built without HABITAT_ENVSEARCH_PYTHON")
def native_command(ctx: Ctx) -> None:
    ctx.command = search_command({}, lambda: CHECKOUT)  # type: ignore[attr-defined]


@then(parsers.parse('the command is "{text}"'))
def command_is(ctx: Ctx, text: str) -> None:
    assert " ".join(ctx.command) == text.replace("<checkout>", str(CHECKOUT))  # type: ignore[attr-defined]


@when("the environment round runs for retail")
def round_runs(ctx: Ctx) -> None:
    ctx.round = improve_environment(
        ctx.settings(), REGISTRY, department="retail", run_id=RUN,
        searcher=ctx.searcher,  # type: ignore[attr-defined]
        arms=("abmcts",), budget=SearchBudget(rollouts=8, designs=4, k=2), tasks=("1",),
        client=ctx.fakes.client,
    )  # fmt: skip


@when("the environment round runs for retail, asking for the nearest variant outside the band")
def round_runs_nearest(ctx: Ctx) -> None:
    ctx.round = improve_environment(
        ctx.settings(), REGISTRY, department="retail", run_id=RUN,
        searcher=ctx.searcher,  # type: ignore[attr-defined]
        arms=("abmcts",), budget=SearchBudget(rollouts=8, designs=4, k=2), tasks=("1",),
        client=ctx.fakes.client, nearest_outside_band=True,
    )  # fmt: skip


@then("its search was not asked for the nearest variant outside the band")
def not_asked_nearest(ctx: Ctx) -> None:
    request: SearchRequest = ctx.requests[-1]  # type: ignore[attr-defined]
    assert not request.nearest_outside_band
    assert "nearest_outside_band" not in request.model_dump(mode="json")


@then("its search was asked for the nearest variant outside the band")
def asked_nearest(ctx: Ctx) -> None:
    request: SearchRequest = ctx.requests[-1]  # type: ignore[attr-defined]
    assert request.nearest_outside_band


@then("both variants are registered with their parents")
def registered_with_parents(ctx: Ctx) -> None:
    registrations = {
        e.payload.artefact_id: e.payload.parents
        for e in ctx.loaded().log
        if isinstance(e.payload, ArtefactRegistered) and e.payload.kind == "environment"
    }
    assert set(registrations) == {variant_id(FIRST), variant_id(SECOND)}
    proposed = {
        e.payload.candidate: e.payload.parent
        for e in ctx.loaded().log
        if isinstance(e.payload, EnvironmentProposed)
    }
    assert proposed == {variant_id(FIRST): None, variant_id(SECOND): variant_id(FIRST)}


@then(parsers.parse("the run holds {n:d} episodes on those variants, each naming its variant"))
def episodes_name_variants(ctx: Ctx, n: int) -> None:
    started = [e.payload for e in ctx.loaded().log if isinstance(e.payload, EpisodeStarted)]
    on_variants = [s for s in started if s.environment is not None]
    assert len(on_variants) == n
    assert {s.environment for s in on_variants} == {variant_id(FIRST), variant_id(SECOND)}


@then(parsers.parse("the round is recorded with {n:d} rollouts spent and its tree"))
def round_recorded(ctx: Ctx, n: int) -> None:
    log = ctx.loaded().log
    (searched,) = [e.payload for e in log if isinstance(e.payload, EnvironmentSearched)]
    assert searched.rollouts == n
    assert searched.checks == 2
    scores = [e.payload for e in log if isinstance(e.payload, EnvironmentScored)]
    assert {s.candidate: s.rollouts for s in scores} == {
        variant_id(FIRST): 2,
        variant_id(SECOND): 2,
    }


# --- B027.12 ---------------------------------------------------------------------------------


@given(parsers.parse('retail\'s adopted curriculum holds a variant of task "{task}"'))
def adopted(ctx: Ctx, task: str) -> None:
    settings = ctx.settings()
    found = variant(task, "adopted")
    ctx.variant = found
    store = ensure_run(settings, RUN)
    ledger = Ledger()
    ledger.check(CheckEntry(tag="abmcts", variant=variant_id(found), solvable=True))
    result = SearchResult(
        arms=(
            ArmResult(
                arm="abmcts",
                proposals=(Proposal(variant=found, parent=None, operator="write"),),
                curriculum=(variant_id(found),),
                designs=1,
            ),
        )
    )
    record_search(settings, RUN, "r1", 0, result, ledger, (), "replay", "retail")
    adopt(settings, RUN, "retail", (variant_id(found),), PERSON, "in band")
    assert store.read()


@when("a context round asks for its task lists")
def context_lists(ctx: Ctx) -> None:
    job_api(ctx, "ava")
    response = api(ctx).get("/jobs/tasks", headers={"authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200, response.text
    ctx.tasks = TaskList.model_validate(response.json())


@then("no train or validation item names a variant")
def no_variant(ctx: Ctx) -> None:
    """Design note 102: a curriculum reaches a round only when its caller passes it."""
    assert ctx.tasks is not None
    assert ctx.tasks.train
    assert ctx.tasks.validation
    assert all(t.variant is None for t in (*ctx.tasks.train, *ctx.tasks.validation))
