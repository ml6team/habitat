"""Step definitions for features/meter_admission.feature (design note 103). Offline.

The learner runs as control starts it (`python -m habitat_learn`, through `main`), with the real
GEPA and `optimize_anything` engines. Its job API is scripted over httpx's mock transport,
through the real job client: an episode passes when its candidate holds the reflection's line,
as in round_stops, and `POST /jobs/admit` answers as scripted. The reflection model is the
production DSPy model on an endpoint as control resolves it for a paced backend (note 069: the
libraries retry nothing), served by a model server on this machine that records every request:
no model is called, and a retry by any library would show.
"""

import io
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import HarnessEnvelope
from habitat_core.harness import HarnessProfile, HarnessSettings, settings_text
from habitat_core.learning import (
    AdmitRequest,
    ContextRequest,
    ContextResult,
    HarnessRequest,
    HarnessResult,
    JobRequest,
    LearnTask,
    estimated_tokens,
)
from habitat_core.pacing import Backoff
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn import __main__ as learner_main
from habitat_learn.shell.jobs import JobClient

from .archives import ACTIVE, HARNESS, job
from .model_server import ModelServer, serving

scenarios("meter_admission.feature")

# LiteLLM 1.82's service logger asks for an event loop outside one on its first real call; here
# it only stands between the client and the model server.
pytestmark = pytest.mark.filterwarnings("ignore:There is no current event loop:DeprecationWarning")

GOOD = "version"
MAX_TOKENS = 2048
ORDINALS = {"first": 1, "second": 2, "third": 3}


@dataclass
class ScriptedJobs:
    """Control's job API as the learner sees it: episodes pass when their candidate holds the
    reflection's line; admission requests are kept, and refused from `refuse_from` on."""

    refuse_from: int | None = None
    admissions: list[AdmitRequest] = field(default_factory=lambda: list[AdmitRequest]())
    episodes: int = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/jobs/admit":
            self.admissions.append(AdmitRequest.model_validate_json(request.content))
            if self.refuse_from is not None and len(self.admissions) >= self.refuse_from:
                return httpx.Response(
                    409, json={"cause": "meter", "text": "the run's meter refuses the call"}
                )
            return httpx.Response(200, json={"admitted": True})
        body = JobRequest.model_validate_json(request.content)
        self.episodes += 1
        passed = GOOD in body.model_dump_json()
        found = job(body.task_id, "train", "pass" if passed else "fail")
        return httpx.Response(200, json=found.model_dump(mode="json"))


@dataclass
class Ctx:
    tmp: Path
    server: ModelServer
    jobs: ScriptedJobs = field(default_factory=ScriptedJobs)
    command: str = ""
    request: str = ""
    code: int | None = None
    stdout: str = ""


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[Ctx]:
    with serving(ModelServer()) as server:
        yield Ctx(tmp_path, server)


def endpoint(role: str, url: str) -> ModelEndpoint:
    """The reflection endpoint as control resolves it on a paced backend (notes 069 and 103)."""
    return ModelEndpoint(
        role=role,
        model="openai/scripted",
        base_url=url,
        api_key="scripted-key",
        params={"num_retries": 0, "max_tokens": MAX_TOKENS},
        governed=True,
        retry=Backoff(),
    )


def tasks(split: str, n: int, offset: int = 0) -> tuple[LearnTask, ...]:
    return tuple(
        LearnTask(department="retail", task_id=str(offset + i), split=split)  # type: ignore[arg-type]
        for i in range(n)
    )


def result(ctx: Ctx) -> ContextResult | HarnessResult:
    last = ctx.stdout.strip().splitlines()[-1]
    kind = ContextResult if ctx.command == "context" else HarnessResult
    return kind.model_validate_json(last)


def amount(text: str) -> int:
    return int(text.replace(",", ""))


@given(
    parsers.parse(
        'a scripted job API that refuses reflection calls with 409 "{cause}" from the {n:d}rd on'
    )
)
def refuses_from(ctx: Ctx, cause: str, n: int) -> None:
    assert cause == "meter"
    ctx.jobs = ScriptedJobs(refuse_from=n)


@given("a scripted job API that admits every reflection call")
def admits_every_call(ctx: Ctx) -> None:
    ctx.jobs = ScriptedJobs()


@given(
    parsers.re(
        r"a reflection model that reports (?P<given_in>[\d,]+) input and (?P<given_out>[\d,]+) "
        r"output tokens per call"
    )
)
def reports_tokens(ctx: Ctx, given_in: str, given_out: str) -> None:
    ctx.server.input_tokens, ctx.server.output_tokens = amount(given_in), amount(given_out)


@given(
    parsers.parse(
        "a reflection model whose {nth} call the gateway answers 429 with the budget marker"
    )
)
def budget_spent_at(ctx: Ctx, nth: str) -> None:
    ctx.server.refuse_at = ORDINALS[nth]


