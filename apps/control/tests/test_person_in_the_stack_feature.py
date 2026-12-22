"""Step definitions for features/person_in_the_stack.feature (design notes 083 and 084).

Offline. The race, the held run and the personas run the person job's tick in this process;
the restart runs `habitat person serve` as a real job under the real orchestrator, as the
stack does. B083.11 moved to `person_answers_gates.feature` with note 121.
"""

import json
import shutil
import signal
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI, Request
from habitat_core.context import AgentContext, context_id
from habitat_core.episodes import Outcome
from habitat_core.events import (
    Actor,
    Envelope,
    Log,
    PanelAnswered,
    PanelSplit,
    Payload,
    PersonRequested,
)
from habitat_core.jobs import JobFinished, JobView, PersonJob, fold_jobs
from habitat_core.jsonl import Loaded, load
from habitat_core.people import Approve, ScriptedPerson, script_digest
from habitat_core.registry import active_artefact, registry
from habitat_core.requests import named_request, request_rows
from habitat_core.simulated import persona_digest
from habitat_core.state import check
from pytest_bdd import given, parsers, scenario, then, when
from typer.testing import CliRunner, Result

from habitat_control.cli import app
from habitat_control.shell.contexts import operator, propose
from habitat_control.shell.gate import run_gate
from habitat_control.shell.jobs import serving
from habitat_control.shell.jobstore import job_store
from habitat_control.shell.orchestrator import Orchestrator, subprocess_launcher
from habitat_control.shell.people import answer_in_run, load_routing
from habitat_control.shell.persons import read_attempts
from habitat_control.shell.runner import run_episode
from habitat_control.shell.store import Due, HeldLog, JsonlEventStore

from .fake_services import (
    DEFAULTS,
    HARNESS,
    REFERENCE,
    REGISTRY,
    FakeServices,
    copy_reference,
    sealed_summary,
    settings_for,
)

FEATURE = "person_in_the_stack.feature"
RUN = "commerce-demo"
SEED = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)
CANDIDATE = AgentContext(
    agent="ava",
    harness=HARNESS,
    instructions={**DEFAULTS, "resolve": "Follow the policy. Quote order ids with their #."},
)
SCRIPT = {
    "version": 0,
    "id": "person.scripted",
    "rules": [
        {"route": "review_desk", "answer": {"kind": "review", "verdict": "ok", "note": "fine"}},
        {"route": "gate", "answer": {"kind": "approve", "reason": "within every bound"}},
    ],
}
DIGEST = script_digest(ScriptedPerson.model_validate(SCRIPT))
DEADLINE_S = 120.0


@scenario(FEATURE, "B083.5 One person job per run")
def test_one_person_job_per_run() -> None:
    """B083.5."""


@scenario(FEATURE, "B083.2 A real person answers first: the simulated person loses cleanly")
def test_a_real_person_answers_first() -> None:
    """B083.2."""


@scenario(FEATURE, "B083.6 A run a working day holds is skipped without waiting")
def test_a_held_run_is_skipped() -> None:
    """B083.6."""


@scenario(
    FEATURE,
    "B083.9 A person job stopped and started again loses no request and answers none twice",
)
def test_a_restart_loses_nothing() -> None:
    """B083.9."""


@scenario(FEATURE, "B084.1 habitat validate refuses a persona that may answer plugins")
def test_validate_refuses_a_plugins_persona() -> None:
    """B084.1."""


@scenario(FEATURE, "B084.10 The personas answer through a stand-in gateway, with their digests")
def test_the_personas_answer_through_the_gateway() -> None:
    """B084.10."""


@scenario(
    FEATURE, "B084.2 A garbled answer leaves the request open and is recorded as a failed attempt"
)
def test_a_garbled_answer_answers_nothing() -> None:
    """B084.2."""


@scenario(FEATURE, "B093.9 A model-mode attempt names its persona's role and the job's profile")
def test_an_attempt_names_its_role_and_profile() -> None:
    """B093.9 (design note 093)."""


@scenario(
    FEATURE,
    "B122.7 A panel of two that disagrees on the desk records a split and leaves the request open",
)
def test_a_split_panel_leaves_the_request_open() -> None:
    """B122.7 (design note 122 §3)."""


