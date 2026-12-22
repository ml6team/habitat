"""Step definitions for features/lab_rounds_in_the_stack.feature (design notes 072, 073, 102 and
121). Offline: a layers run's prompt step on the stack executor, with fake env, rollout and
grader, a scripted learn service over httpx's mock transport whose learner calls the real job
API over HTTP, and the CLI's submission. Replaces the round scenarios of
`rounds_in_the_stack.feature`, which drove `habitat improve`."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from habitat_core.context import AgentContext
from habitat_core.episodes import Outcome
from habitat_core.events import (
    CandidateEvaluated,
    CandidateProposed,
    EpisodeStarted,
    LabStepped,
    Log,
)
from habitat_core.jobs import fold_jobs
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import (
    ContextRequest,
    ContextResult,
    JobResult,
    ProposedContext,
    RoundStart,
)
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenario, then, when
from typer.testing import CliRunner

from habitat_control import cli
from habitat_control.lab_cli import lab_exit_code
from habitat_control.shell import improve as improve_shell
from habitat_control.shell.jobstore import job_store
from habitat_control.shell.lab import LabRunner, LoadedLab, load_layers, spec_file
from habitat_control.shell.lab_stack import LabLearners, StackExecutor
from habitat_control.shell.learners import LearnService, service_context
from habitat_control.shell.runner import Settings, ensure_run

from .fake_services import DEFAULTS, REGISTRY, FakeServices, copy_reference
from .fake_services import settings_for as fake_settings

FEATURE = "lab_rounds_in_the_stack.feature"

SPEC = "layers-stack"
RUN = f"exp-{SPEC}-layers-s0"
ROUND = "lab-s0-1-prompt"


def of_round(name: str | None) -> bool:
    """B137.16: the step's round id is ROUND followed by the run's instance."""
    return name is not None and name.startswith(f"{ROUND}-")


BETTER = "Follow the policy. Quote order ids with their #."
STACK_SERVICES = "env=http://env:8080,rollout=http://rollout:8080,grader=http://grader:8080"

Episode = tuple[str, str]  # (task, resolve instructions)


def candidate(active: AgentContext, resolve: str) -> AgentContext:
    return active.model_copy(update={"instructions": {**active.instructions, "resolve": resolve}})


class ScriptedLearner:
    """Asks the job API for the given episodes over HTTP, then proposes BETTER as best when it
    played it."""

    def __init__(self, episodes: list[Episode]) -> None:
        self.episodes = episodes
        self.jobs_urls: list[str] = []

    def __call__(self, request: ContextRequest, token: str) -> ContextResult:
        self.jobs_urls.append(request.jobs_url)
        headers = {"authorization": f"Bearer {token}"}
        played: set[str] = set()
        with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
            for task, resolve in self.episodes:
                body = {
                    "department": "retail",
                    "task_id": task,
                    "context": candidate(request.active, resolve).model_dump(mode="json"),
                }
                response = http.post("/jobs/episodes", json=body, headers=headers)
                assert response.status_code == 200, response.text
                JobResult.model_validate(response.json())
                played.add(resolve)
        seed = request.active.instructions["resolve"]
        proposals = [ProposedContext(instructions={"resolve": seed}, parents=(), validation=0.0)]
        if BETTER in played:
            proposals.append(
                ProposedContext(instructions={"resolve": BETTER}, parents=(0,), validation=1.0)
            )
        return ContextResult(
            candidates=tuple(proposals), best=len(proposals) - 1, episodes=len(self.episodes)
        )


class FakeLearn:
    """The learn service's round protocol, answering from a scripted learner."""

    def __init__(self, learner: ScriptedLearner, answers: str = "succeeds") -> None:
        self.learner = learner
        self.answers = answers

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.answers == "cannot be reached":
            raise httpx.ConnectError("refused", request=request)
        round_id = request.url.path.rsplit("/", 1)[-1]
        if request.method == "DELETE":
            return httpx.Response(404)
        if request.method == "POST":
            start = RoundStart.model_validate(json.loads(request.content))
            if self.answers in ("succeeds", "interrupted after the episodes"):
                result = self.learner(
                    ContextRequest.model_validate(start.request), start.token or ""
                )
                if self.answers == "interrupted after the episodes":
                    return status(round_id, "running")
                return status(round_id, "succeeded", result.model_dump(mode="json"))
            return status(round_id, "running")
        if self.answers == "no longer knows the round":
            return httpx.Response(404, json={"detail": "no round"})
        if self.answers in ("reports the round interrupted", "interrupted after the episodes"):
            return status(round_id, "interrupted", reason="the job API stopped answering")
        if self.answers == "reports the learner failed":
            return status(round_id, "failed", reason="the learner exited 1: no model")
        raise AssertionError(self.answers)


