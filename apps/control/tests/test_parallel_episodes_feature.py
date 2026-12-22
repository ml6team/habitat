"""Step definitions for features/parallel_episodes.feature (design note 069). Offline: fake
services behind a lock, with delays that set the order episodes finish in."""

import dataclasses
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.episodes import EpisodeSummary
from habitat_core.events import (
    Actor,
    AgentRef,
    ArtefactPromoted,
    ArtefactRegistered,
    ClockAdvanced,
    DepartmentRef,
    GateDecided,
    Log,
    RunStarted,
)
from habitat_core.harness import HarnessProfile, HarnessSettings, profile_id
from habitat_core.jsonl import Loaded, load
from habitat_core.pacing import Backoff
from habitat_core.reward import RewardPolicy
from habitat_core.town import default_layout
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.endpoints import endpoint
from habitat_control.shell.contexts import operator, propose_profile
from habitat_control.shell.gate import GateRun, run_gate
from habitat_control.shell.jobs import Ledger, create_jobs_app
from habitat_control.shell.runner import (
    EpisodeError,
    ModelsAwayError,
    Settings,
    TransientError,
    manifest,
    run_episode,
)
from habitat_control.shell.store import JsonlEventStore, StoreError

from .fake_services import HARNESS, REGISTRY, copy_reference, settings_for
from .paced_fakes import PacedFakes

scenarios("parallel_episodes.feature")

RUN = "commerce-demo"
SEED_PROFILE = HarnessProfile(agent="ava", harness=HARNESS)
CANDIDATE = SEED_PROFILE.model_copy(update={"settings": HarnessSettings(max_steps=30)})
STUB_ENVIRON = {"FAKE_LLM_BASE_URL": "http://stub/v1"}


def passes_when_limited(settings: dict[str, Any], department: str, task: str) -> Any:
    return ("pass", False) if settings.get("max_steps") == 30 else ("fail", False)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = PacedFakes()
        self.profile = "local"
        self.result: GateRun | None = None
        self.results: list[GateRun] = []
        self.error: Exception | None = None
        self.rerun: PacedFakes | None = None
        self.uninterrupted: GateRun | None = None
        self.endpoint: Any = None
        self.rest = ""
        self.read: Log | StoreError | None = None

    def settings(self) -> Settings:
        found = settings_for(self.root, self.data)
        environ = STUB_ENVIRON if self.profile == "stub" else {}
        return dataclasses.replace(found, profile=self.profile, environ=environ)

    def log(self) -> Loaded:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def pace(root: Path, slots: int, start: int) -> None:
    """The copied workspace's stub backend with these slots."""
    path = root / "models.yaml"
    models = yaml.safe_load(path.read_text())
    models["backends"]["fake"]["pacing"] = {"slots": slots, "ramp_from": start}
    path.write_text(yaml.safe_dump(models, sort_keys=False))


def seeded_with_candidate(ctx: Ctx, fakes: PacedFakes) -> None:
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="1", agent="ava", seed=0,
        run_id=RUN, client=fakes.client,
    )  # fmt: skip
    propose_profile(
        ctx.settings(), RUN, "ava", CANDIDATE, parent=profile_id(SEED_PROFILE),
        improver="optimize_anything", round_id="h1",
    )  # fmt: skip


@given(
    parsers.parse('a run in which "{agent}" has a harness candidate on a profile without pacing')
)
def unpaced(ctx: Ctx, agent: str) -> None:
    ctx.profile = "local"
    seeded_with_candidate(ctx, ctx.fakes)


@given(
    parsers.parse(
        'a run in which "{agent}" has a harness candidate on a profile with {slots:d} slots '
        "starting at {start:d}"
    )
)
def paced_run(ctx: Ctx, agent: str, slots: int, start: int) -> None:
    pace(ctx.root, slots, start)
    ctx.profile = "stub"
    seeded_with_candidate(ctx, ctx.fakes)