@scenario(FEATURE, "B122.8 A panel of two that agrees gives the verdict")
def test_an_agreeing_panel_gives_the_verdict() -> None:
    """B122.8 (design note 122 §3)."""


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.script = tmp / "scripted-person.yaml"
        self.script.write_text(yaml.safe_dump(SCRIPT), encoding="utf-8")
        self.environ = {"HABITAT_DATA_DIR": str(self.data), "PYTHON_DOTENV_DISABLED": "1"}
        self.result: Result | None = None
        self.held: HeldLog | None = None
        self.seconds = 0.0
        self.orchestrator: Orchestrator | None = None
        self.decision_request = -1
        self.digest = DIGEST
        self.server: StandIn | None = None
        self.servers: list[Any] = []

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def path(self) -> Path:
        return self.data / RUN / "events.jsonl"

    def log(self) -> Log:
        loaded = load(self.path().read_text(encoding="utf-8"))
        assert isinstance(loaded, Loaded), loaded
        return loaded.log

    def cli(self, *arguments: str) -> Result:
        return CliRunner().invoke(app, list(arguments), env=self.environ)

    def jobs(self) -> tuple[JobView, ...]:
        return fold_jobs(job_store(self.data).read()).jobs


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Ctx]:
    monkeypatch.setenv("HABITAT_DATA_DIR", str(tmp_path / "runs"))
    context = Ctx(tmp_path)
    yield context
    if context.held is not None:
        context.held.close()
    for server in reversed(context.servers):
        server.__exit__(None, None, None)
    if context.orchestrator is not None:
        for running in context.orchestrator.running.values():
            running.process.send_signal(signal.SIGKILL)


def episode(ctx: Ctx, task: str, outcome: Outcome, handed_off: bool) -> str:
    ctx.fakes.behaviour = lambda resolve, department, t: (outcome, handed_off)
    done = run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id=task, agent="ava", seed=0,
        run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip
    return done.episode_id


