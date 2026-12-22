"""Step definitions for features/rounds_service.feature (design note 072). Offline: fake
learner processes for the service, a scripted job API over httpx's mock transport, and the real
GEPA engine with a scripted reflection model for the resume."""

import io
import json
import signal
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import IO, Any

import httpx
import pytest
from fastapi.testclient import TestClient
from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint
from habitat_core.learning import (
    ContextRequest,
    ContextResult,
    JobResult,
    LearnTask,
    ProposedContext,
    RoundCommand,
)
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

import habitat_learn.__main__ as learner_main
from habitat_learn.api import create_app
from habitat_learn.shell import gepa_round
from habitat_learn.shell.gepa_round import run_round
from habitat_learn.shell.jobs import JobClient, JobsUnavailableError
from habitat_learn.shell.rounds import CHECKPOINT, RESULT, Rounds

from .archives import ACTIVE, job

scenarios("rounds_service.feature")

KEY = "sk-canary-0d1e2f"
TOKEN = "tok-canary-a1b2c3"
ROUND = "context-job-1"
SEED_TEXT = ACTIVE.instructions["resolve"]
BETTER = "Follow the policy. Quote order ids with their '#'."
BEST = "Follow the policy. Quote order ids with their '#', and confirm before any write."


def context_request(**changes: Any) -> dict[str, Any]:
    request = ContextRequest(
        agent="ava",
        round=ROUND,
        active=ACTIVE,
        modules=("resolve",),
        train=tuple(
            LearnTask(department="retail", task_id=str(i), split="train") for i in range(4)
        ),
        validation=tuple(
            LearnTask(department="retail", task_id=str(i), split="validation") for i in (7, 8)
        ),
        budget=14,
        minibatch=2,
        reflection=ModelEndpoint(
            role="reflect.gepa", model="scripted", base_url="http://x", api_key=KEY, governed=True
        ),
        jobs_url="http://jobs.test",
        run_dir="/control/path/that/means/nothing/here",
    )
    data = request.model_dump(mode="json")
    data.update(changes)
    return data


RESULT_LINE = ContextResult(
    candidates=(
        ProposedContext(instructions={"resolve": SEED_TEXT}, parents=(), validation=0.0),
        ProposedContext(instructions={"resolve": BETTER}, parents=(0,), validation=1.0),
    ),
    best=1,
    episodes=6,
).model_dump_json()


# --- Fake learner processes -------------------------------------------------------------------


class FakeProcess:
    """A learner that waits until the test lets it exit with a code, an output and an error."""

    def __init__(self, env: Mapping[str, str], stderr: IO[bytes]) -> None:
        self.env = dict(env)
        self.stderr = stderr
        self.stdin = b""
        self.released = threading.Event()
        self.code = 0
        self.stdout = b""
        self.error = b""
        self.signals: list[int] = []

    def exit(self, code: int, stdout: str = "", error: str = "") -> None:
        self.code, self.stdout, self.error = code, stdout.encode(), error.encode()
        self.released.set()

    def communicate(self, input: bytes | None = None) -> tuple[bytes, bytes]:
        self.stdin = input or b""
        self.released.wait(10)
        self.stderr.write(self.error)
        self.stderr.flush()
        return self.stdout, b""

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)
        self.exit(-sig)

    def wait(self, timeout: float | None = None) -> int:
        self.released.wait(timeout if timeout is not None else 10)
        return self.code

    def poll(self) -> int | None:
        return self.code if self.released.is_set() else None


class Launcher:
    def __init__(self) -> None:
        self.started: list[tuple[RoundCommand, FakeProcess]] = []

    def __call__(
        self, command: RoundCommand, env: Mapping[str, str], stderr: IO[bytes]
    ) -> FakeProcess:
        process = FakeProcess(env, stderr)
        self.started.append((command, process))
        return process


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.launcher = Launcher()
        self.rounds = Rounds(root=tmp / "rounds", launcher=self.launcher, environ={})
        self.client = TestClient(create_app(self.rounds))
        self.response: Any = None
        self.exit_code: int | None = None
        self.stdout = ""
        self.requests: list[str] = []
        self.first: Any = None
        self.second: Any = None
        self.uninterrupted: Any = None
        self.reflections: list[int] = []

    def post(self, round_id: str = ROUND, token: str | None = TOKEN, **body: Any) -> None:
        payload = {"command": "context", "request": context_request(), "token": token, **body}
        self.response = self.client.post(f"/rounds/{round_id}", json=payload)

    def settle(self) -> None:
        """Wait for every watcher thread to finish reaping its learner."""
        for thread in list(self.rounds.threads):
            thread.join(timeout=5)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