@given(parsers.parse('{n:d} validation tasks for "{agent}"'))
def many_tasks(ctx: Ctx, n: int, agent: str) -> None:
    ctx.fakes.validation = {"retail": [f"v{i}" for i in range(n)], "airline": []}
    ctx.fakes.gather = 32


@given("the candidate passes every validation task and the incumbent none")
def candidate_passes(ctx: Ctx) -> None:
    ctx.fakes.inner.harness_behaviour = passes_when_limited


def gate(ctx: Ctx, fakes: PacedFakes) -> GateRun:
    return run_gate(
        ctx.settings(), REGISTRY, agent="ava", candidate=profile_id(CANDIDATE), run_id=RUN,
        approve=lambda _: None, person=operator(), layer="harness", client=fakes.client,
    )  # fmt: skip


@when("the gate is asked about it")
def ask(ctx: Ctx) -> None:
    ctx.result = gate(ctx, ctx.fakes)


@then(parsers.parse("at most {n:d} episode was in flight at once"))
def at_most(ctx: Ctx, n: int) -> None:
    assert ctx.result is not None
    assert ctx.fakes.peak == n


@then(parsers.parse("{n:d} episodes were in flight at once"))
def peak(ctx: Ctx, n: int) -> None:
    assert ctx.result is not None
    assert ctx.fakes.peak == n


def validation_json(result: GateRun) -> str:
    assert result.evidence.validation is not None
    return result.evidence.validation.model_dump_json()


@when("the gate is asked about it twice, with episodes finishing in opposite orders")
def twice(ctx: Ctx) -> None:
    for reverse in (False, True):
        other = Ctx(ctx.tmp / ("reverse" if reverse else "forward"))
        pace(other.root, 8, 8)
        other.profile = "stub"
        other.fakes = PacedFakes(reverse=reverse)
        other.fakes.inner.harness_behaviour = passes_when_limited
        seeded_with_candidate(other, other.fakes)
        ctx.results.append(gate(other, other.fakes))


@then("both decisions carry byte-identical validation evidence")
def identical(ctx: Ctx) -> None:
    first, second = ctx.results
    assert validation_json(first) == validation_json(second)
    assert first.decision.reasons == second.decision.reasons


@given(parsers.parse("the gate stopped after its first {n:d} validation episodes"))
def stopped(ctx: Ctx, n: int) -> None:
    # The seed episode was the first; the gate's own episodes follow it.
    ctx.fakes.fail_after = ctx.fakes.episodes + n
    with pytest.raises(EpisodeError):
        gate(ctx, ctx.fakes)
    ctx.stopped_after = n  # type: ignore[attr-defined]


@when("the gate is asked about it again")
def again(ctx: Ctx) -> None:
    ctx.rerun = PacedFakes()
    ctx.rerun.inner.sessions = ctx.fakes.inner.sessions
    ctx.result = gate(ctx, ctx.rerun)


@then("only the missing validation episodes ran")
def only_missing(ctx: Ctx) -> None:
    assert ctx.rerun is not None
    planned = 3 * 2  # three validation tasks, one repeat, two arms
    assert ctx.rerun.episodes == planned - ctx.stopped_after  # type: ignore[attr-defined]


@then("its validation evidence equals an uninterrupted gate's")
def equals_uninterrupted(ctx: Ctx) -> None:
    assert ctx.result is not None
    other = Ctx(ctx.tmp / "uninterrupted")
    pace(other.root, 4, 4)
    other.profile = "stub"
    seeded_with_candidate(other, other.fakes)
    assert validation_json(gate(other, other.fakes)) == validation_json(ctx.result)


@given(parsers.parse('a fresh run with the job API open for "{agent}"'))
def job_api(ctx: Ctx, agent: str) -> None:
    settings = ctx.settings()
    ctx.app = create_jobs_app(  # type: ignore[attr-defined]
        settings, REGISTRY, run_id=RUN, agent=manifest(settings, agent), token="t",
        reward=RewardPolicy(version=0), ledger=Ledger(), client=ctx.fakes.client,
    )  # fmt: skip


