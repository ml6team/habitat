"""Step definitions for features/context_v2.feature (design note 107 §6, §7). Offline: the
real job API over FastAPI's test client, fake env, rollout and grader, scripted learners and a
scripted digest drafter; no model is called."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.context import AgentContext, Lesson, PlaybookItem
from habitat_core.digest import PolicyDigest, PolicyRule, policy_digest_of
from habitat_core.events import (
    Actor,
    ArtefactPromoted,
    CandidateProposed,
    EpisodeCompleted,
    EpisodeReviewed,
    EpisodeStarted,
    Layer,
    TaskQueued,
)
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.learning import (
    ContextRequest,
    ContextResult,
    DigestDraft,
    DigestRequest,
    ProposedContext,
)
from habitat_core.traces import meter_tag_of
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.artefacts import get_context
from habitat_control.shell.compose import ComposeRefusedError, compose_context, draft_digest
from habitat_control.shell.contexts import operator
from habitat_control.shell.gate import reward_policy
from habitat_control.shell.improve import record_round
from habitat_control.shell.jobs import Ledger, create_jobs_app
from habitat_control.shell.runner import (
    artefact_store,
    ensure_run,
    manifest,
    store_context,
    store_profile,
)

from .fake_services import DEFAULTS, HARNESS, REGISTRY, FakeServices, copy_reference, settings_for

scenarios("context_v2.feature")

RUN = "commerce-demo"
TOKEN = "round-token"
ROUND = "context-r1"
HEADERS = {"authorization": f"Bearer {TOKEN}"}
PERSON = Actor(kind="human", id="operator")
SYSTEM = Actor(kind="system", id="engine")
RETAIL_PROCESSES = (
    {"label": "cancel_order", "description": "Cancel a pending order."},
    {"label": "return_items", "description": "Return delivered items."},
)


def a_digest(policy: str = "Be kind.", clause: str = "policy.1") -> PolicyDigest:
    return PolicyDigest(
        policy=policy_digest_of(policy),
        rules=(
            PolicyRule(
                id="R1", kind="action", text="Be kind to every customer.", clauses=(clause,)
            ),
        ),
    )


def an_item(
    item_id: str, episode: str, *, source: str = "reflection", text: str = ""
) -> PlaybookItem:
    return PlaybookItem.model_validate(
        {
            "id": item_id,
            "type": "pitfall",
            "scope": {"department": "retail"},
            "text": text or f"Look the order up before cancelling ({item_id}).",
            "source": source,
            "episodes": [episode],
        }
    )


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.start = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)
        self.client: TestClient | None = None
        self.ledger = Ledger()
        self.response: Any = None
        self.sessions_before = 0
        self.names: dict[str, str] = {}
        self.result: ContextResult | None = None
        self.proposed: list[str] = []
        self.requests: list[ContextRequest] = []
        self.digest_file: Path | None = None
        self.refused: str | None = None
        self.composed: str | None = None
        self.drafts: list[DigestRequest] = []
        self.draft_path = tmp / "retail-digest.json"
        self.events_before = 0

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def api(self) -> TestClient:
        settings = self.settings()
        app = create_jobs_app(
            settings, REGISTRY, run_id=RUN, agent=manifest(settings, "ava"), token=TOKEN,
            reward=reward_policy(settings), ledger=self.ledger, client=self.fakes.client,
            round_id=ROUND, start=self.start,
            offered_tools=frozenset({"cancel_pending_order"}),
        )  # fmt: skip
        self.client = TestClient(app)
        return self.client

    def ask(self, task: str, context: AgentContext) -> Any:
        client = self.client or self.api()
        self.sessions_before = len(self.fakes.sessions)
        body = {"department": "retail", "task_id": task, "context": context.model_dump(mode="json")}
        self.response = client.post("/jobs/episodes", json=body, headers=HEADERS)
        return self.response

    def log(self) -> list[Any]:
        return list(ensure_run(self.settings(), RUN).read())


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


# --- B107.2 and B107.3: what the job API refuses ----------------------------------------------


@given("a context round whose starting context has a retail digest")
def start_with_digest(ctx: Ctx) -> None:
    ctx.start = ctx.start.model_copy(update={"digests": {"retail": a_digest()}})


@given(parsers.parse('a context round whose starting context has the lesson "{text}"'))
def start_with_lesson(ctx: Ctx, text: str) -> None:
    ctx.start = ctx.start.model_copy(update={"lessons": (Lesson(text=text, cites=("ep-0",)),)})


@given(parsers.parse('a context round whose starting context has the person\'s item "{item_id}"'))
def start_with_person_item(ctx: Ctx, item_id: str) -> None:
    ctx.start = ctx.start.model_copy(
        update={"playbook": (an_item(item_id, "ep-0", source="person"),)}
    )


@when("its learner asks for an episode with a context whose digest differs")
def ask_other_digest(ctx: Ctx) -> None:
    other = a_digest().model_copy(
        update={
            "rules": (
                PolicyRule(id="R1", kind="limit", text="Refund at most 10.", clauses=("policy.1",)),
            )
        }
    )
    ctx.ask("1", ctx.start.model_copy(update={"digests": {"retail": other}}))


@when("its learner asks for an episode with a context without lessons")
def ask_without_lessons(ctx: Ctx) -> None:
    ctx.ask("1", ctx.start.model_copy(update={"lessons": ()}))


@when(
    parsers.parse(
        'its learner asks for an episode with a context whose "{item_id}" has another text'
    )
)
def ask_rewritten_item(ctx: Ctx, item_id: str) -> None:
    rewritten = an_item(item_id, "ep-0", source="person", text="Another text entirely.")
    ctx.ask("1", ctx.start.model_copy(update={"playbook": (rewritten,)}))


@then(parsers.parse('control answers 422 naming "{name}"'))
def answers_422(ctx: Ctx, name: str) -> None:
    assert ctx.response.status_code == 422, ctx.response.text
    assert ctx.names.get(name, name) in ctx.response.text


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert len(ctx.fakes.sessions) == ctx.sessions_before


@given(
    parsers.parse(
        'a context round that has played the train episode "{train}" and the validation episode '
        '"{validation}"'
    )
)
def played_both(ctx: Ctx, train: str, validation: str) -> None:
    played_train(ctx, train)
    answer = ctx.ask("7", ctx.start)
    assert answer.status_code == 200, answer.text
    assert answer.json()["split"] == "validation"
    ctx.names[validation] = answer.json()["episode_id"]


@given(parsers.parse('a context round that has played the train episode "{train}"'))
def played_train(ctx: Ctx, train: str) -> None:
    answer = ctx.ask("1", ctx.start)
    assert answer.status_code == 200, answer.text
    assert answer.json()["split"] == "train"
    ctx.names[train] = answer.json()["episode_id"]


@when(parsers.parse('its learner asks for an episode with a context whose new item cites "{name}"'))
def ask_new_item(ctx: Ctx, name: str) -> None:
    ctx.ask("2", ctx.start.model_copy(update={"playbook": (an_item("p1", ctx.names[name]),)}))


@then("control serves the episode")
def served(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text


@given(parsers.parse('a context round for an agent of the department "{department}"'))
def round_for(ctx: Ctx, department: str) -> None:
    assert department in manifest(ctx.settings(), "ava").badges


@when(parsers.parse('its learner asks for an episode with a context whose guide names "{tool}"'))
def ask_guide(ctx: Ctx, tool: str) -> None:
    ctx.ask("1", ctx.start.model_copy(update={"tool_guides": {tool: "Book with care."}}))


# --- B107.17: recording a round --------------------------------------------------------------


@given("a context round whose starting context has a retail digest and a lesson")
def start_with_both(ctx: Ctx) -> None:
    ctx.start = ctx.start.model_copy(
        update={
            "digests": {"retail": a_digest()},
            "lessons": (Lesson(text="Quote ids with their #.", cites=("ep-0",)),),
        }
    )
    store_context(ctx.settings(), ensure_run(ctx.settings(), RUN), ctx.start)


@given("a learner that returns a candidate with a playbook item and a tool guide")
def learner_returns(ctx: Ctx) -> None:
    item = an_item("p1", "ep-7")
    ctx.result = ContextResult(
        candidates=(
            ProposedContext(instructions=dict(DEFAULTS), parents=(), playbook=(), tool_guides={}),
            ProposedContext(
                instructions=dict(DEFAULTS),
                parents=(0,),
                playbook=(item,),
                tool_guides={"cancel_pending_order": "Look the order up first."},
            ),
        ),
        best=1,
        episodes=0,
    )


@when("control records the round")
def records(ctx: Ctx) -> None:
    assert ctx.result is not None
    found = record_round(ctx.settings(), RUN, "ava", ctx.start, ctx.result, ROUND, Ledger())
    ctx.proposed = list(found.proposed)


@then("the candidate's context holds the starting digest and lesson, the item and the guide")
def candidate_holds(ctx: Ctx) -> None:
    (candidate,) = ctx.proposed
    found = get_context(artefact_store(ctx.settings()), candidate)
    assert found.digests == ctx.start.digests
    assert found.lessons == ctx.start.lessons
    assert [i.id for i in found.playbook] == ["p1"]
    assert found.tool_guides == {"cancel_pending_order": "Look the order up first."}


@then("nothing is promoted")
def nothing_promoted(ctx: Ctx) -> None:
    promoted = [e for e in ctx.log() if isinstance(e.payload, ArtefactPromoted)]
    assert all(e.payload.reason == "seed" for e in promoted)


# --- B107.15: both callers search every module that runs ---------------------------------------


@given("a comparison spec over the prompt layer for an agent whose department has processes")
def comparison_spec(ctx: Ctx) -> None:
    ctx.fakes.processes = {"retail": RETAIL_PROCESSES}


@when("its context round is started")
def round_started(ctx: Ctx) -> None:
    ctx.requests = start_lab_round(ctx) if ctx.names.get("lab") else start_comparison_round(ctx)


@given("a layers spec whose prompt step's agent has a department with processes")
def lab_spec(ctx: Ctx) -> None:
    ctx.fakes.processes = {"retail": RETAIL_PROCESSES}
    ctx.names["lab"] = "yes"


@then(
    parsers.parse(
        'the round\'s components are "{a}", "{b}", "{c}", "{d}" and "{e}"',
    )
)
def components_are(ctx: Ctx, a: str, b: str, c: str, d: str, e: str) -> None:
    (found,) = ctx.requests
    assert found.searched() == (a, b, c, d, e)
    assert {t.name for t in found.tools} == {"cancel_pending_order"}
    assert found.departments == ("retail",)
    assert "planner" in found.defaults


def _scripted(requests: list[ContextRequest]) -> Any:
    def learner(request: ContextRequest, token: str) -> ContextResult:
        requests.append(request)
        return ContextResult(
            candidates=(
                ProposedContext(instructions=dict(request.active.instructions), parents=()),
            ),
            best=0,
            episodes=0,
        )

    return learner


def start_comparison_round(ctx: Ctx) -> list[ContextRequest]:
    from habitat_control.shell.comparison import Learners, StackComparison, run_comparison

    from .test_comparison_feature import (
        StackComparisonCase,
        loaded_spec,
        write_calibration,
        write_spec,
    )

    case = StackComparisonCase(ctx.tmp / "stack")
    case.fakes.processes = ctx.fakes.processes
    case.measured(size=5, block=5)
    write_calibration(case.root, "comparison-check", block=5, cap=5, candidates=1)
    write_spec(
        case.root, "comparison-prompt", layers=("prompt",), block=5, cap=5,
        calibration="comparison-check",
    )  # fmt: skip
    requests: list[ContextRequest] = []

    def unused(round_id: str) -> Any:
        raise AssertionError(f"no harness round in this spec ({round_id})")

    loaded = loaded_spec(case.settings, "comparison-prompt")
    executor = StackComparison.open(
        case.settings, REGISTRY, loaded, 0, client=case.fakes.client,
        learners=Learners(context=lambda _: _scripted(requests), harness=unused),
    )  # fmt: skip
    result = run_comparison(case.settings, loaded, 0, executor)
    # B107.18: the report carries the baseline context's tokens per section.
    assert "## Context sections" in result.report
    assert "- baseline: instructions " in result.report
    return requests


def start_lab_round(ctx: Ctx) -> list[ContextRequest]:
    from .test_lab_rounds_feature import Ctx as LabCtx

    lab = LabCtx(ctx.tmp / "lab")
    lab.fakes.processes = ctx.fakes.processes
    lab.learners.context_mode = "seed"
    lab.run()
    return lab.learners.context_requests[:1]


# --- B107.19 and B107.20: a person's commands -------------------------------------------------


def _seed_run(ctx: Ctx) -> None:
    """The run with ava's active context (with a lesson) and profile (with a tool note), and a
    human's review of a train episode."""
    settings = ctx.settings()
    store = ensure_run(settings, RUN)
    context = ctx.start.model_copy(
        update={"lessons": (Lesson(text="Quote ids with their #.", cites=("ep-0",)),)}
    )
    context_artefact = store_context(settings, store, context)
    profile = HarnessProfile(
        agent="ava", harness=HARNESS,
        settings=HarnessSettings(
            tool_notes={ctx.names.get("tool", "cancel_pending_order"): "Pass the order id."}
        ),
    )  # fmt: skip
    profile_artefact = store_profile(settings, store, profile)
    now = store.read()[-1].at
    layers: tuple[tuple[Layer, str], ...] = (
        ("context", context_artefact),
        ("harness", profile_artefact),
    )
    for layer, artefact in layers:
        store.append(
            ArtefactPromoted(
                agent="ava", layer=layer, artefact=artefact, previous=None, gate=None, reason="seed"
            ),
            SYSTEM,
            now,
        )
    for payload in (
        TaskQueued(department="retail", task_id="1"),
        EpisodeStarted(
            agent="ava", department="retail", task_id="1", split="train", seed=0,
            episode_id="ep-train",
        ),
        EpisodeCompleted(
            agent="ava", department="retail", task_id="1", passed=False, reward_basis=("DB",),
            episode_id="ep-train",
        ),
    ):  # fmt: skip
        store.append(payload, SYSTEM, now)
    store.append(
        EpisodeReviewed(
            episode_id="ep-train", agent="ava", department="retail", task_id="1",
            verdict="rework", note=ctx.names.get("note", "Check the delivery date first."),
        ),
        PERSON,
        now,
    )  # fmt: skip
    ctx.events_before = len(store.read())