def status(
    round_id: str, state: str, result: dict[str, Any] | None = None, reason: str = ""
) -> httpx.Response:
    body = {
        "round": round_id, "command": "context", "state": state, "attempt": "a",
        "result": result, "reason": reason,
    }  # fmt: skip
    return httpx.Response(200, json=body)


def passes_with_better(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
    return ("pass" if resolve == BETTER else "fail"), False


def write_spec(root: Path, layers: dict[str, Any], profile: str = "local") -> LoadedLab:
    spec = {
        "version": 0,
        "kind": "layers",
        "profile": profile,
        "agent": "gus",
        "departments": ["retail"],
        "seeds": [0],
        "budget": {"tokens": 5_000_000},
        "panel": {"tasks": 2, "repeats": 1},
        "layers": layers,
        "priors": {"episode_usd": 0.01, "episode_tokens": 1_000, "round_tokens": 100},
        "measure": False,
    }
    path = spec_file(root, "constitution", SPEC)
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    workspace = load_workspace(root)
    assert isinstance(workspace, Workspace), workspace
    found = load_layers(path, SPEC, models=workspace.models, profile=profile)
    assert isinstance(found, LoadedLab), found
    return found


PROMPT = {"prompt": {"budget": 8, "minibatch": 2, "validation_limit": 1}}


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.fakes.behaviour = passes_with_better
        self.environ: dict[str, str] = {}
        self.learner = ScriptedLearner([])
        self.learn: FakeLearn | None = None
        self.result: Any = None
        self.code: int | None = None
        self.message = ""
        self.loaded = write_spec(self.root, PROMPT)

    def settings(self, data: Path | None = None) -> Settings:
        found = fake_settings(self.root, data or self.data)
        return dataclasses.replace(found, environ=self.environ, judges=None)

    def log(self, data: Path | None = None) -> Log:
        path = (data or self.data) / RUN / "events.jsonl"
        if not path.is_file():
            return ()
        found = load(path.read_text())
        assert isinstance(found, Loaded), found
        return found.log

    def runner(self, learners: LabLearners, data: Path | None = None) -> LabRunner:
        settings = self.settings(data)
        executor = StackExecutor(
            settings=settings, services=REGISTRY, run_id=RUN, spec=self.loaded.spec, seed=0,
            learners=learners, client=self.fakes.client,
        )  # fmt: skip
        return LabRunner(
            store=ensure_run(settings, RUN, 0), loaded=self.loaded, seed=0, executor=executor
        )

    def through_service(self, learn: FakeLearn) -> LabLearners:
        def context(round_id: str) -> Any:
            service = LearnService(
                url="http://learn", round_id=round_id, client=learn.client, retries=(0.0, 0.0),
                poll=0.0, sleep=lambda _: None,
            )  # fmt: skip
            return service_context(service)

        return LabLearners(context=context, harness=context, searcher=no_search)  # type: ignore[arg-type]

    def attempt(self, learners: LabLearners, data: Path | None = None) -> None:
        """The lab job's attempt, with the exit code the job gives its failure."""
        try:
            self.runner(learners, data).run()
            self.code = 0
        except Exception as error:
            self.code = lab_exit_code(error)
            self.message = str(error)

    def service_attempt(self, learn: FakeLearn, data: Path | None = None) -> None:
        self.learn = learn
        self.attempt(self.through_service(learn), data)


def no_search(request: Any, token: str) -> Any:
    raise AssertionError("no environment layer in this spec")


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def round_events(
    ctx: Ctx, data: Path | None = None
) -> list[CandidateProposed | CandidateEvaluated]:
    return [
        e.payload
        for e in ctx.log(data)
        if isinstance(e.payload, CandidateProposed | CandidateEvaluated)
        and of_round(e.payload.round)
    ]


def round_steps(ctx: Ctx, data: Path | None = None) -> list[LabStepped]:
    return [
        e.payload
        for e in ctx.log(data)
        if isinstance(e.payload, LabStepped) and of_round(e.payload.round)
    ]


def round_started(ctx: Ctx) -> list[EpisodeStarted]:
    return [
        e.payload
        for e in ctx.log()
        if isinstance(e.payload, EpisodeStarted) and of_round(e.payload.round)
    ]


# --- What the stack accepts at submission ----------------------------------------------------


@scenario(
    FEATURE, "B121.4 Without a learn service the stack refuses a layers run with learning layers"
)
def test_refused_without_learn() -> None:
    pass


@scenario(FEATURE, "B121.4 An environment layer needs the envsearch environment in the image")
def test_environment_needs_envsearch() -> None:
    pass


@scenario(FEATURE, "B121.4 With a learn service and envsearch the stack queues a layers run")
def test_queued_with_learn() -> None:
    pass


@given("an orchestrator in a container whose services name no learn service")
def no_learn(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HABITAT_IN_CONTAINER", "1")
    monkeypatch.setenv("HABITAT_SERVICES", STACK_SERVICES)
    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.data))


