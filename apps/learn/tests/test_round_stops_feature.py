"""Step definitions for features/round_stops.feature (design note 102). The real GEPA engine and
`optimize_anything` against a scripted job API over httpx's mock transport, through the real
job client; the reflection model is a stand-in. The exit codes are the learner's own mapping
(`habitat_learn.__main__.exit_code`)."""

import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import HarnessEnvelope
from habitat_core.harness import HarnessProfile, HarnessSettings, settings_text
from habitat_core.learning import (
    ContextRequest,
    ContextResult,
    HarnessRequest,
    HarnessResult,
    JobRequest,
    LearnTask,
)
from pydantic import BaseModel
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.__main__ import exit_code
from habitat_learn.shell.gepa_round import run_round
from habitat_learn.shell.harness_round import run_harness_round
from habitat_learn.shell.jobs import JobClient

from .archives import ACTIVE, HARNESS, job

scenarios("round_stops.feature")

PROFILE = HarnessProfile(agent="ava", harness=HARNESS)
GOOD = "version"


@dataclass
class ScriptedJobs:
    """Control's job API as the learner sees it: an episode passes when its candidate holds
    the reflection's line, or at random; statuses as scripted."""

    refuse_from: int | None = None
    fail_at: tuple[int, int] | None = None  # (episode number, status)
    allowance: int | None = None
    rng: random.Random | None = None
    asked: int = 0
    ran: int = 0
    statuses: list[int] = field(default_factory=lambda: list[int]())

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.asked += 1
        body = JobRequest.model_validate(json.loads(request.content))
        status = 200
        if self.refuse_from is not None and self.asked >= self.refuse_from:
            status = 409
        if self.allowance is not None and self.ran >= self.allowance:
            status = 409
        if self.fail_at is not None and self.asked == self.fail_at[0]:
            status = self.fail_at[1]
        self.statuses.append(status)
        if status == 409:
            return httpx.Response(
                409, json={"cause": "allowance_spent", "text": "the round's allowance is spent"}
            )
        if status != 200:
            return httpx.Response(status, json={"detail": f"scripted {status}"})
        self.ran += 1
        if self.rng is not None:
            passed = self.rng.random() < 0.5
        else:
            text = json.dumps(body.model_dump(mode="json"))
            passed = GOOD in text
        found = job(body.task_id, "train", "pass" if passed else "fail")
        return httpx.Response(200, json=found.model_dump(mode="json"))

    def client(self) -> JobClient:
        transport = httpx.MockTransport(self.handle)
        return JobClient(
            "http://jobs", "t", httpx.Client(base_url="http://jobs", transport=transport)
        )


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.jobs = ScriptedJobs()
        self.request: ContextRequest | HarnessRequest | None = None
        self.result: BaseModel | None = None
        self.code: int | None = None
        self.reflections = 0


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def endpoint(role: str) -> ModelEndpoint:
    return ModelEndpoint(role=role, model="scripted", base_url="http://x", governed=False)


def tasks(split: str, n: int, offset: int = 0) -> tuple[LearnTask, ...]:
    return tuple(
        LearnTask(department="retail", task_id=str(offset + i), split=split)  # type: ignore[arg-type]
        for i in range(n)
    )


@given(
    parsers.parse('a scripted job API that refuses with 409 "{cause}" from its {n:d}th episode on')
)
def refuses_from(ctx: Ctx, cause: str, n: int) -> None:
    assert cause == "allowance_spent"
    ctx.jobs = ScriptedJobs(refuse_from=n)


@given(parsers.parse("a scripted job API that answers {status:d} on its {n:d}rd episode"))
def fails_at(ctx: Ctx, status: int, n: int) -> None:
    ctx.jobs = ScriptedJobs(fail_at=(n, status))


@given(
    parsers.parse(
        "a scripted job API that passes episodes at random with seed {seed:d} and enforces an "
        "allowance of {allowance:d}"
    )
)
def random_jobs(ctx: Ctx, seed: int, allowance: int) -> None:
    ctx.jobs = ScriptedJobs(allowance=allowance, rng=random.Random(seed))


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
    if kind == "context":
        ctx.request = ContextRequest(
            **common, active=ACTIVE, modules=("resolve",), reflection=endpoint("reflect.gepa")
        )
    else:
        ctx.request = HarnessRequest(
            **common,
            active=PROFILE,
            envelope=HarnessEnvelope(),
            reflection=endpoint("reflect.harness"),
        )


@when("the round runs")
def round_runs(ctx: Ctx) -> None:
    request = ctx.request
    assert request is not None
    jobs = ctx.jobs.client()

    def context_reflection(prompt: object) -> str:
        ctx.reflections += 1
        return f"```\nFollow the policy, {GOOD} {ctx.reflections}.\n```"

    def harness_reflection(prompt: object) -> str:
        ctx.reflections += 1
        settings = HarnessSettings(max_steps=20 + ctx.reflections % 9)
        return f"```json\n{settings_text(settings)}\n```"

    try:
        if isinstance(request, ContextRequest):
            ctx.result = run_round(request, jobs, reflection=context_reflection, log=lambda _: None)
        else:
            ctx.result = run_harness_round(
                request, jobs, reflection=harness_reflection, log=lambda _: None
            )
        ctx.code = 0
    except BaseException as error:
        ctx.code = exit_code(error)
        if ctx.code is None:
            raise


@then(parsers.parse("the learner exits {code:d}"))
def exits(ctx: Ctx, code: int) -> None:
    assert ctx.code == code


@then(parsers.parse('its result says it stopped for "{cause}"'))
def stopped_for(ctx: Ctx, cause: str) -> None:
    assert isinstance(ctx.result, ContextResult | HarnessResult)
    assert ctx.result.stopped == cause


@then("its candidates are those of the iterations that finished before the 7th episode")
def finished_candidates(ctx: Ctx) -> None:
    # Episode 1 is the seed's validation; iteration 1 plays the parent's and the child's
    # minibatches (2 to 5) and the accepted child's validation (6); iteration 2 is refused.
    assert isinstance(ctx.result, ContextResult)
    texts = [c.instructions["resolve"] for c in ctx.result.candidates]
    assert texts == [ACTIVE.instructions["resolve"], f"Follow the policy, {GOOD} 1."]
    assert ctx.result.iterations == 1


@then(parsers.parse("no episode was scored for the {status:d}"))
def none_scored(ctx: Ctx, status: int) -> None:
    assert ctx.result is None
    assert status in ctx.jobs.statuses


@then(parsers.parse("the job API ran at most {n:d} episodes"))
def at_most(ctx: Ctx, n: int) -> None:
    assert ctx.code == 0
    assert ctx.jobs.ran <= n


@then("it never answered 409")
def never_409(ctx: Ctx) -> None:
    assert 409 not in ctx.jobs.statuses


@then("it ran 1 or 2 iterations")
def one_or_two(ctx: Ctx) -> None:
    assert isinstance(ctx.result, ContextResult)
    assert ctx.result.iterations in (1, 2)
