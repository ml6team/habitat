"""Step definitions for features/pools.feature (design note 104). Offline: the reference
workspace with its split lock edited by the test, the round's job API over the fakes, and no
model. A pool task is any task outside the department's catalogue."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.reward import RewardPolicy
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.jobs import Ledger, create_jobs_app
from habitat_control.shell.runner import ensure_run, manifest, resolve_context

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("pools.feature")

RUN = "exp-pools-s0"
POOL_TASK = "[mms_issue]airplane_mode_on|bad_network_preference[PERSONA:None]"


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.response: Any = None

    def client(self) -> TestClient:
        settings = settings_for(self.root, self.data)
        app = create_jobs_app(
            settings, REGISTRY, run_id=RUN, agent=manifest(settings, "gus"), token="t",
            reward=RewardPolicy(version=0), ledger=Ledger(), client=self.fakes.client,
            round_id="lab-s0-1-prompt",
        )  # fmt: skip
        return TestClient(app, headers={"authorization": "Bearer t"})

    def context(self) -> dict[str, Any]:
        settings = settings_for(self.root, self.data)
        with self.fakes.client() as http:
            found = resolve_context(settings, REGISTRY, ensure_run(settings, RUN), "gus", http)
        assert found is not None
        return found.model_dump(mode="json")


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('a workspace whose retail split holds the task "{task}" for evaluation'))
def evaluation_task(ctx: Ctx, task: str) -> None:
    path = ctx.root / "constitution" / "splits.lock.json"
    lock = json.loads(path.read_text(encoding="utf-8"))
    retail = lock["departments"]["retail"]
    assert task in retail["train"]
    retail["train"] = [t for t in retail["train"] if t != task]
    retail["evaluation"] = [task]
    path.write_text(json.dumps(lock, indent=2), encoding="utf-8")


@given(parsers.parse('a workspace with the pool "{pool}"'))
def with_pool(ctx: Ctx, pool: str) -> None:
    path = ctx.root / "constitution" / "pools.yaml"
    path.write_text(
        f"version: 0\npools:\n  {pool}:\n    department: telecom\n    task_set: full\n",
        encoding="utf-8",
    )


@when(parsers.parse('a round\'s learner asks for an episode on retail task "{task}"'))
def asks_task(ctx: Ctx, task: str) -> None:
    body = {"department": "retail", "task_id": task, "context": ctx.context()}
    ctx.response = ctx.client().post("/jobs/episodes", json=body)


@when("a round's learner asks for an episode on a task of the pool")
def asks_pool(ctx: Ctx) -> None:
    # Gus has no telecom badge; a pool task of his own department is refused the same way.
    body = {"department": "retail", "task_id": POOL_TASK, "context": ctx.context()}
    ctx.response = ctx.client().post("/jobs/episodes", json=body)


@when("a round's learner lists its tasks")
def lists_tasks(ctx: Ctx) -> None:
    ctx.response = ctx.client().get("/jobs/tasks")


@then("the job API answers 403")
def answers_403(ctx: Ctx) -> None:
    assert ctx.response.status_code == 403, ctx.response.text


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert ctx.fakes.sessions == {}


@then(parsers.parse('the list holds train and selection tasks and not "{task}"'))
def list_without(ctx: Ctx, task: str) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    body = ctx.response.json()
    assert {t["split"] for t in [*body["train"], *body["validation"]]} == {"train", "validation"}
    listed = {(t["department"], t["task_id"]) for t in [*body["train"], *body["validation"]]}
    assert ("retail", task) not in listed
    assert ("retail", "1") in listed