def recommendation_waits(ctx: Ctx) -> None:
    """A context candidate the gate recommends, deferred: its request stays open."""
    if not ctx.path().is_file():
        episode(ctx, "1", "fail", False)
    propose(
        ctx.settings(), RUN, "ava", CANDIDATE, parent=context_id(SEED), improver="gepa",
        round_id="r1",
    )  # fmt: skip

    def behaviour(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        better = resolve == CANDIDATE.instructions["resolve"] and task == "7"
        return ("pass" if better else "fail"), False

    ctx.fakes.behaviour = behaviour
    ctx.fakes.sealed = sealed_summary(0.62, 0.60)
    ran = run_gate(
        ctx.settings(), REGISTRY, agent="ava", candidate=context_id(CANDIDATE), run_id=RUN,
        approve=lambda _: None, person=operator(), client=ctx.fakes.client,
    )  # fmt: skip
    assert ran.decision.outcome == "promote", ran.decision.reasons


def request_on(log: Log, kind: str) -> int:
    found = [
        e.seq
        for e in log
        if isinstance(e.payload, PersonRequested) and e.payload.subject.kind == kind
    ]
    assert found, f"no request on a {kind}"
    return found[-1]


def serve_once(ctx: Ctx, *runs: str) -> Result:
    served = [part for run in runs or (RUN,) for part in ("--run", run)]
    return ctx.cli(
        "person", "serve", "--once", "--scripted", str(ctx.script), "--workspace",
        str(ctx.root), *served,
    )  # fmt: skip


def answers_to(log: Log, request: int) -> list[Envelope]:
    return [e for e in log if named_request(e.payload) == request]


# --- B083.5 ----------------------------------------------------------------------------------


@given("a person job serving the workspace run")
def person_job(ctx: Ctx) -> None:
    result = ctx.cli(
        "jobs", "submit", "person", "--workspace", str(ctx.root), "--scripted", str(ctx.script)
    )
    assert result.exit_code == 0, result.output
    assert len([v for v in ctx.jobs() if isinstance(v.job.spec, PersonJob)]) == 1


@when("another person job is submitted for the workspace run")
def another(ctx: Ctx) -> None:
    ctx.result = ctx.cli(
        "jobs", "submit", "person", "--workspace", str(ctx.root), "--run", RUN, "--run", "floor",
        "--scripted", str(ctx.script),
    )  # fmt: skip


@then("nothing is submitted, and the command names the job serving it")
def nothing_submitted(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == 0, ctx.result.output
    (view,) = [v for v in ctx.jobs() if isinstance(v.job.spec, PersonJob)]
    assert f"already serves {RUN}: {view.job.id} (queued); nothing submitted" in ctx.result.output


# --- B083.2 ----------------------------------------------------------------------------------


@given("a workspace run with a supervised recommendation waiting with its request")
def recommendation(ctx: Ctx) -> None:
    recommendation_waits(ctx)
    ctx.decision_request = request_on(ctx.log(), "decision")


class RacingStore:
    """The run's store, where a real person answers the request just before the simulated
    person's answer is appended: the race the log's check decides."""

    def __init__(self, inner: JsonlEventStore, request: int, routing_root: Path) -> None:
        self.inner = inner
        self.request = request
        self.routing = load_routing(routing_root)
        self.raced = False

    def read(self) -> Log:
        return self.inner.read()

    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope:
        if actor.kind == "simulated_person" and not self.raced:
            self.raced = True
            answered = answer_in_run(
                self.inner, self.request, Approve(reason="I looked first"), operator({}),
                self.routing,
            )  # fmt: skip
            assert isinstance(answered, int), answered
        return self.inner.append(payload, actor, at)

    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]:
        """Raising what is due (note 085) goes to the run's store unchanged."""
        return self.inner.append_due(due, actor, at)


@given("a real person approves it while the scripted person's answer is on its way")
def racing(ctx: Ctx) -> None:
    """Set up in the When step: the racing store wraps the run's store for the tick."""


@when("the person job ticks once")
def tick_once(ctx: Ctx) -> None:
    from habitat_core.simulated import ScriptAnswerer

    from habitat_control.shell.persons import tick

    started = time.monotonic()
    if ctx.decision_request >= 0 and ctx.held is None:
        script = ScriptedPerson.model_validate(SCRIPT)
        store = RacingStore(
            JsonlEventStore(ctx.path(), RUN), ctx.decision_request, ctx.root / "constitution"
        )
        tick(
            ctx.path().parent, store, ScriptAnswerer(script=script, digest=DIGEST),
            load_routing(ctx.root / "constitution"),
        )  # fmt: skip
    else:
        ctx.result = serve_once(ctx)
    ctx.seconds = time.monotonic() - started


@then("the scripted person's answer is refused, and nothing of it is recorded")
def nothing_recorded(ctx: Ctx) -> None:
    log = ctx.log()
    assert check(log) == ()
    assert not [e for e in log if e.actor.kind == "simulated_person"]
    assert len(answers_to(log, ctx.decision_request)) == 1


@then("the attempt is recorded as lost")
def recorded_lost(ctx: Ctx) -> None:
    (attempt,) = read_attempts(ctx.path().parent)
    assert (attempt.request, attempt.outcome, attempt.digest) == (
        ctx.decision_request,
        "lost",
        DIGEST,
    )


@then("the candidate is active by the real person's approval")
def active_by_person(ctx: Ctx) -> None:
    log = ctx.log()
    assert active_artefact(registry(log), "ava", "context") == context_id(CANDIDATE)
    (answer,) = answers_to(log, ctx.decision_request)
    assert answer.actor.kind == "human"


# --- B083.6 ----------------------------------------------------------------------------------


@given("a workspace run with a handed-off episode and its request")
def handed_off(ctx: Ctx) -> None:
    episode(ctx, "1", "fail", True)
    assert request_on(ctx.log(), "episode") >= 0


@given("a working day holds the run's log")
def day_holds(ctx: Ctx) -> None:
    ctx.held = HeldLog(ctx.path(), RUN)


@then("it returns at once, saying it skipped the held run")
def skipped_held(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == 0, ctx.result.output
    assert f"{RUN}: held by a working day" in ctx.result.output
    assert ctx.seconds < 10
    request = request_on(ctx.log(), "episode")
    assert [r.state for r in request_rows(ctx.log()) if r.seq == request] == ["open"]


@when("the day lets go of the log and the person job ticks once")
def let_go(ctx: Ctx) -> None:
    assert ctx.held is not None
    ctx.held.close()
    ctx.held = None
    ctx.result = serve_once(ctx)
    assert ctx.result.exit_code == 0, ctx.result.output


@then(parsers.parse('the handoff\'s request is answered by "{who}" as a simulated person'))
def handoff_answered(ctx: Ctx, who: str) -> None:
    log = ctx.log()
    (row,) = [r for r in request_rows(log) if r.subject.kind == "episode"]
    assert (row.state, row.answered_by, row.answerer) == ("answered", "simulated_person", who)
    assert row.answerer_digest == DIGEST
    assert check(log) == ()


# --- B083.9 ----------------------------------------------------------------------------------


def new_orchestrator(ctx: Ctx) -> Orchestrator:
    import os

    ctx.orchestrator = Orchestrator(
        store=job_store(ctx.data), data_dir=ctx.data, capacity={"ollama": 1},
        launcher=subprocess_launcher({**os.environ, **ctx.environ}),
        grace=timedelta(seconds=20),
    )  # fmt: skip
    return ctx.orchestrator


def job_log(ctx: Ctx) -> str:
    files = sorted((ctx.data / "scheduler" / "jobs").glob("*.log"))
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in files)


def run_until(ctx: Ctx, done: object, deadline: float = DEADLINE_S) -> None:
    assert ctx.orchestrator is not None
    end = time.monotonic() + deadline
    while not done():  # type: ignore[operator]
        assert time.monotonic() < end, job_log(ctx)[-3000:]
        ctx.orchestrator.step()
        time.sleep(0.2)


@given(
    "the real orchestrator running a scripted person job on the workspace run, between two ticks"
)
def orchestrated_person(ctx: Ctx) -> None:
    episode(ctx, "2", "pass", False)  # the workspace run exists, with nothing to answer
    result = ctx.cli(
        "jobs", "submit", "person", "--workspace", str(ctx.root), "--scripted", str(ctx.script),
        "--interval", "600",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    new_orchestrator(ctx)
    run_until(ctx, lambda: "simulated person person.scripted (scripted) serving" in job_log(ctx))
    time.sleep(1.0)  # its first tick, on a run with nothing to answer, is done


@given("a handed-off episode's request raised while it waits for its next tick")
def raised_while_waiting(ctx: Ctx) -> None:
    episode(ctx, "1", "fail", True)
    assert ctx.orchestrator is not None
    ctx.orchestrator.step()
    request = request_on(ctx.log(), "episode")
    assert [r.state for r in request_rows(ctx.log()) if r.seq == request] == ["open"]


@when("the orchestrator is stopped")
def stopped(ctx: Ctx) -> None:
    assert ctx.orchestrator is not None
    ctx.orchestrator.shutdown(time.sleep)
    ctx.orchestrator = None


@then("the person job exited 75 and is queued again")
def exited_75(ctx: Ctx) -> None:
    finished = [e.payload for e in job_store(ctx.data).read() if isinstance(e.payload, JobFinished)]
    assert [(f.outcome, f.exit_code) for f in finished] == [("interrupted", 75)], finished
    (view,) = ctx.jobs()
    assert view.status == "queued"
    request = request_on(ctx.log(), "episode")
    assert [r.state for r in request_rows(ctx.log()) if r.seq == request] == ["open"]


@when("a supervised recommendation's request is raised while it is down")
def raised_while_down(ctx: Ctx) -> None:
    recommendation_waits(ctx)
    ctx.decision_request = request_on(ctx.log(), "decision")


@when("a new orchestrator runs until both requests are answered")
def until_answered(ctx: Ctx) -> None:
    new_orchestrator(ctx)

    def answered() -> bool:
        rows = request_rows(ctx.log())
        return len(rows) == 2 and all(r.state == "answered" for r in rows)

    run_until(ctx, answered)


@then(parsers.parse('each request was answered once, by "{who}" as a simulated person'))
def answered_once(ctx: Ctx, who: str) -> None:
    log = ctx.log()
    for row in request_rows(log):
        assert (row.answered_by, row.answerer, row.answerer_digest) == (
            "simulated_person",
            who,
            DIGEST,
        )
        assert len(answers_to(log, row.seq)) == 1


@then("the run's log checks clean")
def checks_clean(ctx: Ctx) -> None:
    assert check(ctx.log()) == ()


# --- B084.1 ----------------------------------------------------------------------------------


@given(parsers.parse('the workspace has a persona whose routes name "{route}"'))
def plugins_persona(ctx: Ctx, route: str) -> None:
    # `habitat validate` reads the workspace's packs by their relative source (`../../packs`).
    placed = ctx.tmp / "ws" / "commerce-demo"
    shutil.copytree(ctx.root, placed)
    (ctx.tmp / "packs").symlink_to(REFERENCE.parents[1] / "packs")
    ctx.root = placed
    folder = ctx.root / "personas"
    folder.mkdir(exist_ok=True)
    persona = {
        "version": 0,
        "name": "desk_reviewer",
        "title": "A reviewer who would approve plugins",
        "role": "person.desk_reviewer",
        "routes": ["review_desk", route],
        "prompt": "You review the desk's cases.",
    }
    (folder / "desk_reviewer.yaml").write_text(yaml.safe_dump(persona), encoding="utf-8")


@when("habitat validate runs on the workspace")
def validate(ctx: Ctx) -> None:
    ctx.result = ctx.cli("validate", str(ctx.root))


@then(parsers.parse('it fails on the personas stage naming the persona\'s file and "{field}"'))
def fails_on_personas(ctx: Ctx, field: str) -> None:
    assert ctx.result is not None
    assert ctx.result.exit_code == 2, ctx.result.output
    assert "FAIL  personas" in ctx.result.output
    lines = [
        line for line in ctx.result.output.splitlines() if "personas/desk_reviewer.yaml" in line
    ]
    assert any(field in line for line in lines), ctx.result.output


# --- B084.10, B084.2: model mode against a stand-in gateway ------------------------------------

KEY = "virtual-key-for-person-reviewer"  # pragma: allowlist secret


class StandIn:
    """An OpenAI-compatible server in the gateway's place: it records each call and answers
    by the persona the system message plays."""

    def __init__(self, answer: Callable[[str], str]) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str]] = []

    def app(self) -> FastAPI:
        app = FastAPI()

        @app.post("/v1/chat/completions")
        async def complete(request: Request) -> dict[str, object]:  # pyright: ignore[reportUnusedFunction]
            body = await request.json()
            self.calls.append((str(body["model"]), request.headers.get("authorization", "")))
            system = str(body["messages"][0]["content"])
            return {
                "choices": [{"message": {"role": "assistant", "content": self.answer(system)}}],
                "usage": {"prompt_tokens": 400, "completion_tokens": 30,
                          "prompt_tokens_details": {"cached_tokens": 0}},
            }  # fmt: skip

        return app


