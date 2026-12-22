"""Step definitions for features/langfuse.feature (design note 080). Offline: a fake Langfuse
behind `httpx.MockTransport` answers the public API as spike 01 saw it; one scenario runs
against the stack's Langfuse when it is up."""

import json
import os
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from habitat_core.judging import (
    JudgeAnswers,
    JudgeBatch,
    JudgeRubrics,
    JudgeView,
    LangfuseTarget,
    Rubric,
    judge_template,
    rubric_digest,
    view_text,
)
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_evalsync.core.langfuse import evaluator_name, trace_id
from habitat_evalsync.shell.langfuse import LangfuseClient, SealedRefusedError, judge, pull, push

scenarios("langfuse.feature")

COMPLETION = Rubric(
    version=0,
    name="completion",
    title="Task completion",
    judge="judge.completion",
    criteria=("The request was handled end to end.",),
)
QUALITY = COMPLETION.model_copy(
    update={"name": "quality", "title": "Work quality", "judge": "judge.quality"}
)
RUBRICS = JudgeRubrics(rubrics=(COMPLETION, QUALITY))
KEYS = {"judge.completion": "hab-judge-completion", "judge.quality": "hab-judge-quality"}


def view(episode: str, split: str = "train") -> JudgeView:
    return JudgeView(
        episode_id=episode,
        agent="ava",
        department="retail",
        task_id="3",
        split=split,  # type: ignore[arg-type]
        policy="Refunds go to the original payment method.",
        conversation=("Customer: Cancel #W1.", "Agent: Done."),
        termination="customer_stop",
    )


@dataclass
class FakeLangfuse:
    """The public API as spike 01 saw it, with scores the test scripts."""

    connections: dict[str, dict[str, Any]] = field(default_factory=dict[str, dict[str, Any]])
    evaluators: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    rules: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    spans: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    scores: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    calls: list[str] = field(default_factory=list[str])
    created: list[str] = field(default_factory=list[str])

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(f"{request.method} {path}")
        assert request.headers["authorization"].startswith("Basic ")
        body: Any = json.loads(request.content) if request.content else None
        if path == "/api/public/llm-connections" and request.method == "PUT":
            self.connections[body["provider"]] = body
            return httpx.Response(200, json={k: body[k] for k in ("provider", "adapter")})
        if path == "/api/public/v2/evaluators":
            if request.method == "GET":
                return httpx.Response(
                    200, json={"data": self.evaluators, "meta": {"totalPages": 1}}
                )
            found = {**body, "id": f"ev-{len(self.evaluators)}"}
            self.evaluators.append(found)
            self.created.append(body["name"])
            return httpx.Response(200, json=found)
        if path == "/api/public/v2/evaluation-rules":
            if request.method == "GET":
                return httpx.Response(200, json={"data": self.rules, "meta": {}})
            found = {**body, "id": f"rule-{len(self.rules)}"}
            self.rules.append(found)
            self.created.append(body["name"])
            return httpx.Response(200, json=found)
        if path == "/api/public/otel/v1/traces":
            self.spans.extend(
                span
                for resource in body["resourceSpans"]
                for scope in resource["scopeSpans"]
                for span in scope["spans"]
            )
            return httpx.Response(200, json={})
        if path == "/api/public/v3/scores":
            name = request.url.params.get("name")
            data = [s for s in self.scores if name is None or s["name"] == name]
            return httpx.Response(200, json={"data": data, "meta": {"limit": 100}})
        return httpx.Response(404, json={"message": "not found"})

    def score(self, episode: str, rubric: Rubric, value: object, comment: str = "") -> None:
        # The shape Langfuse 4.48 returned against the stack (9 Oct 2026): the subject names
        # the observation and its trace.
        self.scores.append(
            {
                "name": evaluator_name(rubric),
                "value": value,
                "comment": comment,
                "source": "EVAL",
                "dataType": "NUMERIC",
                "subject": {"kind": "observation", "id": "o1", "traceId": trace_id(episode)},
            }
        )