@when(parsers.parse("{n:d} train episodes are submitted to the job API at once"))
def submit_at_once(ctx: Ctx, n: int) -> None:
    client = TestClient(ctx.app)  # type: ignore[attr-defined]
    start = threading.Barrier(n)
    answers: list[int] = []

    def submit(task: str) -> None:
        start.wait()
        response = client.post(
            "/jobs/episodes",
            headers={"authorization": "Bearer t"},
            json={"department": "retail", "task_id": task, "seed": 0},
        )
        answers.append(response.status_code)

    threads = [threading.Thread(target=submit, args=(t,)) for t in ("1", "2", "3") * (n // 3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert answers == [200] * n, answers


@then("the seed context and the seed harness are each registered and promoted once")
def registered_once(ctx: Ctx) -> None:
    payloads = [e.payload for e in ctx.log().log]
    kinds = [p.kind for p in payloads if isinstance(p, ArtefactRegistered)]
    assert sorted(kinds) == ["context", "harness"]
    promoted = [p.layer for p in payloads if isinstance(p, ArtefactPromoted)]
    assert sorted(promoted) == ["context", "harness"]


@then("the log checks clean")
def checks_clean(ctx: Ctx) -> None:
    assert ctx.log().log


@given("a rollout whose summary says its model call stayed throttled")
def throttled_rollout(ctx: Ctx) -> None:
    ctx.fakes.summary = EpisodeSummary(
        agent="ava", harness=HARNESS, steps=0, tool_calls=0, termination="harness_error",
        error="ThrottledError: the model answered 429 on 6 of 6 attempts",
    )  # fmt: skip


@when("an episode runs through control")
def run_through_control(ctx: Ctx) -> None:
    try:
        run_episode(
            ctx.settings(), REGISTRY, department="retail", task_id="1", agent="ava", seed=0,
            run_id=RUN, client=ctx.fakes.client,
        )  # fmt: skip
    except EpisodeError as error:
        ctx.error = error


@then("it fails as a transient error")
def transient(ctx: Ctx) -> None:
    assert isinstance(ctx.error, TransientError)


@then("no grade was recorded")
def no_grade(ctx: Ctx) -> None:
    assert ctx.fakes.graded == 0
    assert not any(e.payload.type == "EpisodeGraded" for e in ctx.log().log)


@given("the stub profile's pacing")
def stub_pacing(ctx: Ctx) -> None:
    ctx.profile = "stub"


@when(parsers.parse('the endpoint of "{role}" is resolved directly'))
def resolved(ctx: Ctx, role: str) -> None:
    settings = ctx.settings()
    ctx.endpoint = endpoint(
        settings.workspace, profile="stub", role=role, transport="direct", gateway_url=None,
        keys={}, environ=STUB_ENVIRON,
    )  # fmt: skip


@then("it carries the backend's backoff")
def carries_backoff(ctx: Ctx) -> None:
    workspace = load_workspace(ctx.root)
    assert isinstance(workspace, Workspace)
    pacing = workspace.models.backends["fake"].pacing
    assert pacing is not None
    assert ctx.endpoint.retry == pacing.backoff == Backoff()


@then("its parameters set num_retries to 0")
def no_library_retries(ctx: Ctx) -> None:
    assert ctx.endpoint.params["num_retries"] == 0
    assert ctx.endpoint.model == "openai/stub-agent"


def test_b069_a_decision_follows_the_parallel_validation(tmp_path: Path) -> None:
    """The decision is recorded once, after every validation episode, with its evidence."""
    ctx = Ctx(tmp_path)
    pace(ctx.root, 4, 2)
    ctx.profile = "stub"
    ctx.fakes.inner.harness_behaviour = passes_when_limited
    seeded_with_candidate(ctx, ctx.fakes)
    result = gate(ctx, ctx.fakes)
    decisions = [e for e in ctx.log().log if isinstance(e.payload, GateDecided)]
    assert [d.seq for d in decisions] == [result.seq]
    assert result.evidence.validation is not None
    assert result.evidence.validation.candidate.rate == 1.0
    assert ctx.fakes.inner.sealed_requests[-1]["pacing"]["slots"] == 4
    assert ctx.fakes.inner.sealed_requests[-1]["profile"] == "stub"
    # Only the seed episode asked for baselines: a gate's episodes cost the grader one replay.
    assert sum(c.endswith("/baselines/task") for c in ctx.fakes.inner.calls) == 1


# --- B069.16 --------------------------------------------------------------------------------

PERSON = Actor(kind="human", id="test")
AT = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
TICKS = (ClockAdvanced(minute=1), ClockAdvanced(minute=2))


def log_path(ctx: Ctx) -> Path:
    return ctx.data / RUN / "events.jsonl"


def written_lines(ctx: Ctx) -> list[str]:
    """A run's log of three events written by the store, as its lines."""
    store = JsonlEventStore(log_path(ctx), RUN)
    store.append(
        RunStarted(
            run_id=RUN, workspace="commerce-demo", profile="test", seed=0,
            departments=(DepartmentRef(id="retail", name="Retail", domain="retail"),),
            agents=(AgentRef(id="ava", name="Ava", badges=("retail",)),),
            layout=default_layout(("retail",)),
        ),
        PERSON,
        AT,
    )  # fmt: skip
    for tick in TICKS:
        store.append(tick, PERSON, AT)
    return log_path(ctx).read_text(encoding="utf-8").splitlines(keepends=True)


@given("a run's log whose last line is complete but not an event")
def damaged_log(ctx: Ctx) -> None:
    started, first, _ = written_lines(ctx)
    log_path(ctx).write_text(started + first + '{"seq": 2, "payload": \n', encoding="utf-8")


@given("a run's log whose last line is half written")
def half_written(ctx: Ctx) -> None:
    started, first, last = written_lines(ctx)
    half = len(last) // 2
    log_path(ctx).write_text(started + first + last[:half], encoding="utf-8")
    ctx.rest = last[half:]


@when("the rest of that line is written")
def finish_line(ctx: Ctx) -> None:
    with log_path(ctx).open("a", encoding="utf-8") as handle:
        handle.write(ctx.rest)


@when("the log is read")
def read_log(ctx: Ctx) -> None:
    try:
        ctx.read = JsonlEventStore(log_path(ctx), RUN).read()
    except StoreError as error:
        ctx.read = error


@then(parsers.parse("the read is refused naming line {line:d}"))
def refused_at(ctx: Ctx, line: int) -> None:
    assert isinstance(ctx.read, StoreError), ctx.read
    assert f"line {line}" in str(ctx.read), ctx.read


def ticks_read(ctx: Ctx) -> list[object]:
    assert ctx.read is not None
    assert not isinstance(ctx.read, StoreError), ctx.read
    assert isinstance(ctx.read[0].payload, RunStarted)
    return [e.payload for e in ctx.read[1:]]


@then("it holds the events before that line")
def holds_complete(ctx: Ctx) -> None:
    assert ticks_read(ctx) == [TICKS[0]]


@then("it holds every event")
def holds_every(ctx: Ctx) -> None:
    assert ticks_read(ctx) == list(TICKS)


@given("a rollout that drops the connection")
def dropping_rollout(ctx: Ctx) -> None:
    ctx.fakes.inner.episode_drops = 1


# --- Design note 161 (B161.8) ------------------------------------------------------------------


@given("a session that ended because the customer's model stayed unavailable")
def customer_unavailable(ctx: Ctx) -> None:
    ctx.fakes.inner.termination = "counterpart_unavailable"


@then("it fails as a models-away failure, which is a transient one")
def models_away(ctx: Ctx) -> None:
    assert isinstance(ctx.error, ModelsAwayError), ctx.error
    assert isinstance(ctx.error, TransientError)


@then("it is not a models-away failure")
def not_models_away(ctx: Ctx) -> None:
    assert not isinstance(ctx.error, ModelsAwayError)