@given("an orchestrator in a container whose services name a learn service")
def with_learn(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HABITAT_IN_CONTAINER", "1")
    monkeypatch.setenv("HABITAT_SERVICES", f"{STACK_SERVICES},learn=http://learn:8080")
    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.data))


@given("whose image does not name the envsearch environment")
def without_envsearch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HABITAT_ENVSEARCH_PYTHON", raising=False)


@given("whose image names the envsearch environment in HABITAT_ENVSEARCH_PYTHON")
def with_envsearch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HABITAT_ENVSEARCH_PYTHON", "/opt/envsearch/bin/python")


def submit(ctx: Ctx, layers: dict[str, Any]) -> None:
    ctx.loaded = write_spec(ctx.root, layers)
    ctx.result = CliRunner().invoke(
        cli.app, ["jobs", "submit", "experiment", SPEC, "--workspace", str(ctx.root)]
    )


ENVIRONMENT = {
    "budget": 8, "minibatch": 2, "validation_limit": 1, "targets": 1, "rollouts": 2,
    "designs": 1, "k": 1,
}  # fmt: skip
HARNESS_LAYER = {"budget": 8, "minibatch": 2, "validation_limit": 1}


@when("a layers experiment with a prompt layer is submitted")
def submit_prompt(ctx: Ctx) -> None:
    submit(ctx, PROMPT)


@when("a layers experiment with an environment layer is submitted")
def submit_environment(ctx: Ctx) -> None:
    submit(ctx, {"environment": ENVIRONMENT})


@when("a layers experiment with prompt, harness and environment layers is submitted")
def submit_three(ctx: Ctx) -> None:
    submit(ctx, {**PROMPT, "harness": HARNESS_LAYER, "environment": ENVIRONMENT})


@then(parsers.parse("it is refused naming {where}, and nothing is queued"))
def refused_naming(ctx: Ctx, where: str) -> None:
    assert ctx.result.exit_code == 2, ctx.result.output
    assert where in ctx.result.output
    assert job_store(ctx.data).read() == ()


@then("it is queued")
def queued(ctx: Ctx) -> None:
    assert ctx.result.exit_code == 0, ctx.result.output
    kinds = [v.job.spec.kind for v in fold_jobs(job_store(ctx.data).read()).jobs]
    assert kinds == ["lab"]


# --- A learner that is gone -------------------------------------------------------------------


@scenario(FEATURE, "B121.4 A step whose learner is gone exits 75 and records nothing of the round")
def test_learner_gone() -> None:
    pass


@given(parsers.parse("a layers run whose prompt step's round is on a learn service that {answers}"))
def round_on(ctx: Ctx, answers: str) -> None:
    ctx.learner = ScriptedLearner([("1", DEFAULTS["resolve"])])
    ctx.learn = FakeLearn(ctx.learner, answers)