@given("a digest file for retail that leaves a clause uncovered")
def failing_digest(ctx: Ctx) -> None:
    ctx.digest_file = ctx.tmp / "digest.json"
    ctx.digest_file.write_text(a_digest(clause="policy.9").model_dump_json(), encoding="utf-8")


@given("a passing digest file for retail")
def passing_digest(ctx: Ctx) -> None:
    ctx.digest_file = ctx.tmp / "digest.json"
    ctx.digest_file.write_text(a_digest().model_dump_json(), encoding="utf-8")


@given(parsers.parse('a human\'s review of a train episode with the note "{note}"'))
def review(ctx: Ctx, note: str) -> None:
    ctx.names["note"] = note


@given(parsers.parse('an active profile with a tool note for "{tool}"'))
def profile_note(ctx: Ctx, tool: str) -> None:
    ctx.names["tool"] = tool  # the profile is written with the run, below


@given("an active context with a lesson")
def context_lesson(ctx: Ctx) -> None:
    """Written with the run, below."""


@when("a person runs habitat context compose with it")
def compose_failing(ctx: Ctx) -> None:
    _seed_run(ctx)
    assert ctx.digest_file is not None
    try:
        compose_context(
            ctx.settings(), REGISTRY, RUN, "ava", digests={"retail": ctx.digest_file},
            actor=operator({}), client=ctx.fakes.client,
        )  # fmt: skip
    except ComposeRefusedError as error:
        ctx.refused = str(error)