class Ctx:
    def __init__(self) -> None:
        self.langfuse = FakeLangfuse()
        self.batch = JudgeBatch(rubrics=RUBRICS, views=())
        self.wait = 0.0
        self.answers: JudgeAnswers | None = None
        self.error: Exception | None = None
        self.pushed: Any = None
        self.extra: Any = None

    def target(self) -> LangfuseTarget:
        return LangfuseTarget(
            url="http://langfuse.invalid",
            public_key="pk-lf-test",
            secret_key="sk-lf-test",
            judge_keys=KEYS,
            wait_seconds=self.wait,
            poll_seconds=0.01,
        )

    def client(self) -> LangfuseClient:
        transport = httpx.MockTransport(self.langfuse.handle)
        return LangfuseClient(self.target(), httpx.Client(transport=transport))

    def request(self, *views: JudgeView) -> JudgeBatch:
        return JudgeBatch(rubrics=RUBRICS, views=views, langfuse=self.target())


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def score_of(ctx: Ctx, episode: str, rubric: str) -> Any:
    assert ctx.answers is not None
    return next(s for s in ctx.answers.of(episode) if s.rubric == rubric)


# --- Given ---------------------------------------------------------------------------------


@given("a Langfuse that answers every call")
def answers_every_call(ctx: Ctx) -> None:
    pass


@given("a Langfuse that never scores")
def never_scores(ctx: Ctx) -> None:
    pass


@given("a Langfuse with no evaluators")
def no_evaluators(ctx: Ctx) -> None:
    pass


@given(parsers.parse('a judge request for train episode "{a}" and sealed episode "{b}"'))
def with_sealed(ctx: Ctx, a: str, b: str) -> None:
    ctx.batch = ctx.request(view(a), view(b, split="test"))


@given(parsers.re(r'a judge request for train episode "(?P<episode>\w+)"$'))
def one_episode(ctx: Ctx, episode: str) -> None:
    ctx.batch = ctx.request(view(episode))


@given(
    parsers.parse('a judge request for train episode "{episode}" with a wait of {wait:d} seconds')
)
def one_episode_waiting(ctx: Ctx, episode: str, wait: int) -> None:
    ctx.wait = float(wait)
    ctx.batch = ctx.request(view(episode))


@given(parsers.parse('a judge request for train episodes "{a}" and "{b}"'))
def two_episodes(ctx: Ctx, a: str, b: str) -> None:
    ctx.batch = ctx.request(view(a), view(b))


@given(
    parsers.parse(
        'a Langfuse whose completion score for episode "{episode}" is {completion:g} and whose '
        "quality score is {quality:g}"
    )
)
def scored(ctx: Ctx, episode: str, completion: float, quality: float) -> None:
    ctx.langfuse.score(episode, COMPLETION, completion)
    ctx.langfuse.score(episode, QUALITY, quality)


@given("a Langfuse that already holds the evaluators and rules of the current rubrics")
def already_pushed(ctx: Ctx) -> None:
    push(ctx.request(), ctx.client())
    ctx.langfuse.created.clear()


@given(
    parsers.parse(
        'a Langfuse with completion scores for episodes "{a}" and "{b}", a score for an unknown '
        "trace and a score of another evaluator"
    )
)
def mixed_scores(ctx: Ctx, a: str, b: str) -> None:
    ctx.langfuse.score(a, COMPLETION, 0.25, "comment for a")
    ctx.langfuse.score(b, COMPLETION, 0.75, "comment for b")
    ctx.langfuse.score("unknown", COMPLETION, 1.0, "unknown trace")
    ctx.langfuse.scores.append(
        {
            "name": "tone",
            "value": 0.0,
            "comment": "other",
            "subject": {"kind": "observation", "id": "o2", "traceId": trace_id(a)},
        }
    )


# --- When ----------------------------------------------------------------------------------


@when("evalsync judges the request")
def judges(ctx: Ctx) -> None:
    try:
        ctx.answers = judge(ctx.batch, ctx.client())
    except SealedRefusedError as error:
        ctx.error = error


@when("evalsync pulls the scores")
def pulls(ctx: Ctx) -> None:
    ctx.answers = pull(ctx.batch, ctx.client())