# --- B072.1 -----------------------------------------------------------------------------------


@given("a learn service")
def service(ctx: Ctx) -> None:
    assert ctx.client.get("/healthz").status_code == 200


@when(parsers.parse('a round is posted under the id "{round_id}"'))
def post_id(ctx: Ctx, round_id: str) -> None:
    ctx.post(round_id)


@when(parsers.parse('a round is posted with the command "{command}"'))
def post_command(ctx: Ctx, command: str) -> None:
    ctx.post(command=command)


@when("a round is posted with a context request missing its agent")
def post_bad_request(ctx: Ctx) -> None:
    request = context_request()
    del request["agent"]
    ctx.post(request=request)


@when("a round is posted with a context request and no job API token")
def post_no_token(ctx: Ctx) -> None:
    ctx.post(token=None)


@then(parsers.parse("it is refused naming {problem}"))
def refused(ctx: Ctx, problem: str) -> None:
    assert ctx.response is not None
    assert ctx.response.status_code == 422, ctx.response.text
    words = {
        "the round id": "round id",
        "the command": "command",
        "the request": "agent",
        "the job API's token": "token",
    }[problem]
    assert words in json.dumps(ctx.response.json()["detail"])


@then("no learner started")
def none_started(ctx: Ctx) -> None:
    assert ctx.launcher.started == []


# --- B072.2: the learner's exit when its job API stops answering ------------------------------


def scripted_reflection(prompt: object) -> str:
    """The proposal is a pure function of the instruction it is shown."""
    text = str(prompt)
    if BETTER in text or BEST in text:
        return f"```\n{BEST}\n```"
    return f"```\n{BETTER}\n```"


def outcome_for(task: str, instructions: str) -> str:
    if instructions == BEST:
        return "pass"
    if instructions == BETTER:
        return "pass" if task in ("0", "1", "7") else "fail"
    return "fail"


def job_api(ctx: Ctx, fails: str | None, after: int, refuse: str | None = None):  # type: ignore[no-untyped-def]
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/jobs/admit":
            # Design note 103: the learner asks before every reflection call; all admitted.
            return httpx.Response(200, json={"admitted": True})
        body = json.loads(request.content)
        ctx.requests.append(body["task_id"])
        served = len(ctx.requests) - 1
        if fails is not None and served >= after:
            if fails == "refuses connections":
                raise httpx.ConnectError("refused", request=request)
            return httpx.Response(401 if fails == "answers 401" else 503)
        if refuse is not None and body["task_id"] == refuse:
            return httpx.Response(422, json={"detail": "refused"})
        instructions = (body.get("context") or {}).get("instructions", {}).get("resolve", "")
        split = "validation" if body["task_id"] in ("7", "8") else "train"
        result = job(body["task_id"], split, outcome_for(body["task_id"], instructions))  # type: ignore[arg-type]
        return httpx.Response(200, json=result.model_dump(mode="json"))

    return handle


def patch_learner(ctx: Ctx, monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    def client(url: str, token: str) -> JobClient:
        transport = httpx.MockTransport(handler)
        return JobClient(url, token, client=httpx.Client(base_url=url, transport=transport))

    monkeypatch.setattr(learner_main, "JobClient", client)
    monkeypatch.setattr(gepa_round, "text_model", lambda _: scripted_reflection)
    monkeypatch.setenv("HABITAT_JOBS_TOKEN", TOKEN)
    request = context_request(run_dir=str(ctx.tmp / "checkpoint"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request)))


@given(parsers.parse("a context round whose job API {fails} after {n:d} episodes"))
def failing_api(ctx: Ctx, monkeypatch: pytest.MonkeyPatch, fails: str, n: int) -> None:
    patch_learner(ctx, monkeypatch, job_api(ctx, fails, n))