@then("it is refused naming the uncovered clause")
def refused_uncovered(ctx: Ctx) -> None:
    assert ctx.refused is not None
    assert "uncovered clause: policy.1" in ctx.refused


@then("nothing is registered")
def nothing_registered(ctx: Ctx) -> None:
    if ctx.events_before:
        assert len(ctx.log()) == ctx.events_before
    else:
        assert not (ctx.data / RUN / "events.jsonl").exists() or not [
            e for e in ctx.log() if isinstance(e.payload, CandidateProposed)
        ]


@when(
    "a person runs habitat context compose with the digest, seeds from reviews, guides from the "
    "profile and drops lessons"
)
def compose_all(ctx: Ctx) -> None:
    _seed_run(ctx)
    assert ctx.digest_file is not None
    ctx.composed = compose_context(
        ctx.settings(), REGISTRY, RUN, "ava", digests={"retail": ctx.digest_file},
        seed_reviews=True, guides_from_profile=True, drop_lessons=True, actor=operator({}),
        client=ctx.fakes.client,
    )  # fmt: skip


@then(parsers.parse('a context is proposed by a person with the improver "{improver}"'))
def proposed_by_person(ctx: Ctx, improver: str) -> None:
    found = [e for e in ctx.log() if isinstance(e.payload, CandidateProposed)]
    assert len(found) == 1
    assert found[0].payload.improver == improver
    assert found[0].actor.kind == "human"
    assert found[0].payload.candidate == ctx.composed