@when("evalsync pushes the completion and quality rubrics")
def pushes(ctx: Ctx) -> None:
    ctx.pushed = push(ctx.request(), ctx.client())


# --- Then ----------------------------------------------------------------------------------


@then("it is refused naming the sealed episode")
def refused(ctx: Ctx) -> None:
    assert ctx.error is not None
    assert "e2" in str(ctx.error)


@then("no call reached Langfuse")
def no_call(ctx: Ctx) -> None:
    assert ctx.langfuse.calls == []


@then(
    parsers.re(
        r'episode "(?P<episode>\w+)" is unscored on (?P<rubric>completion|quality) with a reason '
        r'mentioning "(?P<text>[^"]+)"'
    )
)
def unscored_on(ctx: Ctx, episode: str, rubric: str, text: str) -> None:
    found = score_of(ctx, episode, rubric)
    assert found.score is None
    assert text in found.reason


@then(parsers.parse('episode "{episode}" has {rubric} {value:g}'))
def has_score(ctx: Ctx, episode: str, rubric: str, value: float) -> None:
    found = score_of(ctx, episode, rubric)
    assert found.score == value
    assert found.host == "langfuse"


@then(
    parsers.parse(
        'episode "{episode}" is unscored on both rubrics with a reason mentioning "{text}"'
    )
)
def unscored_both(ctx: Ctx, episode: str, text: str) -> None:
    for rubric in ("completion", "quality"):
        found = score_of(ctx, episode, rubric)
        assert found.score is None
        assert text in found.reason


@then(
    "there is one LLM connection per judge role, each pointing at the gateway with its role as "
    "its only model"
)
def connections(ctx: Ctx) -> None:
    found = ctx.langfuse.connections
    assert sorted(found) == ["habitat-judge.completion", "habitat-judge.quality"]
    for role in ("judge.completion", "judge.quality"):
        body = found[f"habitat-{role}"]
        assert body["adapter"] == "openai"
        assert body["baseURL"] == "http://agentgateway:4000/v1"
        assert body["customModels"] == [role]
        assert body["withDefaultModels"] is False
        assert body["secretKey"] == KEYS[role]


@then(
    "there is one evaluator per rubric named with its digest, whose prompt is Habitat's judge "
    "prompt"
)
def evaluators(ctx: Ctx) -> None:
    found = {e["name"]: e for e in ctx.langfuse.evaluators}
    for rubric in (COMPLETION, QUALITY):
        name = f"habitat-{rubric.name}-{rubric_digest(rubric).removeprefix('sha256:')[:12]}"
        evaluator = found[name]
        assert evaluator["prompt"] == judge_template(rubric)
        assert evaluator["type"] == "llm_as_judge"
        assert evaluator["modelConfig"] == {
            "provider": f"habitat-{rubric.judge}",
            "model": rubric.judge,
        }
        assert evaluator["outputDefinition"]["dataType"] == "NUMERIC"
        assert (
            evaluator["outputDefinition"]["minValue"],
            evaluator["outputDefinition"]["maxValue"],
        ) == (0, 1)
    assert len(found) == 2


@then(
    parsers.parse(
        'there is one rule per rubric that matches only observations named "{name}" of kind '
        '"{kind}"'
    )
)
def rules(ctx: Ctx, name: str, kind: str) -> None:
    assert len(ctx.langfuse.rules) == 2
    ids = {e["id"] for e in ctx.langfuse.evaluators}
    for rule in ctx.langfuse.rules:
        filters = {(f["column"], f.get("key")): f for f in rule["filter"]}
        assert filters[("name", None)]["value"] == [name]
        assert filters[("metadata", "attributes.habitat.kind")]["value"] == kind
        assert rule["sampling"] == 1
        assert {a["evaluatorId"] for a in rule["evaluatorAssignments"]} <= ids


@then("no evaluator or rule was created")
def none_created(ctx: Ctx) -> None:
    assert ctx.langfuse.created == []
    assert ctx.pushed.created == ()
    assert len(ctx.pushed.reused) == 4


def attributes(span: dict[str, Any]) -> dict[str, Any]:
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


