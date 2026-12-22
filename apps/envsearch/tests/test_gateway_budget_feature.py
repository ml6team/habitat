"""Step definitions for features/gateway_budget.feature (design note 103). Offline.

The search runs as control starts it (`python -m habitat_envsearch search`, through `main`), with
EnvHarness's real designer agent behind Habitat's adapter. The search's job API is scripted
over httpx's mock transport, through the search's real job client: it admits or refuses
designer calls as scripted, finds every variant solvable, and passes every base rollout and
half of each variant's. In the first scenario the designer's model is EnvHarness's scripted
client; in the second it is the production client on an endpoint as control resolves it for a
paced backend (note 069: the libraries retry nothing), served by a model server on this machine
that records every request, so a retry by any library would show.
"""

import io
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from envharness.infra.llm import ChatResponse, LLMClient, Message, ScriptedClient, ToolCall
from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint
from habitat_core.learning import (
    AdmitRequest,
    JobRequest,
    SearchResult,
    VariantCheck,
    VariantVerdict,
)
from habitat_core.pacing import Backoff
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_envsearch import __main__ as search_main
from habitat_envsearch.shell.jobs import JobsEvaluator

from .model_server import BudgetServer, serving
from .test_search_feature import judged_job, request

scenarios("gateway_budget.feature")

# LiteLLM 1.82's service logger asks for an event loop outside one on its first real call; here
# it only stands between the client and the model server.
pytestmark = pytest.mark.filterwarnings("ignore:There is no current event loop:DeprecationWarning")

ORDINALS = {"first": 1, "second": 2}


@dataclass
class ScriptedJobs:
    """Control's job API as the search sees it: admission requests are kept, and refused from
    `refuse_from` on; every variant is solvable; base rollouts pass, variants' pass on seeds 0
    and 1 of 4."""

    refuse_from: int | None = None
    admissions: list[AdmitRequest] = field(default_factory=lambda: list[AdmitRequest]())
    checks: list[VariantCheck] = field(default_factory=lambda: list[VariantCheck]())
    episodes: list[JobRequest] = field(default_factory=lambda: list[JobRequest]())

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/jobs/admit":
            self.admissions.append(AdmitRequest.model_validate_json(request.content))
            if self.refuse_from is not None and len(self.admissions) >= self.refuse_from:
                return httpx.Response(
                    409, json={"cause": "meter", "text": "the run's meter refuses the call"}
                )
            return httpx.Response(200, json={"admitted": True})
        if request.url.path == "/jobs/variants/check":
            self.checks.append(VariantCheck.model_validate_json(request.content))
            verdict = VariantVerdict(solvable=True, outcome="pass")
            return httpx.Response(200, json=verdict.model_dump(mode="json"))
        body = JobRequest.model_validate_json(request.content)
        self.episodes.append(body)
        passed = body.variant is None or body.seed < 2
        found = judged_job(body.task_id, passed, 1.0, 1.0, "")
        return httpx.Response(200, json=found.model_dump(mode="json"))


@dataclass
class Ctx:
    jobs: ScriptedJobs = field(default_factory=ScriptedJobs)
    server: BudgetServer | None = None
    scripted: bool = False
    answered: int = 0
    code: int | None = None
    stdout: str = ""

    def respond(self, messages: list[Message], tools: list[dict[str, Any]] | None) -> ChatResponse:
        """The designer's stand-in model: a candidate through the first tool it is offered."""
        self.answered += 1
        name = str(tools[0]["function"]["name"]) if tools else ""
        arguments = {
            "rationale": f"call {self.answered}",
            "rules_code": f"class _Rules(Rules):\n    # call {self.answered}\n    pass\n",
            "decision": "refine",
        }
        calls = [ToolCall(id=f"t{self.answered}", name=name, arguments=arguments)] if name else []
        return ChatResponse(content="", tool_calls=calls)


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    with serving(BudgetServer()) as server:
        yield Ctx(server=server)


def endpoint(url: str) -> ModelEndpoint:
    """The designer's endpoint as control resolves it on a paced backend (notes 069 and 103)."""
    return ModelEndpoint(
        role="design.envsearch",
        model="openai/scripted",
        base_url=url,
        api_key="scripted-key",
        params={"num_retries": 0},
        governed=True,
        retry=Backoff(),
    )


def result(ctx: Ctx) -> SearchResult:
    return SearchResult.model_validate_json(ctx.stdout.strip().splitlines()[-1])


@given(
    parsers.parse(
        'a scripted job API that refuses designer calls with 409 "{cause}" from the {n:d}nd on'
    )
)
def refuses_from(ctx: Ctx, cause: str, n: int) -> None:
    assert cause == "meter"
    ctx.jobs = ScriptedJobs(refuse_from=n)
    ctx.scripted = True


@given(
    parsers.parse(
        "a designer's model whose {nth} call the gateway answers 429 with the budget marker"
    )
)
def budget_spent_at(ctx: Ctx, nth: str) -> None:
    assert ORDINALS[nth] == 1, "the model server answers every call 429 with the budget marker"


def run(
    ctx: Ctx,
    designs: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert ctx.server is not None
    found = request(("designer",), 8, designs).model_copy(
        update={"designer": endpoint(ctx.server.url)}
    )

    def evaluator(
        url: str, token: str, *, department: str, context: AgentContext, verdict: Any
    ) -> JobsEvaluator:
        transport = httpx.MockTransport(ctx.jobs.handle)
        return JobsEvaluator(
            url,
            token,
            department=department,
            context=context,
            verdict=verdict,
            client=httpx.Client(base_url=url, transport=transport),
        )

    def scripted(_: ModelEndpoint) -> LLMClient:
        return ScriptedClient(responder=ctx.respond)

    monkeypatch.setattr(search_main, "JobsEvaluator", evaluator)
    if ctx.scripted:
        monkeypatch.setattr(search_main, "model_client", scripted)
    monkeypatch.setenv("HABITAT_JOBS_TOKEN", "t")
    monkeypatch.setattr(sys, "stdin", io.StringIO(found.model_dump_json()))
    ctx.code = search_main.main(["habitat_envsearch", "search"])
    ctx.stdout = capsys.readouterr().out


@when(parsers.parse("an environment search runs with {designs:d} designs per target"))
def search_runs_with(
    ctx: Ctx, designs: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(ctx, designs, monkeypatch, capsys)


@when("an environment search runs")
def search_runs(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(ctx, 4, monkeypatch, capsys)


@then(parsers.parse("the designer's model answered {n:d} call"))
def answered(ctx: Ctx, n: int) -> None:
    assert ctx.answered == n
    assert len(ctx.jobs.admissions) == n + 1, "the refused call was asked for, never made"


@then(parsers.parse('the search\'s result says it stopped for "{cause}"'))
def stopped_for(ctx: Ctx, cause: str) -> None:
    assert ctx.code == 0
    assert result(ctx).stopped == cause


@then("the call was not retried")
def not_retried(ctx: Ctx) -> None:
    assert ctx.server is not None
    assert len(ctx.server.requests) == 1


@then("no rollout was scored for it")
def no_rollout(ctx: Ctx) -> None:
    assert ctx.jobs.checks == []
    assert ctx.jobs.episodes, "the baseline ran"
    assert all(e.variant is None for e in ctx.jobs.episodes), "only the baseline's rollouts"
    assert all(arm.proposals == () for arm in result(ctx).arms)
