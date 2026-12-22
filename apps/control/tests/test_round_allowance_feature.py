"""Step definitions for features/round_allowance.feature (design note 102). Offline: the real
job API over FastAPI's test client, fake env, rollout and grader, and recorded waits."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.context import AgentContext
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.learning import ContextRequest, ContextResult, JobRefused, ProposedContext
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.gate import reward_policy
from habitat_control.shell.improve import RoundRefusedError, improve_context
from habitat_control.shell.jobs import Ledger, create_jobs_app
from habitat_control.shell.round_record import RECORD, RoundRecord
from habitat_control.shell.runner import manifest
from habitat_control.shell.store import TrajectoryStore

from . import fake_services
from .fake_services import DEFAULTS, HARNESS, REGISTRY, FakeServices, copy_reference, settings_for

scenarios("round_allowance.feature")

RUN = "commerce-demo"
TOKEN = "round-token"
ROUND = "context-r1"
SEED = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)
HEADERS = {"authorization": f"Bearer {TOKEN}"}


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.allowance = 10
        self.layer = "context"
        self.ledger = Ledger()
        self.client: TestClient | None = None
        self.waits: list[float] = []
        self.response: Any = None
        self.first: dict[str, Any] = {}
        self.minibatch = 2
        self.refused: str | None = None
        self.learner_started = False
        self.sessions_before = 0

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def record(self) -> RoundRecord:
        return RoundRecord(
            self.data / RUN / "rounds" / ROUND / RECORD,
            TrajectoryStore(self.data / RUN / "trajectories"),
        )

    def api(self, ledger: Ledger | None = None) -> TestClient:
        settings = self.settings()
        record = self.record()
        self.ledger = ledger if ledger is not None else Ledger.from_record(record)
        app = create_jobs_app(
            settings, REGISTRY, run_id=RUN, agent=manifest(settings, "ava"), token=TOKEN,
            reward=reward_policy(settings), ledger=self.ledger, client=self.fakes.client,
            record=record, round_id=ROUND, allowance=self.allowance,
            sleep=self.waits.append,
        )  # fmt: skip
        self.client = TestClient(app)
        return self.client

    def ask(self, task: str, body: dict[str, Any] | None = None) -> Any:
        client = self.client or self.api()
        payload = body or {
            "department": "retail",
            "task_id": task,
            "context": SEED.model_dump(mode="json"),
        }
        self.response = client.post("/jobs/episodes", json=payload, headers=HEADERS)
        return self.response

    def sessions(self) -> int:
        return len(self.fakes.sessions)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse("a {layer} round with an allowance of {n:d} episodes"))
def with_allowance(ctx: Ctx, layer: str, n: int) -> None:
    ctx.layer = layer
    ctx.allowance = n


@given(parsers.parse("its job API has graded {n:d} episodes"))
def graded(ctx: Ctx, n: int) -> None:
    ctx.api()
    for task in ("1", "2", "3", "1", "2", "3")[:n]:
        body = {
            "department": "retail",
            "task_id": task,
            "seed": len(ctx.ledger.jobs()),
            "context": SEED.model_dump(mode="json"),
        }
        assert ctx.ask(task, body).status_code == 200, ctx.response.text
    assert len(ctx.ledger.jobs()) == n


@given(parsers.parse("an earlier attempt of the round graded {n:d} episodes"))
def earlier_attempt(ctx: Ctx, n: int) -> None:
    graded(ctx, n)
    ctx.first = {
        "department": "retail",
        "task_id": "1",
        "seed": 0,
        "context": SEED.model_dump(mode="json"),
    }
    ctx.client = None  # the next attempt serves a new job API over the same record


@when("the learner asks for an episode on a train task no attempt ran")
def new_episode(ctx: Ctx) -> None:
    ctx.sessions_before = ctx.sessions()
    ctx.ask("3", {"department": "retail", "task_id": "3", "seed": 99,
                  "context": SEED.model_dump(mode="json")})  # fmt: skip


@when("the learner asks again for the first of them")
def again_first(ctx: Ctx) -> None:
    ctx.api()
    ctx.sessions_before = ctx.sessions()
    ctx.ask("1", ctx.first)


@then(parsers.parse('the job API answers 409 with the cause "{cause}"'))
def refused_409(ctx: Ctx, cause: str) -> None:
    assert ctx.response.status_code == 409, ctx.response.text
    assert JobRefused.model_validate(ctx.response.json()).cause == cause


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert ctx.sessions() == ctx.sessions_before


@then(parsers.parse("the round's ledger still holds {n:d} episodes"))
def ledger_holds(ctx: Ctx, n: int) -> None:
    assert len(ctx.ledger.jobs()) == n


@then("the job API answers with the recorded result")
def recorded_result(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text


# --- B102.2: the round's least allowance -------------------------------------------------------


@given(
    parsers.parse(
        "a context round with a minibatch of {minibatch:d} and {validation:d} validation tasks"
    )
)
def round_shape(ctx: Ctx, minibatch: int, validation: int, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx.minibatch = minibatch
    # Ava holds the retail and airline badges: the round's validation is retail's alone here.
    tasks = {
        **fake_services.TASKS,
        ("retail", "validation"): [str(7 + i) for i in range(validation)],
        ("airline", "validation"): [],
    }
    monkeypatch.setattr(fake_services, "TASKS", tasks)


@when(parsers.parse("it is submitted with an allowance of {n:d} episodes"))
def submitted(ctx: Ctx, n: int) -> None:
    from habitat_core.improvers import GepaConfig

    def learner(request: ContextRequest, token: str) -> ContextResult:
        ctx.learner_started = True
        seed = {"resolve": request.active.instructions["resolve"]}
        return ContextResult(
            candidates=(ProposedContext(instructions=seed, parents=()),), best=0, episodes=0
        )

    try:
        improve_context(
            ctx.settings(), REGISTRY, agent="ava", run_id=RUN, learner=learner, budget=n,
            client=ctx.fakes.client, round_id=ROUND,
            config=GepaConfig(minibatch=ctx.minibatch, validation_limit=None),
        )  # fmt: skip
    except RoundRefusedError as error:
        ctx.refused = str(error)


@then(parsers.parse("it is refused naming the least allowance of {n:d} episodes"))
def refused_minimum(ctx: Ctx, n: int) -> None:
    assert ctx.refused is not None
    assert f"{n} episodes" in ctx.refused


@then("no learner was started")
def no_learner(ctx: Ctx) -> None:
    assert not ctx.learner_started


@then("the learner was started")
def learner_started(ctx: Ctx) -> None:
    assert ctx.refused is None
    assert ctx.learner_started


# --- B102.3 and B102.4: what the infrastructure breaks, and defects ---------------------------


@given("a rollout that fails transiently on every attempt")
def always_transient(ctx: Ctx) -> None:
    ctx.fakes.episode_statuses = [503] * 10


@given("a rollout that fails transiently twice and then plays the episode")
def twice_transient(ctx: Ctx) -> None:
    ctx.fakes.episode_statuses = [502, 504]


@given("a rollout that answers 500 once the session is open")
def defect(ctx: Ctx) -> None:
    ctx.fakes.episode_statuses = [500]


@when("the learner asks for an episode")
def asks(ctx: Ctx) -> None:
    ctx.ask("1")


@then(
    parsers.parse(
        "control tried the episode {n:d} times, waiting 2, 8, 30 and 60 seconds between attempts"
    )
)
def tried(ctx: Ctx, n: int) -> None:
    assert len(ctx.fakes.rollouts) == n
    assert ctx.waits == [2.0, 8.0, 30.0, 60.0]


@then(parsers.parse("the job API answers {status:d}"))
def answers(ctx: Ctx, status: int) -> None:
    assert ctx.response.status_code == status, ctx.response.text


@then("nothing was graded and the round's ledger holds no episode")
def nothing_graded(ctx: Ctx) -> None:
    assert ctx.ledger.jobs() == ()
    assert not any("/grade" in call for call in ctx.fakes.calls)


@then("the job API answers with a graded episode")
def graded_episode(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text


@then(parsers.parse("the round's ledger holds {n:d} episode"))
def ledger_one(ctx: Ctx, n: int) -> None:
    assert len(ctx.ledger.jobs()) == n


@then("the job API answers 500 naming the rollout's error")
def answers_500(ctx: Ctx) -> None:
    assert ctx.response.status_code == 500, ctx.response.text
    assert "scripted rollout 500" in ctx.response.text


@when("the learner asks for an episode with a profile outside the envelope")
def outside_envelope(ctx: Ctx) -> None:
    ctx.api()
    ctx.sessions_before = ctx.sessions()
    profile = HarnessProfile(agent="ava", harness=HARNESS, settings=HarnessSettings(max_steps=99))
    ctx.ask("1", {"department": "retail", "task_id": "1",
                  "profile": profile.model_dump(mode="json")})  # fmt: skip


@then("the job API answers 422 naming the envelope's rule")
def answers_422(ctx: Ctx) -> None:
    assert ctx.response.status_code == 422, ctx.response.text
    assert "max_steps" in ctx.response.text