@then(
    parsers.parse(
        'it holds the digest, the person\'s item, the guide for "{tool}" and no lessons',
    )
)
def composed_holds(ctx: Ctx, tool: str) -> None:
    assert ctx.composed is not None
    found = get_context(artefact_store(ctx.settings()), ctx.composed)
    assert set(found.digests) == {"retail"}
    assert [(i.source, i.text, i.episodes) for i in found.playbook] == [
        ("person", "Check the delivery date first.", ("ep-train",))
    ]
    assert found.tool_guides == {tool: "Pass the order id."}
    assert found.lessons == ()


@given(parsers.parse("a scripted model that drafts a digest for {department}"))
def scripted_drafter(ctx: Ctx, department: str) -> None:
    ctx.names["department"] = department


@when(parsers.parse("a person runs habitat context digest draft for {department}"))
def run_draft(ctx: Ctx, department: str) -> None:
    def drafter(request: DigestRequest) -> DigestDraft:
        ctx.drafts.append(request)
        return DigestDraft(department=request.department, digest=a_digest(), text="{}")

    ctx.events_before = len(ctx.log()) if (ctx.data / RUN / "events.jsonl").exists() else 0
    draft_digest(
        ctx.settings(), REGISTRY, RUN, department, ctx.draft_path, drafter=drafter,
        client=ctx.fakes.client,
    )  # fmt: skip


@then("the draft is written to its file")
def draft_written(ctx: Ctx) -> None:
    written = json.loads(ctx.draft_path.read_text(encoding="utf-8"))
    assert PolicyDigest.model_validate(written) == a_digest()


@then(parsers.parse('its model call carries a meter tag ending in "{suffix}"'))
def tag_suffix(ctx: Ctx, suffix: str) -> None:
    (request,) = ctx.drafts
    tag = meter_tag_of(request.reflection)
    assert tag is not None
    assert tag.endswith(suffix)
    assert request.policy == ctx.fakes.policy