def stand_in(ctx: Ctx, answer: Callable[[str], str]) -> None:
    ctx.server = StandIn(answer)
    serving_app = serving(ctx.server.app())
    url = serving_app.__enter__()
    ctx.servers.append(serving_app)
    keys = ctx.data / "dev" / "gateway" / "keys.json"
    keys.parent.mkdir(parents=True, exist_ok=True)
    roles = ("person.desk_reviewer", "person.gate_approver", "person.desk_checker")
    keys.write_text(json.dumps({role: f"{KEY}-{role}" for role in roles}), encoding="utf-8")
    ctx.environ = {**ctx.environ, "HABITAT_GATEWAY_URL": url}


@given("a handed-off episode with its request in the same run")
def handed_off_too(ctx: Ctx) -> None:
    episode(ctx, "1", "fail", True)
    assert request_on(ctx.log(), "episode") >= 0


@given(
    parsers.re(
        r"an OpenAI-compatible server standing in for the gateway, answering the desk reviewer "
        r'"(?P<desk>[a-z_]+)" and the gate approver "(?P<gate>[a-z_]+)"'
    )
)
def stand_in_verdicts(ctx: Ctx, desk: str, gate: str) -> None:
    def answer(system: str) -> str:
        word = gate if "decide whether a change goes live" in system else desk
        return f'Here is my answer: {{"verdict": "{word}", "note": "Read the record: {word}."}}'

    stand_in(ctx, answer)