@then(
    parsers.parse('one span was sent for "{episode}" with a trace id derived from the episode id')
)
def one_span(ctx: Ctx, episode: str) -> None:
    (span,) = ctx.langfuse.spans
    assert span["traceId"] == trace_id(episode)
    assert span["name"] == "habitat.episode"
    assert trace_id(episode) == trace_id(episode)
    assert trace_id(episode) != trace_id(episode + "x")


@then(
    "its input is the episode's view and its attributes name the episode, agent, department, "
    "task and split"
)
def span_input(ctx: Ctx) -> None:
    (span,) = ctx.langfuse.spans
    found = attributes(span)
    assert found["langfuse.observation.input"] == view_text(view("e1"))
    assert (found["habitat.kind"], found["habitat.episode"], found["habitat.agent"]) == (
        "episode",
        "e1",
        "ava",
    )
    assert (found["habitat.department"], found["habitat.task"], found["habitat.split"]) == (
        "retail",
        "3",
        "train",
    )


@then("nothing of the grade was sent")
def no_grade(ctx: Ctx) -> None:
    sent = json.dumps(ctx.langfuse.spans).lower()
    for word in ("outcome", "gold", "verdict", "passed"):
        assert word not in sent


@then(
    'episode "e1" and "e2" each have their own completion score with the evaluator\'s comment as '
    "feedback"
)
def joined(ctx: Ctx) -> None:
    first, second = score_of(ctx, "e1", "completion"), score_of(ctx, "e2", "completion")
    assert (first.score, first.feedback) == (0.25, "comment for a")
    assert (second.score, second.feedback) == (0.75, "comment for b")
    assert first.rubric_digest == rubric_digest(COMPLETION)


@then("no other score was used")
def no_other(ctx: Ctx) -> None:
    for episode in ("e1", "e2"):
        quality = score_of(ctx, episode, "quality")
        assert quality.score is None


# --- Against the stack's Langfuse (docker) -------------------------------------------------


def stack_target() -> LangfuseTarget | None:
    public, secret = os.environ.get("LANGFUSE_PUBLIC_KEY"), os.environ.get("LANGFUSE_SECRET_KEY")
    url = os.environ.get("LANGFUSE_URL", "http://localhost:3100")
    if not public or not secret:
        return None
    try:
        httpx.get(f"{url}/api/public/health", timeout=3).raise_for_status()
    except httpx.HTTPError:
        return None
    return LangfuseTarget(url=url, public_key=public, secret_key=secret, judge_keys=KEYS)


@given("the stack's Langfuse is up with the project's keys")
def stack_up(ctx: Ctx) -> None:
    found = stack_target()
    if found is None:
        pytest.skip("Langfuse is not up: docker compose --profile observability up, with keys")
    ctx.extra = found


@when("evalsync pushes the rubrics and sends one episode")
def stack_push(ctx: Ctx) -> None:
    target: LangfuseTarget = ctx.extra.model_copy(update={"wait_seconds": 0})
    client = LangfuseClient(target)
    ctx.pushed = push(JudgeBatch(rubrics=RUBRICS, views=(), langfuse=target), client)
    ctx.answers = judge(
        JudgeBatch(rubrics=RUBRICS, views=(view("e-docker"),), langfuse=target), client
    )


@then("Langfuse lists the evaluators and the episode's observation")
def stack_lists(ctx: Ctx) -> None:
    target: LangfuseTarget = ctx.extra
    client = LangfuseClient(target)
    names = {str(e["name"]) for e in client.evaluators()}
    assert {evaluator_name(COMPLETION), evaluator_name(QUALITY)} <= names
    rules = {str(r["name"]) for r in client.rules()}
    assert len(rules & {f"{n} on episodes" for n in names}) >= 2
    assert ctx.answers is not None
    # The episode's span is in Langfuse as one SPAN observation on the derived trace.
    found = httpx.get(
        f"{target.url}/api/public/v2/observations",
        params={"traceId": trace_id("e-docker"), "fields": "core", "limit": "5"},
        auth=(target.public_key, target.secret_key),
        timeout=10,
    ).json()["data"]
    assert [o["type"] for o in found] == ["SPAN"]
