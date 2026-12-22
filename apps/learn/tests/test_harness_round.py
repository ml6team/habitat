"""The harness round's pure result mapping and the job client's profile jobs (note 042)."""

import json

import httpx
from habitat_core.envelope import HarnessEnvelope
from habitat_core.harness import HarnessProfile, HarnessSettings, settings_text
from habitat_core.learning import LearnTask

from habitat_learn.core.harness import harness_result
from habitat_learn.shell.jobs import JobClient

from .archives import HARNESS, job

ACTIVE = HarnessProfile(agent="ava", harness=HARNESS)


def text(**settings: object) -> str:
    return settings_text(HarnessSettings.model_validate(settings))


def test_an_invalid_candidate_is_skipped_and_its_child_keeps_a_valid_ancestor() -> None:
    texts = [
        settings_text(ACTIVE.settings),
        text(middleware=["argument_repair", "loop_guard"]),
        "not json",
        text(middleware=["argument_repair", "loop_guard"], sub_agents=["verifier"]),
        text(max_steps=35),
    ]
    parents: list[list[int | None]] = [[None], [0], [1], [2], [3]]
    found = harness_result(texts, parents, [0.0, 0.5, 0.9, 0.75, 1.0], ACTIVE, HarnessEnvelope(), 7)
    assert [c.parents for c in found.candidates] == [(), (0,), (1,)]
    assert found.candidates[2].settings.sub_agents == ("verifier",)
    assert found.best == 2
    assert found.episodes == 7


def test_the_seed_is_best_unless_a_candidate_beats_it() -> None:
    texts = [settings_text(ACTIVE.settings), text(repeat_limit=4)]
    found = harness_result(texts, [[None], [0]], [0.5, 0.5], ACTIVE, HarnessEnvelope(), 2)
    assert found.best == 0


def test_a_profile_job_sends_the_profile_and_no_context() -> None:
    sent: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=job("1", "train", "pass").model_dump(mode="json"))

    client = httpx.Client(base_url="http://jobs", transport=httpx.MockTransport(handle))
    jobs = JobClient("http://jobs", "token", client)
    task = LearnTask(department="retail", task_id="1", split="train")
    jobs.episode(task, profile=ACTIVE)
    assert sent[0]["context"] is None
    assert sent[0]["profile"] == ACTIVE.model_dump(mode="json")