@given(
    parsers.re(
        r'an OpenAI-compatible server standing in for the gateway, answering "(?P<text>[^"]+)"'
    )
)
def stand_in_text(ctx: Ctx, text: str) -> None:
    stand_in(ctx, lambda system: text)


@when("the person job ticks once in model mode")
def model_tick(ctx: Ctx) -> None:
    ctx.result = ctx.cli(
        "person", "serve", "--once", "--workspace", str(ctx.root), "--run", RUN, "--profile",
        "local",
    )  # fmt: skip
    assert ctx.result.exit_code == 0, ctx.result.output


@then("each call named its persona's own role as the model, with that role's key")
def calls_named(ctx: Ctx) -> None:
    assert ctx.server is not None
    assert ctx.server.calls, "no call reached the stand-in gateway"
    roles = {model for model, _ in ctx.server.calls}
    assert roles == {"person.desk_reviewer", "person.gate_approver"}, roles
    assert all(key == f"Bearer {KEY}-{model}" for model, key in ctx.server.calls)


def digests(ctx: Ctx) -> dict[str, str]:
    from habitat_control.shell.persons import chosen_personas, route_of

    workspace = ctx.settings().workspace
    return {
        p.actor_id: persona_digest(p, route_of(workspace, "local", p.role))
        for p in chosen_personas(ctx.root, workspace, ())
    }