@given(
    parsers.re(
        r"a (?P<kind>context|harness) round with a budget of (?P<budget>\d+), a minibatch of "
        r"(?P<minibatch>\d+) and (?P<validation>\d+) validation tasks?"
    )
)
def a_round(ctx: Ctx, kind: str, budget: str, minibatch: str, validation: str) -> None:
    common: dict[str, Any] = {
        "agent": "ava",
        "round": "r1",
        "train": tasks("train", 6),
        "validation": tasks("validation", int(validation), 100),
        "budget": int(budget),
        "minibatch": int(minibatch),
        "jobs_url": "http://jobs",
        "run_dir": str(ctx.tmp / "round"),
    }
    ctx.command = kind
    if kind == "context":
        ctx.server.reply = lambda n: f"```\nFollow the policy, {GOOD} {n}.\n```"
        request: ContextRequest | HarnessRequest = ContextRequest(
            **common,
            active=ACTIVE,
            modules=("resolve",),
            reflection=endpoint("reflect.gepa", ctx.server.url),
        )
    else:
        ctx.server.reply = lambda n: (
            f"```json\n{settings_text(HarnessSettings(max_steps=20 + n % 9))}\n```"
        )
        request = HarnessRequest(
            **common,
            active=HarnessProfile(agent="ava", harness=HARNESS),
            envelope=HarnessEnvelope(),
            reflection=endpoint("reflect.harness", ctx.server.url),
        )
    ctx.request = request.model_dump_json()


@when("the round runs")
def round_runs(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def client(url: str, token: str) -> JobClient:
        transport = httpx.MockTransport(ctx.jobs.handle)
        return JobClient(url, token, client=httpx.Client(base_url=url, transport=transport))

    monkeypatch.setattr(learner_main, "JobClient", client)
    monkeypatch.setenv("HABITAT_JOBS_TOKEN", "t")
    monkeypatch.setattr(sys, "stdin", io.StringIO(ctx.request))
    ctx.code = learner_main.main(["habitat_learn", ctx.command])
    ctx.stdout = capsys.readouterr().out


@then(parsers.parse("the reflection model answered {n:d} calls"))
def answered(ctx: Ctx, n: int) -> None:
    assert ctx.server.answered == n
    assert len(ctx.server.requests) == n, "a refused call is never made"


@then(parsers.parse('the learner exits {code:d} with its result stopped for "{cause}"'))
def exits_stopped(ctx: Ctx, code: int, cause: str) -> None:
    assert ctx.code == code
    assert result(ctx).stopped == cause


@then("its candidates are those of the iterations that finished before the refusal")
def finished_candidates(ctx: Ctx) -> None:
    # Episode 1 is the seed's validation. Iteration 1 reflects (admission 1) and its child
    # passes; iteration 2 reflects (admission 2) and its child, no better than its parent, is
    # rejected; iteration 3's reflection is refused (admission 3) and never made.
    found = result(ctx)
    assert isinstance(found, ContextResult)
    texts = [c.instructions["resolve"] for c in found.candidates]
    assert texts == [ACTIVE.instructions["resolve"], f"Follow the policy, {GOOD} 1."]
    assert found.iterations == 2
    assert len(ctx.jobs.admissions) == 3


@then("every admission request named the reflection role, an input estimate and a maximum output")
def admission_requests(ctx: Ctx) -> None:
    sent = ctx.server.requests
    assert len(sent) >= 3
    assert len(ctx.jobs.admissions) == len(sent), "one admission before every call"
    for asked, request in zip(ctx.jobs.admissions, sent, strict=True):
        prompt = "".join(str(m["content"]) for m in request["messages"])
        assert asked.role == "reflect.gepa"
        assert asked.input_tokens == estimated_tokens(prompt)
        assert asked.max_output_tokens == request["max_tokens"] == MAX_TOKENS


@then(
    parsers.re(
        r"the third request reported (?P<used_in>[\d,]+) input and (?P<used_out>[\d,]+) output "
        r"tokens used so far"
    )
)
def third_request(ctx: Ctx, used_in: str, used_out: str) -> None:
    first, third = ctx.jobs.admissions[0], ctx.jobs.admissions[2]
    assert (first.used_input_tokens, first.used_output_tokens) == (0, 0)
    assert (
        third.used_input_tokens,
        third.used_cached_input_tokens,
        third.used_output_tokens,
    ) == (amount(used_in), 0, amount(used_out))


@then("the call was not retried")
def not_retried(ctx: Ctx) -> None:
    refused = ctx.server.refuse_at
    assert refused is not None
    assert len(ctx.server.requests) == refused, "no attempt after the gateway's budget answer"