@given("a context round whose job API refuses one episode with 422")
def refusing_api(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    patch_learner(ctx, monkeypatch, job_api(ctx, None, 0, refuse="8"))


@when("the learner runs")
def learner_runs(ctx: Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    ctx.exit_code = learner_main.main(["habitat_learn", "context"])
    ctx.stdout = capsys.readouterr().out


@then(parsers.parse("it exits with {code:d}"))
def exits(ctx: Ctx, code: int) -> None:
    assert ctx.exit_code == code


@then("no episode was scored for the failure")
def nothing_scored(ctx: Ctx) -> None:
    for line in ctx.stdout.splitlines():
        with pytest.raises(ValidationError):
            ContextResult.model_validate_json(line)  # a learner that stopped wrote no result
    assert len(ctx.requests) == 3, "the learner stopped at the first unanswered episode"


@then("that episode scored 0")
def scored_zero(ctx: Ctx) -> None:
    result = ContextResult.model_validate_json(ctx.stdout.strip().splitlines()[-1])
    # Task 7 passes for no candidate but BETTER and BEST; task 8 is refused: the seed's
    # validation is 0 of 2, and a refused episode counts as a failure, not as nothing.
    assert result.candidates[0].validation == 0.0
    assert "8" in ctx.requests


# --- B072.7: GEPA resumes from its checkpoint ------------------------------------------------


class ScriptedJobs:
    def __init__(self, stop_at: int | None = None) -> None:
        self.stop_at = stop_at
        self.calls = 0

    def episode(self, task: LearnTask, context: AgentContext, seed: int = 0) -> JobResult:
        self.calls += 1
        if self.stop_at is not None and self.calls >= self.stop_at:
            raise JobsUnavailableError("the job API stopped")
        instructions = context.instructions["resolve"]
        return job(task.task_id, task.split, outcome_for(task.task_id, instructions))  # type: ignore[arg-type]


def counting_reflection(ctx: Ctx, run: int) -> Callable[[object], str]:
    def reflect(prompt: object) -> str:
        ctx.reflections.append(run)
        return scripted_reflection(prompt)

    return reflect


def resume_request(directory: Path) -> ContextRequest:
    return ContextRequest.model_validate(context_request(budget=30, run_dir=str(directory)))


@given("a context round with a scripted job API and reflection model, and a checkpoint directory")
def resumable(ctx: Ctx) -> None:
    ctx.uninterrupted = run_round(
        resume_request(ctx.tmp / "uninterrupted"), ScriptedJobs(),  # type: ignore[arg-type]
        reflection=counting_reflection(ctx, 0), log=lambda _: None,
    )  # fmt: skip


@given("the job API stops answering in the round's third iteration")
def stops_later(ctx: Ctx) -> None:
    # Seed validation is 2 episodes; each iteration evaluates a parent and a child on a
    # minibatch of 2, plus validation when the child is accepted. Episode 13 falls in the
    # third iteration.
    ctx.first = ScriptedJobs(stop_at=13)


@when("the learner runs, stops with 75, and runs again on the same checkpoint")
def run_twice(ctx: Ctx) -> None:
    directory = ctx.tmp / "checkpoint"
    with pytest.raises(JobsUnavailableError):
        run_round(
            resume_request(directory), ctx.first,
            reflection=counting_reflection(ctx, 1), log=lambda _: None,
        )  # fmt: skip
    assert (directory / "gepa_state.bin").is_file()
    ctx.second = run_round(
        resume_request(directory), ScriptedJobs(),  # type: ignore[arg-type]
        reflection=counting_reflection(ctx, 2), log=lambda _: None,
    )  # fmt: skip


def texts(result: ContextResult) -> list[str]:
    return [c.instructions["resolve"] for c in result.candidates]


@then("the second run proposes no candidate again that the first run had accepted")
def no_repeats(ctx: Ctx) -> None:
    first = ctx.reflections.count(1)
    second = ctx.reflections.count(2)
    whole = ctx.reflections.count(0)
    assert first >= 2, "the first run finished at least two iterations"
    # The resumed run asks only for the iterations the first did not finish.
    assert second <= whole - first + 1


@then("over both runs the round proposes what an uninterrupted round proposes")
def same_proposals(ctx: Ctx) -> None:
    assert sorted(set(texts(ctx.second))) == sorted(set(texts(ctx.uninterrupted)))
    assert texts(ctx.second)[ctx.second.best] == texts(ctx.uninterrupted)[ctx.uninterrupted.best]


# --- B072.11, B072.12, B072.3: the service's rounds -------------------------------------------


def latest(ctx: Ctx) -> FakeProcess:
    return ctx.launcher.started[-1][1]


@given(parsers.parse('a learn service that finished round "{round_id}"'))
def finished(ctx: Ctx, round_id: str) -> None:
    ctx.post(round_id)
    latest(ctx).exit(0, f"progress\n{RESULT_LINE}\n")
    ctx.settle()
    assert ctx.client.get(f"/rounds/{round_id}").json()["state"] == "succeeded"


@given(parsers.parse('a learn service running round "{round_id}" for an attempt'))
def running(ctx: Ctx, round_id: str) -> None:
    ctx.post(round_id)
    assert ctx.response is not None
    assert ctx.response.json()["state"] == "running"


@when("the round is posted again")
@when("the round is posted again for the same attempt")
def post_again(ctx: Ctx) -> None:
    ctx.post()


@when("the round is posted for a new attempt")
def post_new_attempt(ctx: Ctx) -> None:
    ctx.post(token="another-attempts-token")


@then("the answer is succeeded with the stored result")
def answered_result(ctx: Ctx) -> None:
    assert ctx.response is not None
    body = ctx.response.json()
    assert body["state"] == "succeeded"
    assert ContextResult.model_validate(body["result"]).best == 1


@then("the answer is running")
def answered_running(ctx: Ctx) -> None:
    assert ctx.response is not None
    assert ctx.response.json()["state"] == "running"


@then("one learner is running")
def one_learner(ctx: Ctx) -> None:
    alive = [p for _, p in ctx.launcher.started if p.poll() is None]
    assert len(alive) == 1
    assert len(ctx.launcher.started) == 1


@then("no learner started again")
def no_new_learner(ctx: Ctx) -> None:
    assert len(ctx.launcher.started) == 1


@then("the earlier learner was stopped")
def earlier_stopped(ctx: Ctx) -> None:
    assert ctx.launcher.started[0][1].signals[:1] == [signal.SIGTERM]


@then("a new learner started on the round's checkpoint")
def new_learner(ctx: Ctx) -> None:
    assert len(ctx.launcher.started) == 2
    process = latest(ctx)
    for _ in range(50):
        if process.stdin:
            break
        time.sleep(0.02)
    sent = json.loads(process.stdin)
    assert sent["run_dir"] == str(ctx.rounds.directory(ROUND) / CHECKPOINT)
    assert process.env["HABITAT_JOBS_TOKEN"] == "another-attempts-token"
    assert ctx.response is not None
    assert ctx.response.json()["state"] == "running"


@when(parsers.parse("the learner exits with {code:d}"))
def learner_exits(ctx: Ctx, code: int) -> None:
    stdout = f"{RESULT_LINE}\n" if code == 0 else ""
    latest(ctx).exit(code, stdout, "Traceback: the reflection model went away\n")
    ctx.settle()


@then(parsers.re(r"the round is (?P<state>succeeded.*|interrupted|failed.*)"))
def round_state(ctx: Ctx, state: str) -> None:
    body = ctx.client.get(f"/rounds/{ROUND}").json()
    if state.startswith("succeeded"):
        assert body["state"] == "succeeded"
        assert (ctx.rounds.directory(ROUND) / RESULT).is_file()
    elif state == "interrupted":
        assert body["state"] == "interrupted"
    elif state.startswith("failed"):
        assert body["state"] == "failed"
        assert "reflection model went away" in body["reason"]
    else:
        raise AssertionError(state)


@when("the round's directory is read")
def read_directory(ctx: Ctx) -> None:
    ctx.stdout = "".join(
        p.read_text(errors="replace") for p in ctx.rounds.directory(ROUND).rglob("*") if p.is_file()
    )


@then("no file in it holds the model key or the job API's token")
def no_secrets(ctx: Ctx) -> None:
    assert ctx.stdout, "the round's directory holds its stored result"
    assert KEY not in ctx.stdout
    assert TOKEN not in ctx.stdout


@when("the learn service restarts")
def restarts(ctx: Ctx) -> None:
    (ctx.rounds.directory(ROUND) / CHECKPOINT / "gepa_state.bin").write_bytes(b"state")
    ctx.rounds = Rounds(root=ctx.tmp / "rounds", launcher=ctx.launcher, environ={})
    ctx.client = TestClient(create_app(ctx.rounds))


@then("the round is unknown to it")
def unknown(ctx: Ctx) -> None:
    assert ctx.client.get(f"/rounds/{ROUND}").status_code == 404


@then("its checkpoint is kept")
def checkpoint_kept(ctx: Ctx) -> None:
    assert (ctx.rounds.directory(ROUND) / CHECKPOINT / "gepa_state.bin").is_file()