@then(
    parsers.parse(
        'the decision is approved by "{gate}" and the episode reviewed "{verdict}" by "{desk}", '
        "each with its persona's digest"
    )
)
def answered_by_personas(ctx: Ctx, gate: str, verdict: str, desk: str) -> None:
    log = ctx.log()
    found = digests(ctx)
    rows = {r.subject.kind: r for r in request_rows(log)}
    decision, handoff = rows["decision"], rows["episode"]
    assert (decision.state, decision.answer, decision.answerer) == (
        "answered",
        "ArtefactPromoted",
        gate,
    )
    assert (handoff.state, handoff.verdict, handoff.answerer) == ("answered", verdict, desk)
    for row in (decision, handoff):
        assert row.answered_by == "simulated_person"
        assert row.answerer_digest == found[str(row.answerer)]
    assert found[gate] != found[desk]
    answered = [a for a in read_attempts(ctx.path().parent) if a.outcome == "answered"]
    assert {a.answerer for a in answered} == {gate, desk}
    assert all(a.usage is not None and a.usage.input_tokens == 400 for a in answered)


@then("the handoff's request is open")
def handoff_open(ctx: Ctx) -> None:
    (row,) = [r for r in request_rows(ctx.log()) if r.subject.kind == "episode"]
    assert row.state == "open"
    assert not [e for e in ctx.log() if e.actor.kind == "simulated_person"]


@then(parsers.parse("the attempt is recorded as unparsed, saying the answer holds {what}"))
def unparsed(ctx: Ctx, what: str) -> None:
    (attempt,) = read_attempts(ctx.path().parent)
    assert attempt.outcome == "unparsed"
    assert attempt.reason == f"the answer holds {what}"
    assert attempt.answerer == "person.desk_reviewer"


@then(
    parsers.parse(
        'the answered attempt names the role "{role}" and the profile "{profile}", beside its usage'
    )
)
def attempt_role_profile(ctx: Ctx, role: str, profile: str) -> None:
    """Design note 093 (B093.9): a model-mode attempt can be priced from the attempts file."""
    answered = [a for a in read_attempts(ctx.path().parent) if a.outcome == "answered"]
    assert answered
    for found in answered:
        assert (found.role, found.profile) == (role, profile)
        assert found.usage is not None
        assert found.usage.input_tokens == 400


# --- The desk's scripted model answers its personas (notes 075 and 084) ----------------------