@when("the lab job runs")
def lab_job_runs(ctx: Ctx) -> None:
    assert ctx.learn is not None
    ctx.service_attempt(ctx.learn)


@then(parsers.parse("it exits with {code:d}"))
def exits(ctx: Ctx, code: int) -> None:
    assert ctx.code == code, ctx.message


@then("the run records no proposal, evaluation or step for the round")
def nothing_recorded(ctx: Ctx) -> None:
    assert round_events(ctx) == []
    assert round_steps(ctx) == []
    assert any(isinstance(e.payload, LabStepped) for e in ctx.log()), "the baseline ran"


# --- The same events through the service and natively ----------------------------------------


@scenario(FEATURE, "B121.4 A round through the learn service records what a native round records")
def test_same_as_native() -> None:
    pass


@given("a scripted learner that proposes a better context after four episodes")
def better_after_four(ctx: Ctx) -> None:
    seed = DEFAULTS["resolve"]
    ctx.learner = ScriptedLearner([("1", seed), ("2", seed), ("1", BETTER), ("2", BETTER)])


@when(
    "a layers run's prompt step runs once through the learn service and once with a "
    "subprocess learner"
)
def both_ways(ctx: Ctx) -> None:
    ctx.service_attempt(FakeLearn(ctx.learner), ctx.tmp / "service")
    assert ctx.code == 0, ctx.message
    native = LabLearners(
        context=lambda _: ctx.learner,
        harness=lambda _: ctx.learner,  # type: ignore[arg-type,return-value]
        searcher=no_search,  # type: ignore[arg-type]
    )
    ctx.attempt(native, ctx.tmp / "subprocess")
    assert ctx.code == 0, ctx.message


def comparable(events: list[Any]) -> list[dict[str, Any]]:
    """Events as dicts without what no two runs share: measured seconds and the run's
    instance in the round's id (B137.16)."""
    dumped = [e.model_dump(mode="json") for e in events]
    for found in dumped:
        if of_round(found.get("round")):
            found["round"] = ROUND
        if "seconds" in found:
            found["seconds"] = found["seconds"] is not None
        for run in found.get("runs", []) or []:
            run.pop("seconds", None)
            run.pop("episode_id", None)
    return dumped


@then("both runs record the same proposals, evaluations and step")
def same_events(ctx: Ctx) -> None:
    service = comparable(round_events(ctx, ctx.tmp / "service"))
    native = comparable(round_events(ctx, ctx.tmp / "subprocess"))
    assert service == native
    assert any(e["type"] == "CandidateProposed" for e in service)
    assert any(e["type"] == "CandidateEvaluated" for e in service)
    steps = [comparable(round_steps(ctx, ctx.tmp / d)) for d in ("service", "subprocess")]
    assert steps[0] == steps[1]
    assert len(steps[0]) == 1


# --- A resumed run replays its round ---------------------------------------------------------


@scenario(FEATURE, "B121.4 A resumed run's round replays the episodes it already ran")
def test_resumed_replays() -> None:
    pass


@given(parsers.parse("a layers run stopped after its prompt step's learner ran {n:d} episodes"))
def stopped_round(ctx: Ctx, n: int) -> None:
    seed = DEFAULTS["resolve"]
    learner = ScriptedLearner([(str(task), seed) for task in (1, 2, 3)][:n])
    ctx.service_attempt(FakeLearn(learner, "interrupted after the episodes"))
    assert ctx.code == 75, ctx.message
    assert len(round_started(ctx)) == n


@when(
    parsers.parse(
        "the lab job runs again and the learner asks for the same {same:d} episodes and "
        "{more:d} more"
    )
)
def run_again(ctx: Ctx, same: int, more: int) -> None:
    seed = DEFAULTS["resolve"]
    episodes = [(str(task), seed) for task in (1, 2, 3)][:same] + [("7", seed), ("8", seed)][:more]
    ctx.service_attempt(FakeLearn(ScriptedLearner(episodes)))
    assert ctx.code == 0, ctx.message


@then(parsers.parse("the rollout ran {n:d} episodes in all"))
def rollouts(ctx: Ctx, n: int) -> None:
    assert len(round_started(ctx)) == n