@pytest.mark.checkout
def test_the_desk_script_answers_its_personas(tmp_path: Path) -> None:
    """On the `test` profile the library desk's scripted model answers the desk's personas:
    the gate approver approves a recommendation, the desk reviewer reviews a handed-off case
    as rework, each a verdict the parser reads (note 084, decision 6)."""
    import importlib.util

    from habitat_core.problems import Problem
    from habitat_core.simulated import (
        needed_trace,
        person_request,
        persona_problems,
        verdict,
        view_of,
    )

    from habitat_control.shell.store import TrajectoryStore

    repo = REFERENCE.parents[1]
    spec = importlib.util.spec_from_file_location(
        "scripted_rules", repo / "gateway" / "scripted" / "rules.py"
    )
    assert spec is not None
    assert spec.loader is not None
    rules = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rules)
    document = json.loads((repo / "fixtures/library-desk/scripted/replies.json").read_text())
    personas = {}
    for name in ("desk_reviewer", "gate_approver"):
        path = repo / "fixtures" / "library-desk" / "personas" / f"{name}.yaml"
        found = persona_problems(
            path.name,
            yaml.safe_load(path.read_text()),
            ("person.desk_reviewer", "person.gate_approver"),
        )
        assert not isinstance(found, tuple), found
        personas[name] = found

    ctx = Ctx(tmp_path)
    episode(ctx, "1", "fail", True)
    recommendation_waits(ctx)
    log = ctx.log()
    for kind, name, expected in (("decision", "gate_approver", "approve"),
                                 ("episode", "desk_reviewer", "rework")):  # fmt: skip
        request_seq = request_on(log, kind)
        trace = needed_trace(log, request_seq)
        archive = (
            None
            if trace is None
            else TrajectoryStore(ctx.path().parent / "trajectories").read(trace)
        )
        archives = {} if trace is None or archive is None else {trace: archive}
        view = view_of(log, request_seq, archives, {})
        assert not isinstance(view, Problem), view
        request = person_request(personas[name], "sha256:test", view)
        reply = rules.completion(
            document,
            {"model": "fake-model", "messages": [m.model_dump() for m in request.messages]},
        )
        text = str(reply["choices"][0]["message"]["content"])
        parsed = verdict(text, kind)
        assert not isinstance(parsed, str), (parsed, text)
        assert f'"verdict": "{expected}"' in text


# --- Note 122 §3: a panel of two on the desk ------------------------------------------------


@given(parsers.parse('a second persona "{name}" on the review desk'))
def second_persona(ctx: Ctx, name: str) -> None:
    folder = ctx.root / "personas"
    persona = {
        "version": 0, "name": name, "title": "A second reviewer on the desk",
        "role": f"person.{name}", "routes": ["review_desk"],
        "prompt": "You check the desk's cases a second time.",
    }  # fmt: skip
    (folder / f"{name}.yaml").write_text(yaml.safe_dump(persona), encoding="utf-8")
    models = ctx.root / "models.yaml"
    text = models.read_text(encoding="utf-8")
    models.write_text(
        text.replace(
            "  - person.gate_approver\n", f"  - person.gate_approver\n  - person.{name}\n"
        ),
        encoding="utf-8",
    )


@given(
    parsers.re(
        r"an OpenAI-compatible server standing in for the gateway, answering the desk reviewer "
        r'"(?P<desk>[a-z_]+)" and the desk checker "(?P<checker>[a-z_]+)"'
    )
)
def stand_in_panel(ctx: Ctx, desk: str, checker: str) -> None:
    def answer(system: str) -> str:
        word = checker if "a second time" in system else desk
        return f'{{"verdict": "{word}", "note": "Read the record: {word}."}}'

    stand_in(ctx, answer)


@then("the handoff's request is still open for a real person")
def open_for_person(ctx: Ctx) -> None:
    rows = {r.subject.kind: r for r in request_rows(ctx.log())}
    row = rows["episode"]
    assert row.state == "open"
    assert "human" in row.answerers


@then(
    parsers.parse(
        'the panel\'s split records "{a}" as "{va}" and "{b}" as "{vb}", each answer with its '
        "persona's digest"
    )
)
def split_recorded(ctx: Ctx, a: str, va: str, b: str, vb: str) -> None:
    log = ctx.log()
    (split,) = [e.payload for e in log if isinstance(e.payload, PanelSplit)]
    assert split.verdicts == {a: va, b: vb}
    found = digests(ctx)
    answers = [e for e in log if isinstance(e.payload, PanelAnswered)]
    assert {e.actor.id for e in answers} == {f"person.{a}", f"person.{b}"}
    assert all(e.actor.digest == found[e.actor.id] for e in answers)


@then(parsers.parse('the episode is reviewed "{verdict}" by "{actor}" for the panel'))
def panel_reviewed(ctx: Ctx, verdict: str, actor: str) -> None:
    rows = {r.subject.kind: r for r in request_rows(ctx.log())}
    handoff = rows["episode"]
    assert (handoff.state, handoff.verdict, handoff.answerer) == ("answered", verdict, actor)