@then(parsers.parse("the round's evaluations count {n:d} episodes"))
def evaluations_count(ctx: Ctx, n: int) -> None:
    evaluated = [e for e in round_events(ctx) if isinstance(e, CandidateEvaluated)]
    assert sum(e.episodes for e in evaluated) == n


# --- A round recorded in part ----------------------------------------------------------------


@scenario(FEATURE, "B121.4 A round recorded in part is completed without duplicates")
def test_recorded_in_part() -> None:
    pass


def full_round() -> FakeLearn:
    seed = DEFAULTS["resolve"]
    return FakeLearn(ScriptedLearner([("1", seed), ("2", seed), ("1", BETTER), ("2", BETTER)]))


@given("a layers run whose prompt step's round recorded its proposals and not its evaluations")
def half_recorded(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    real = improve_shell.evaluations

    def crash(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("stopped while recording")

    monkeypatch.setattr(improve_shell, "evaluations", crash)
    ctx.service_attempt(full_round())
    assert "stopped while recording" in ctx.message
    monkeypatch.setattr(improve_shell, "evaluations", real)
    assert [type(e).__name__ for e in round_events(ctx)] == ["CandidateProposed"]


@when("the lab job runs again")
def job_again(ctx: Ctx) -> None:
    ctx.service_attempt(full_round())
    assert ctx.code == 0, ctx.message


@then("the run holds each proposal and each evaluation of the round once")
def each_once(ctx: Ctx) -> None:
    keys = [(type(e).__name__, e.candidate, getattr(e, "split", "")) for e in round_events(ctx)]
    assert len(keys) == len(set(keys))
    assert any(k[0] == "CandidateProposed" for k in keys)
    assert any(k[0] == "CandidateEvaluated" for k in keys)
    assert len(round_started(ctx)) == 4, "the second attempt replayed every episode"
    assert len(round_steps(ctx)) == 1


# --- The job API's address and the round's id ------------------------------------------------


@scenario(FEATURE, "B121.4 In the stack the job API listens on the learning network")
def test_learning_network() -> None:
    pass


@scenario(FEATURE, "B121.4 A round's episodes carry the round's id")
def test_round_id() -> None:
    pass


@given("HABITAT_JOBS_HOST names control's address on the learning network")
def jobs_host(ctx: Ctx) -> None:
    ctx.environ = {"HABITAT_JOBS_HOST": "localhost"}


@when("a layers run's round serves its job API")
def serves(ctx: Ctx) -> None:
    ctx.learner = ScriptedLearner([("1", DEFAULTS["resolve"])])
    ctx.service_attempt(FakeLearn(ctx.learner))
    assert ctx.code == 0, ctx.message


@then("the job API listens on that address, and the learner is given it")
def listens(ctx: Ctx) -> None:
    assert ctx.learner.jobs_urls
    assert all(url.startswith("http://localhost:") for url in ctx.learner.jobs_urls)


@when("a layers run's prompt step runs through the learn service")
def through_service(ctx: Ctx) -> None:
    ctx.service_attempt(FakeLearn(ctx.learner))
    assert ctx.code == 0, ctx.message


@then("every episode the round ran is started with the round's id")
def stamped(ctx: Ctx) -> None:
    started = round_started(ctx)
    assert len(started) == 4
    assert len({s.round for s in started}) == 1
    assert all(of_round(s.round) for s in started)


# --- B121.4 with note 102: a failed learner is a defect ------------------------------------------


@scenario(FEATURE, "B121.4 A step whose learner failed interrupts the run for a defect")
def test_learner_failed() -> None:
    pass


@then(parsers.parse('the step is recorded as "{outcome}" with the learner\'s failure'))
def recorded_failed(ctx: Ctx, outcome: str) -> None:
    (step,) = round_steps(ctx)
    assert step.outcome == outcome
    assert any("no model" in r for r in step.reasons), step.reasons


@then("the run is interrupted for a defect and the job exits non-zero")
def interrupted(ctx: Ctx) -> None:
    from habitat_core.events import LabInterrupted
    from habitat_core.jobs import EX_HELD

    found = [e.payload for e in ctx.log() if isinstance(e.payload, LabInterrupted)]
    assert [i.reason for i in found] == ["defect"]
    assert ctx.code == EX_HELD
