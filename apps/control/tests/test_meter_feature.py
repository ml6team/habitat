"""Step definitions for features/meter.feature (design note 103). Offline: the env, rollout and
grader are the fakes of the lab tests; a stand-in for the gateway and the collector writes the
usage stream as OTLP JSON lines, one record per model call, tagged with the meter header of
the endpoint the call was made on. The meter's clock is fixed and its waits advance it, so no
test sleeps. No model is called."""

import dataclasses
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.domain import Message, TaskRef
from habitat_core.episodes import EpisodeRecord, EpisodeSummary, Usage
from habitat_core.events import (
    Actor,
    ExperimentStarted,
    LabInterrupted,
    LabMeasured,
    LabStepped,
    LabStopped,
    Log,
    PersonRequested,
)
from habitat_core.gate import MeteredUsage
from habitat_core.jobs import JobSubmitted, PersonJob, make_job
from habitat_core.jsonl import Loaded, load
from habitat_core.lab import lab_state
from habitat_core.lab_report import METER_PARTIAL, lab_report, render_text
from habitat_core.learning import ContextResult, ProposedContext
from habitat_core.meter import Family, covered, fold, purpose_of, role_family, usage_records
from habitat_core.reward import RewardPolicy
from habitat_core.simulated import PersonaAnswerer, Voice, persona_digest
from habitat_core.traces import METER_HEADER, SEALED_HEADER, sealed_endpoint
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control import cli
from habitat_control.lab_cli import _run_seed, campaign_spent
from habitat_control.shell.gate import sealed_request
from habitat_control.shell.improve import improve_context
from habitat_control.shell.jobs import Ledger, create_jobs_app
from habitat_control.shell.jobstore import job_store
from habitat_control.shell.judges import read_rubrics
from habitat_control.shell.lab import (
    LabInterruptedError,
    LabRefusedError,
    LabRunner,
    LoadedLab,
    costing,
    load_layers,
    spec_file,
)
from habitat_control.shell.lab_stack import PERSON_CALL, LabLearners, StackExecutor
from habitat_control.shell.meter import EVERYTHING, Cap, RunMeter, Units, episode_tag
from habitat_control.shell.people import load_routing
from habitat_control.shell.persons import (
    Mind,
    budget_stop,
    chosen_personas,
    model_complete,
    read_attempts,
    route_of,
    tick,
)
from habitat_control.shell.runner import (
    MeterRefusedError,
    Settings,
    archive_witness,
    ensure_run,
    manifest,
    resolve,
    resolve_context,
    run_episode,
    tagged,
)

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("meter.feature")

SPEC = "layers-retail"
RUN = f"exp-{SPEC}-layers-s0"
STUB = {"FAKE_LLM_BASE_URL": "http://stub:8080"}
USD_PER_EUR = 1.10
BETTER = "Follow the policy. Quote order ids with their #."
BUDGET_BODY = (
    '{"error":{"message":"Budget exceeded","type":"rate_limit_error","code":"budget_exceeded"}}'
)


# --- The gateway and the collector, standing in ------------------------------------------


class Clock:
    """The meter's clock: fixed, and advanced by the meter's waits."""

    def __init__(self) -> None:
        self.at = datetime.now(UTC)

    def now(self) -> datetime:
        return self.at

    def sleep(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)


def _attribute(key: str, value: object) -> dict[str, Any]:
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    return {"key": key, "value": {"stringValue": str(value)}}


class Stream:
    """The usage stream as the collector writes it: one OTLP JSON line per call."""

    def __init__(self, path: Path, clock: Clock) -> None:
        self.path = path
        self.clock = clock
        self.count = 0
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    def emit(
        self,
        *,
        tag: str | None,
        role: str,
        model: str,
        uncached: int = 0,
        cached: int = 0,
        output: int = 0,
        status: int = 200,
    ) -> None:
        self.count += 1
        nanos = int(self.clock.now().timestamp() * 1e9)
        attributes = [
            _attribute("habitat.role", role),
            _attribute("gen_ai.request.model", model),
            _attribute("gen_ai.usage.input_tokens", uncached + cached),
            _attribute("gen_ai.usage.cache_read.input_tokens", cached),
            _attribute("gen_ai.usage.output_tokens", output),
            _attribute("http.status", status),
        ]
        if tag is not None:
            attributes.append(_attribute("habitat.meter", tag))
        span = {
            "spanId": f"{self.count:016x}",
            "startTimeUnixNano": str(nanos),
            "endTimeUnixNano": str(nanos),
            "attributes": attributes,
        }
        line = {"resourceSpans": [{"scopeSpans": [{"spans": [span]}]}]}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")

    def records(self) -> list[Any]:
        found: list[Any] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            found.extend(usage_records(json.loads(line)))
        return found


def _tag(endpoint: dict[str, Any]) -> str | None:
    headers = (endpoint.get("params") or {}).get("extra_headers") or {}
    found = headers.get(METER_HEADER)
    return str(found) if found is not None else None


class Gateway(FakeServices):
    """The fakes, and every model call the rollout and the customer made written to the
    stream with its endpoint's tag; a work unit in `costly` costs that many tokens a call."""

    def __init__(self, stream: Stream | None = None) -> None:
        super().__init__()
        self.stream = stream
        self.costly: dict[str, tuple[int, int, int]] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        response = super().handle(request)
        if self.stream is None or request.url.path != "/episodes":
            return response
        body = json.loads(request.content)
        models = body["models"]
        if response.status_code != 200:
            # Calls made before the rollout failed: one per module.
            for module, endpoint in models.items():
                self.stream.emit(
                    tag=_tag(endpoint), role=f"agent.{body['agent']['id']}.{module}",
                    model="stub-agent", uncached=50, output=5,
                )  # fmt: skip
            return response
        for usage in response.json()["usage"]:
            module = usage["role"].rsplit(".", 1)[-1]
            tag = _tag(models[module])
            work = tag.split("/")[1] if tag else ""
            # A step's round id ends in its run's instance (B137.16).
            size = next((v for k, v in self.costly.items() if work.startswith(k)), None)
            for _ in range(usage["calls"]):
                uncached, cached, output = size or (
                    (usage["input_tokens"] - usage.get("cached_input_tokens", 0)) // usage["calls"],
                    usage.get("cached_input_tokens", 0) // usage["calls"],
                    usage["output_tokens"] // usage["calls"],
                )
                self.stream.emit(
                    tag=tag, role=usage["role"], model="stub-agent", uncached=uncached,
                    cached=cached, output=output,
                )  # fmt: skip
        return response


def better_learner(request: Any, token: str) -> ContextResult:
    """One job episode, then better instructions as the round's best."""
    candidate = request.active.model_copy(
        update={"instructions": {**request.active.instructions, "resolve": BETTER}}
    )
    with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
        body = {
            "department": "retail",
            "task_id": "1",
            "context": candidate.model_dump(mode="json"),
        }
        response = http.post(
            "/jobs/episodes", json=body, headers={"authorization": f"Bearer {token}"}
        )
        assert response.status_code == 200, response.text
    return ContextResult(
        candidates=(
            ProposedContext(
                instructions={"resolve": request.active.instructions["resolve"]}, parents=()
            ),
            ProposedContext(instructions={"resolve": BETTER}, parents=(0,), validation=1.0),
        ),
        best=1,
        episodes=1,
    )


def passes_with_better(resolve: str, department: str, task: str) -> tuple[Any, bool]:
    del department, task
    return ("pass" if resolve == BETTER else "fail"), False


# --- The context ------------------------------------------------------------------------


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.clock = Clock()
        self.stream: Stream | None = Stream(tmp / "usage" / "usage.jsonl", self.clock)
        self.fakes = Gateway(self.stream)
        self.fakes.behaviour = passes_with_better
        self.profile = "stub"
        self.eur = 8.0
        self.measure = False
        self.meter: RunMeter | None = None
        self.loaded: LoadedLab | None = None
        self.error: BaseException | None = None
        self.result: Any = None
        self.values: dict[str, Any] = {}
        self.ended: tuple[EpisodeSummary, EpisodeRecord] | None = None
        self.witness: dict[str, int] = {}

    def settings(self, **changes: Any) -> Settings:
        found = settings_for(self.root, self.data)
        environ = dict(STUB)
        if self.stream is not None:
            environ["HABITAT_USAGE_STORE"] = str(self.stream.path)
        return dataclasses.replace(
            found, **{"profile": self.profile, "environ": environ, "judges": None, **changes}
        )

    def run_meter(self, account: str = RUN, caps: tuple[Cap, ...] = ()) -> RunMeter:
        run_dir = self.data / account
        since = self.clock.now() - timedelta(seconds=1)
        found = RunMeter.open(
            run_dir, account, self.stream.path if self.stream else None,
            self.settings().workspace.prices, since=since, now=self.clock.now,
            sleep=self.clock.sleep, stopped=lambda: budget_stop(run_dir, since),
        )  # fmt: skip
        found.caps = caps
        return found

    def metered(self) -> Settings:
        """Settings carrying the run's meter, made once."""
        if self.meter is None:
            self.meter = self.run_meter()
        return self.settings(meter=self.meter)

    def spec(self, layers: dict[str, Any] | None = None) -> LoadedLab:
        data = {
            "version": 0, "kind": "layers", "profile": self.profile, "agent": "gus",
            "departments": ["retail"], "seeds": [0], "budget": {"eur": self.eur},
            "panel": {"tasks": 2, "repeats": 1},
            "layers": layers or {"prompt": {"budget": 6, "minibatch": 2, "validation_limit": 1}},
            "priors": {"episode_usd": 0.01, "episode_tokens": 1_000, "round_tokens": 100},
            "measure": self.measure,
        }  # fmt: skip
        path = spec_file(self.root, "constitution", SPEC)
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        settings = self.settings()
        found = load_layers(path, SPEC, models=settings.workspace.models, profile=settings.profile)
        assert isinstance(found, LoadedLab), found
        self.loaded = found
        return found

    def runner(self) -> LabRunner:
        settings = self.metered()
        loaded = self.loaded or self.spec()
        executor = StackExecutor(
            settings=settings, services=REGISTRY, run_id=RUN, spec=loaded.spec, seed=0,
            learners=LabLearners(
                context=lambda _: better_learner, harness=lambda _: better_learner,  # type: ignore[arg-type,return-value]
                searcher=lambda *_: (_ for _ in ()).throw(AssertionError("no search")),  # type: ignore[arg-type]
            ),
            client=self.fakes.client,
        )  # fmt: skip
        return LabRunner(
            store=ensure_run(settings, RUN, 0), loaded=loaded, seed=0, executor=executor,
            metering=self.meter,
        )  # fmt: skip

    def run(self) -> None:
        try:
            self.result = self.runner().run()
        except (LabInterruptedError, MeterRefusedError) as error:
            self.error = error

    def log(self, run: str = RUN) -> Log:
        path = self.data / run / "events.jsonl"
        if not path.is_file():
            return ()
        found = load(path.read_text(encoding="utf-8"))
        assert isinstance(found, Loaded), found
        return found.log

    def steps(self) -> list[LabStepped]:
        return [e.payload for e in self.log() if isinstance(e.payload, LabStepped)]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def usd(eur: float) -> float:
    return round(eur * USD_PER_EUR, 9)


def output_tokens_for(dollars: float, per_million: float = 9.90) -> int:
    """Output tokens of `stub-text` (priced as gemini-3.5-flash) that cost `dollars`."""
    return round(dollars / per_million * 1_000_000)


# --- B103.1: tags --------------------------------------------------------------------------


@given(parsers.parse('a layers run "{run}"'))
def a_layers_run(ctx: Ctx, run: str) -> None:
    assert run == RUN
    ctx.spec()


@when(
    parsers.parse(
        'control builds the endpoints of panel episode "{episode}", of round "{round_id}"\'s '
        'reflection and of a customer simulator for "{other}"'
    )
)
def builds_endpoints(ctx: Ctx, episode: str, round_id: str, other: str) -> None:
    assert other == episode
    settings = ctx.settings()
    run_episode(
        settings, REGISTRY, department="retail", task_id="7", agent="gus", seed=0, run_id=RUN,
        client=ctx.fakes.client, round_id="panel", episode_id=episode, with_baselines=False,
    )  # fmt: skip
    ctx.values["agent"] = ctx.fakes.rollouts[-1]["models"]
    ctx.values["customer"] = list(ctx.fakes.sessions.values())[-1]["customer_model"]
    seen: list[Any] = []

    def capture(request: Any, token: str) -> ContextResult:
        del token
        seen.append(request.reflection)
        found = ProposedContext(instructions=dict(request.active.instructions), parents=())
        return ContextResult(candidates=(found,), best=0, episodes=0)

    from habitat_core.improvers import GepaConfig

    improve_context(
        settings, REGISTRY, agent="gus", run_id=RUN, learner=capture, budget=6,
        validation_limit=1, seed=0, round_id=round_id, client=ctx.fakes.client,
        config=GepaConfig(minibatch=2, validation_limit=1),
    )  # fmt: skip
    ctx.values["reflection"] = seen[0].model_dump(mode="json")
    ctx.values["plain"] = resolve(settings, "agent.gus.resolve").model_dump(mode="json")


@then(parsers.parse("the agent's and the customer's endpoints send the tag \"{tag}\""))
def agent_customer_tags(ctx: Ctx, tag: str) -> None:
    models: dict[str, Any] = ctx.values["agent"]
    assert models
    assert {_tag(m) for m in models.values()} == {tag}
    assert _tag(ctx.values["customer"]) == tag


@then(parsers.parse('the reflection endpoint sends the tag "{tag}"'))
def reflection_tag(ctx: Ctx, tag: str) -> None:
    assert _tag(ctx.values["reflection"]) == tag


@then("each endpoint keeps the headers it already sent")
def keeps_headers(ctx: Ctx) -> None:
    plain = ctx.values["plain"]
    resolved = ctx.values["agent"]["resolve"]
    others = {k: v for k, v in resolved["params"].items() if k != "extra_headers"}
    assert others == plain["params"]
    sealed = sealed_endpoint(resolve(ctx.settings(), "agent.gus.resolve"))
    both = tagged(sealed, "a/b/-").params["extra_headers"]
    assert both == {SEALED_HEADER: "true", METER_HEADER: "a/b/-"}  # type: ignore[comparison-overlap]


# --- B103.1: untagged calls ------------------------------------------------------------------


@given("a budgeted layers run")
def budgeted_run(ctx: Ctx) -> None:
    ctx.eur = 50.0
    ctx.spec()


@given(
    parsers.parse(
        'the usage stream gains an untagged model call of role "{role}" that the gateway answered'
    )
)
def untagged_answered(ctx: Ctx, role: str) -> None:
    assert ctx.stream is not None
    ctx.stream.emit(tag=None, role=role, model="stub-text", uncached=100, output=10)


@given(
    parsers.parse(
        "the usage stream gains an untagged model call that the gateway refused with {status:d}"
    )
)
def untagged_refused(ctx: Ctx, status: int) -> None:
    assert ctx.stream is not None
    ctx.stream.emit(tag=None, role="agent.gus.resolve", model="stub-agent", status=status)


@when("the run next admits work")
def next_admits(ctx: Ctx) -> None:
    ctx.run()


@then(parsers.parse('the run is interrupted for a defect naming the role "{role}"'))
def defect(ctx: Ctx, role: str) -> None:
    assert isinstance(ctx.error, LabInterruptedError), ctx.error
    (found,) = [e.payload for e in ctx.log() if isinstance(e.payload, LabInterrupted)]
    assert found.reason == "defect"
    assert role in found.text


@then("no further work starts")
def no_work(ctx: Ctx) -> None:
    assert ctx.fakes.sessions == {}
    assert ctx.fakes.rollouts == []


@then("the work is admitted")
def admitted_work(ctx: Ctx) -> None:
    assert ctx.error is None, ctx.error
    assert ctx.fakes.sessions


@then(parsers.parse("the run's report names {n:d} refused unattributed call"))
def names_refused(ctx: Ctx, n: int) -> None:
    report = lab_report(ctx.log())
    assert report is not None
    assert report.refused_unattributed == n
    assert f"{n} refused unattributed call during the run" in render_text(report)


# --- B103.1: the sealed judges and the simulated person -------------------------------------


@dataclasses.dataclass(frozen=True)
class HostedJudges:
    """A judge host whose sealed judges are the grader's endpoints (not scripted)."""

    rubrics: Any
    host: str = "langfuse"

    def judge(self, views: Any) -> Any:
        raise AssertionError("the run's episodes are not judged here")


@given(parsers.parse('a layers run "{run}" with judging and the simulated person on'))
def judging_and_person(ctx: Ctx, run: str) -> None:
    assert run == RUN
    ctx.profile = "local"
    rubrics = read_rubrics(ctx.root, ctx.settings().workspace)
    ctx.values["judges"] = HostedJudges(rubrics=rubrics)


def handed_off_episode(ctx: Ctx, episode: str, settings: Settings | None = None) -> int:
    """A panel episode the agent handed off, whose request a person answers."""
    ctx.fakes.behaviour = lambda resolve, department, task: ("fail", True)
    run_episode(
        settings or ctx.settings(), REGISTRY, department="retail", task_id="7", agent="gus",
        seed=0, run_id=RUN, client=ctx.fakes.client, round_id="panel", episode_id=episode,
        with_baselines=False,
    )  # fmt: skip
    found = [
        e.seq
        for e in ctx.log()
        if isinstance(e.payload, PersonRequested) and e.payload.subject.id == episode
    ]
    assert found, "the handoff raised no request"
    return found[-1]


class PersonGateway:
    """The gateway in the simulated person's path: it records each call's headers, answers
    with a verdict or a spent budget, and writes the call to the stream with its tag."""

    def __init__(self, stream: Stream | None, spent: bool = False) -> None:
        self.stream = stream
        self.spent = spent
        self.calls: list[dict[str, str]] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(dict(request.headers))
        if self.spent:
            return httpx.Response(429, text=BUDGET_BODY)
        if self.stream is not None:
            self.stream.emit(
                tag=request.headers.get(METER_HEADER), role="person.desk_reviewer",
                model="stub-person", uncached=6_000, output=800,
            )  # fmt: skip
        answer = '{"verdict": "rework", "note": "A person had to step in."}'
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": answer}}],
                "usage": {"prompt_tokens": 6_000, "completion_tokens": 800},
            },
        )


def person_tick(ctx: Ctx, gateway: PersonGateway) -> Any:
    settings = ctx.settings()
    workspace = settings.workspace
    chosen = chosen_personas(ctx.root, workspace, ())
    endpoints = {p.role: resolve(settings, p.role) for p in chosen}
    voices = tuple(
        Voice(persona=p, digest=persona_digest(p, route_of(workspace, settings.profile, p.role)))
        for p in chosen
    )
    mind = Mind(
        personas={p.name: p for p in chosen},
        complete=model_complete(endpoints, client=gateway.client),
        profile=settings.profile,
    )
    run_dir = ctx.data / RUN
    return tick(
        run_dir, ensure_run(settings, RUN), PersonaAnswerer(voices=voices),
        load_routing(ctx.root / "constitution"), mind,
    )  # fmt: skip


@when(
    parsers.parse(
        "control builds the sealed measurement's request and the simulated person asks about "
        'panel episode "{episode}"'
    )
)
def sealed_and_person(ctx: Ctx, episode: str) -> None:
    settings = ctx.settings(judges=ctx.values["judges"])
    owner = manifest(settings, "gus")
    with ctx.fakes.client() as http:
        active = resolve_context(settings, REGISTRY, ensure_run(settings, RUN), "gus", http)
    assert active is not None
    body = sealed_request(
        settings, REGISTRY, owner, active, active, "measure", meter=episode_tag(RUN, "measure")
    )
    ctx.values["sealed"] = body
    handed_off_episode(ctx, episode)
    gateway = PersonGateway(ctx.stream)
    person_tick(ctx, gateway)
    ctx.values["person"] = gateway.calls


@then(parsers.parse('the judges\' endpoints send the tag "{tag}"'))
def judges_tag(ctx: Ctx, tag: str) -> None:
    body = ctx.values["sealed"]
    endpoints = body["judges"]["endpoints"]
    assert endpoints
    assert {_tag(e) for e in endpoints.values()} == {tag}
    assert body["meter"] == tag
    assert {_tag(e) for e in body["models"].values()} == {tag}


@then(parsers.parse('the simulated person\'s call sends the tag "{tag}"'))
def person_tag(ctx: Ctx, tag: str) -> None:
    calls: list[dict[str, str]] = ctx.values["person"]
    assert calls
    assert {c.get(METER_HEADER) for c in calls} == {tag}


# --- B103.5: the simulated person on a spent budget ----------------------------------------


@given("a layers run with the simulated person on")
def person_on(ctx: Ctx) -> None:
    ctx.profile = "local"
    ctx.spec()


@given("a simulated person's model call that the gateway answers 429 with the budget marker")
def person_spent(ctx: Ctx) -> None:
    ctx.values["gateway"] = PersonGateway(ctx.stream, spent=True)


@when("the person answers the episode's request")
def person_answers(ctx: Ctx) -> None:
    handed_off_episode(ctx, "ep1")
    handed_off_episode(ctx, "ep2")
    ctx.result = person_tick(ctx, ctx.values["gateway"])


@then("the call was not retried")
def not_retried(ctx: Ctx) -> None:
    assert len(ctx.values["gateway"].calls) == 1


@then(parsers.parse('the attempt is recorded as "{outcome}" and no answer is'))
def attempt_recorded(ctx: Ctx, outcome: str) -> None:
    (attempt,) = read_attempts(ctx.data / RUN)
    assert attempt.outcome == outcome
    assert attempt.role == "person.desk_reviewer"
    assert not [e for e in ctx.log() if e.actor.kind == "simulated_person"]


@then(parsers.parse("the run's next episode is refused with \"{cause}\" naming the person's role"))
def next_refused(ctx: Ctx, cause: str) -> None:
    sessions = len(ctx.fakes.sessions)
    with pytest.raises(MeterRefusedError) as refused:
        run_episode(
            ctx.metered(), REGISTRY, department="retail", task_id="7", agent="gus", seed=0,
            run_id=RUN, client=ctx.fakes.client, round_id="panel", with_baselines=False,
        )  # fmt: skip
    assert refused.value.admission.cause == cause
    assert "person.desk_reviewer" in str(refused.value)
    assert len(ctx.fakes.sessions) == sessions


# --- B103.16: the simulated person in an episode's estimate -------------------------------


@when("a panel episode is admitted")
def panel_admitted(ctx: Ctx) -> None:
    # The person's model is priced as the larger model in this workspace.
    prices = ctx.root / "prices.yaml"
    table = yaml.safe_load(prices.read_text(encoding="utf-8"))
    table["priced_as"]["stub-person"] = "gemini-3.5-flash"
    prices.write_text(yaml.safe_dump(table), encoding="utf-8")
    ctx.profile = "stub"
    settings = ctx.settings()
    person = PersonJob(runs=(RUN,))
    job = make_job(
        person, workspace=settings.workspace, workspace_path=str(ctx.root), profile="stub",
        direct=True, salt="meter",
    )  # fmt: skip
    job_store(ctx.data).append(
        JobSubmitted(job=job), Actor(kind="human", id="jonas"), datetime.now(UTC)
    )
    runner = ctx.runner()
    plan = runner.executor.plan()
    state = lab_state(ctx.log())
    found = costing(runner.spec, plan, state, runner.spent(state))
    runner.arm(found)
    ctx.values["people_usd"] = plan.people_usd
    assert ctx.meter is not None
    assert ctx.meter.admit("panel", "ep0").admitted
    ctx.values["estimate"] = ctx.meter._works["ep0"].estimate_usd  # pyright: ignore[reportPrivateUsage]
    handed_off_episode(ctx, "ep1", ctx.metered())


@then("its estimate includes the simulated person's call")
def estimate_includes(ctx: Ctx) -> None:
    person = 6_000 * 1.65 / 1e6 + 800 * 9.90 / 1e6
    assert PERSON_CALL == (6_000, 800)
    assert ctx.values["people_usd"] == pytest.approx(person)
    assert ctx.values["estimate"] == pytest.approx(0.01 + person)


@then("after the person answered, the run's spend holds the call under the episode's tag")
def person_spend(ctx: Ctx) -> None:
    person_tick(ctx, PersonGateway(ctx.stream))
    assert ctx.meter is not None
    rows = [r for r in ctx.meter.metered().rows if r.role == "person.desk_reviewer"]
    assert [(r.work, r.episode) for r in rows] == [("panel", "ep1")]
    assert ctx.meter.total().by_family.get("people", 0.0) > 0


# --- B103.3: where the meter runs ----------------------------------------------------------


@given(parsers.parse('a layers spec with a budget of {eur:d} euros on the "{profile}" profile'))
def spec_on_profile(ctx: Ctx, eur: int, profile: str) -> None:
    ctx.eur = float(eur)
    ctx.profile = profile
    ctx.values["loaded"] = ctx.spec()


@given("no usage stream")
def no_stream(ctx: Ctx) -> None:
    ctx.stream = None
    ctx.fakes.stream = None


@when("the run starts")
def run_starts(ctx: Ctx) -> None:
    try:
        _run_seed(
            ctx.settings(), ctx.values["loaded"], SPEC, 0, plan_only=False, simulate=False,
            stopping=threading.Event(),
        )  # fmt: skip
    except LabRefusedError as error:
        ctx.error = error


@then("it is refused naming the usage stream it needs")
def refused_stream(ctx: Ctx) -> None:
    assert isinstance(ctx.error, LabRefusedError)
    assert "HABITAT_USAGE_STORE" in str(ctx.error)
    assert "usage stream" in str(ctx.error)


@then("no episode ran")
def no_episode(ctx: Ctx) -> None:
    assert ctx.fakes.sessions == {}
    assert not (ctx.data / RUN / "events.jsonl").is_file()


@when("the run finishes")
def run_finishes(ctx: Ctx) -> None:
    ctx.run()
    assert ctx.error is None, ctx.error


@then(
    "its report says the meter is partial: failed episodes and interrupted reflection are missing"
)
def partial(ctx: Ctx) -> None:
    report = lab_report(ctx.log())
    assert report is not None
    assert report.meter == "archives"
    assert METER_PARTIAL in render_text(report)
    assert "failed episodes and interrupted reflection are missing" in METER_PARTIAL


# --- B103.4: admission -----------------------------------------------------------------------


@given("a layers run whose meter reads within one episode's estimate of its cap")
def near_cap_episode(ctx: Ctx) -> None:
    ctx.eur = 3.0
    ctx.values["near"] = "episode"


@given("a layers run whose meter reads within one reflection call's estimate of its cap")
def near_cap_call(ctx: Ctx) -> None:
    ctx.values["near"] = "call"


@when("a candidate's panel is played")
def candidate_panel(ctx: Ctx) -> None:
    # The round's one episode costs far more than estimated: 2 calls of 5.1M input tokens at
    # the agent's price, past the cap of €3 once it ran.
    ctx.fakes.costly["lab-s0-1-prompt"] = (5_100_000, 0, 10)
    ctx.run()


@then("the episode that does not fit is not played")
def not_played(ctx: Ctx) -> None:
    # The baseline's two panel episodes and the round's one; none of the candidate's panel.
    assert len(ctx.fakes.sessions) == 3


@then("the step records its spend without a decision")
def spend_without_decision(ctx: Ctx) -> None:
    step = ctx.steps()[-1]
    assert step.outcome == "stopped"
    assert step.paired is None
    assert step.spend.usd > usd(3.0) * 0.9
    assert step.spend.by_purpose.get("discovery", 0.0) > 0


@then("the run stops for its budget")
def stops_for_budget(ctx: Ctx) -> None:
    stopped = [
        e.payload
        for e in ctx.log()
        if isinstance(e.payload, LabStopped) and e.payload.layer is None
    ]
    assert [s.reason for s in stopped] == ["budget"]


def jobs_client(ctx: Ctx, cap_usd: float, spent_usd: float) -> TestClient:
    """The round's job API over a run whose meter has spent `spent_usd` of `cap_usd`."""
    assert ctx.stream is not None
    ctx.stream.emit(
        tag=episode_tag(RUN, "play", "earlier"), role="reflect.gepa", model="stub-text",
        output=output_tokens_for(spent_usd),
    )  # fmt: skip
    ctx.meter = ctx.run_meter(caps=(Cap(name="run", cap=cap_usd),))
    ctx.meter.estimate_usd = 0.05
    settings = ctx.metered()
    app = create_jobs_app(
        settings, REGISTRY, run_id=RUN, agent=manifest(settings, "gus"), token="t",
        reward=RewardPolicy(version=0), ledger=Ledger(), client=ctx.fakes.client,
        round_id="lab-s0-1-prompt",
    )  # fmt: skip
    return TestClient(app, headers={"authorization": "Bearer t"})


@when("the round's learner asks for an episode within its allowance")
def asks_episode(ctx: Ctx) -> None:
    client = jobs_client(ctx, cap_usd=1.0, spent_usd=0.99)
    with ctx.fakes.client() as http:
        settings = ctx.settings()
        active = resolve_context(settings, REGISTRY, ensure_run(settings, RUN), "gus", http)
    assert active is not None
    sessions = len(ctx.fakes.sessions)
    body = {"department": "retail", "task_id": "1", "context": active.model_dump(mode="json")}
    ctx.result = client.post("/jobs/episodes", json=body)
    ctx.values["sessions"] = len(ctx.fakes.sessions) - sessions


@when("the round's learner asks to admit a reflection call")
def asks_call(ctx: Ctx) -> None:
    client = jobs_client(ctx, cap_usd=1.0, spent_usd=0.90)
    body = {"role": "reflect.gepa", "input_tokens": 100_000, "max_output_tokens": 8_192}
    ctx.result = client.post("/jobs/admit", json=body)


@then(parsers.parse('the job API answers 409 with the cause "{cause}"'))
def answers_409(ctx: Ctx, cause: str) -> None:
    assert ctx.result.status_code == 409, ctx.result.text
    assert ctx.result.json()["cause"] == cause


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert ctx.values["sessions"] == 0


@given(parsers.parse("a round whose learner reports ${learner:f} of reflection so far"))
def learner_reports(ctx: Ctx, learner: float) -> None:
    ctx.values["learner"] = learner


@given(parsers.parse("the usage stream holds ${recorded:f} of that round's reflection"))
def stream_holds(ctx: Ctx, recorded: float) -> None:
    assert ctx.stream is not None
    ctx.stream.emit(
        tag=episode_tag(RUN, "lab-s0-1-prompt"), role="reflect.gepa", model="stub-text",
        output=output_tokens_for(recorded),
    )  # fmt: skip


@when("the learner asks to admit a reflection call")
def learner_asks(ctx: Ctx) -> None:
    ctx.meter = ctx.run_meter(caps=(Cap(name="run", cap=100.0),))
    settings = ctx.metered()
    app = create_jobs_app(
        settings, REGISTRY, run_id=RUN, agent=manifest(settings, "gus"), token="t",
        reward=RewardPolicy(version=0), ledger=Ledger(), client=ctx.fakes.client,
        round_id="lab-s0-1-prompt",
    )  # fmt: skip
    client = TestClient(app, headers={"authorization": "Bearer t"})
    body = {
        "role": "reflect.gepa", "input_tokens": 1_000, "max_output_tokens": 1_000,
        "used_output_tokens": output_tokens_for(ctx.values["learner"]),
    }  # fmt: skip
    ctx.result = client.post("/jobs/admit", json=body)
    assert ctx.result.status_code == 200, ctx.result.text


@then(parsers.parse("admission counts ${learner:f} for the round's reflection"))
def counts_learner(ctx: Ctx, learner: float) -> None:
    assert ctx.meter is not None
    read = ctx.meter.read()
    assert read.works[f"{RUN}/lab-s0-1-prompt"] == pytest.approx(learner, abs=1e-5)


# --- B103.8 and B103.9: failed and interrupted work ------------------------------------------


@given("a panel episode that failed transiently twice before it was graded")
def failed_twice(ctx: Ctx) -> None:
    ctx.meter = ctx.run_meter()
    prefix = "lab-0123456789abcdef-0-"
    for attempt, ended in (("a", "failed"), ("b", "failed"), ("c", "finished")):
        episode = prefix + attempt
        assert ctx.meter.admit("panel", episode, 0.01).admitted
        if ended == "failed":
            ctx.meter.failed("panel", episode)
        else:
            ctx.meter.finished("panel", episode, 0.0001, {"agent": 2})
    ctx.values["units"] = Units(prefixes=("lab-0123456789abcdef-",))
    ctx.values["attempts"] = [prefix + a for a in "abc"]


@given("the usage stream holds the model calls of all three attempts")
def calls_of_attempts(ctx: Ctx) -> None:
    assert ctx.stream is not None
    for episode in ctx.values["attempts"]:
        for _ in range(2):
            ctx.stream.emit(
                tag=episode_tag(RUN, "panel", episode), role="agent.gus.resolve",
                model="stub-agent", uncached=1_000, output=100,
            )  # fmt: skip


@when("the step is recorded")
def step_recorded(ctx: Ctx) -> None:
    assert ctx.meter is not None
    ctx.result = ctx.meter.spend(ctx.values["units"])


@then("the step's spend holds the calls of all three attempts")
def holds_attempts(ctx: Ctx) -> None:
    per_call = 1_000 * 0.33 / 1e6 + 100 * 2.75 / 1e6
    assert ctx.result.tokens == 3 * 2 * 1_100
    assert ctx.result.usd == pytest.approx(6 * per_call, abs=1e-6)
    assert ctx.result.by_purpose == {"evaluation": pytest.approx(6 * per_call, abs=1e-6)}


@given(parsers.parse("a round's episode that ended in a harness error after {calls:d} model calls"))
def harness_error(ctx: Ctx, calls: int) -> None:
    assert ctx.stream is not None
    ctx.meter = ctx.run_meter()
    work = "lab-s0-1-prompt"
    assert ctx.meter.admit(work, "e1", 0.01).admitted
    ctx.meter.failed(work, "e1")
    for _ in range(calls):
        ctx.stream.emit(
            tag=episode_tag(RUN, work, "e1"), role="agent.gus.resolve", model="stub-agent",
            uncached=1_000, output=100,
        )  # fmt: skip
    ctx.values["units"] = Units(works=(work,))


@then(parsers.parse("the step's spend holds its {calls:d} calls"))
def holds_calls(ctx: Ctx, calls: int) -> None:
    assert ctx.result.tokens == calls * 1_100
    assert ctx.result.by_purpose.keys() == {"discovery"}


@given(parsers.parse("a round whose learner made {first:d} reflection calls and exited 75"))
def learner_exited(ctx: Ctx, first: int) -> None:
    assert ctx.stream is not None
    work = "lab-s0-1-prompt"
    meter = ctx.run_meter()
    for _ in range(first):
        assert meter.admit_call(work, 0.01, 0.0).admitted
        ctx.stream.emit(
            tag=episode_tag(RUN, work), role="reflect.gepa", model="stub-text",
            uncached=2_000, output=500,
        )  # fmt: skip
    ctx.values["units"] = Units(works=(work,))


@given(parsers.parse("whose resumed learner made {more:d} more and finished"))
def learner_resumed(ctx: Ctx, more: int) -> None:
    assert ctx.stream is not None
    # The resumed job's meter reads the run's copy and the stream from where it stopped.
    ctx.meter = ctx.run_meter()
    for _ in range(more):
        ctx.stream.emit(
            tag=episode_tag(RUN, "lab-s0-1-prompt"), role="reflect.gepa", model="stub-text",
            uncached=2_000, output=500,
        )  # fmt: skip


@then(parsers.parse("the step's reflection spend holds {calls:d} calls"))
def reflection_calls(ctx: Ctx, calls: int) -> None:
    per_call = 2_000 * 1.65 / 1e6 + 500 * 9.90 / 1e6
    assert ctx.result.tokens == calls * 2_500
    assert ctx.result.by_family == {"learners": pytest.approx(calls * per_call, abs=1e-6)}


# --- B103.11: a run's spend is the meter's -------------------------------------------------


@given("a finished layers run with a baseline, 3 steps and a sealed measurement")
def finished_run(ctx: Ctx) -> None:
    from .fake_services import sealed_summary

    ctx.eur = 50.0
    ctx.measure = True
    sealed = sealed_summary(0.70, 0.60, n=2)
    assert sealed.pooled.candidate.episodes + sealed.pooled.incumbent.episodes == 12
    aggregate = (
        MeteredUsage(
            role="agent.gus.resolve", model="stub-agent", calls=13, answered=12,
            input_tokens=12_000, output_tokens=1_200,
        ),
    )  # fmt: skip
    ctx.fakes.sealed = sealed.model_copy(update={"metered": aggregate})
    ctx.spec()


@when("its log is folded")
def log_folded(ctx: Ctx) -> None:
    ctx.run()
    assert ctx.error is None, ctx.error
    ctx.result = lab_report(ctx.log())


def expected(ctx: Ctx, step: LabStepped, rows: list[Any]) -> list[Any]:
    """The rows of a step's work units: its round, and its panel's episodes."""
    from habitat_core.lab import config_key

    del ctx
    prefixes: list[str] = []
    # A panel the run played before is reused, and spent in the step that played it.
    if step.candidate is not None and step.runs and step.reused < len(step.runs):
        prefixes.append("lab-" + config_key(step.candidate).removeprefix("sha256:")[:16])
    return [
        r
        for r in rows
        if (step.round is not None and r.work == step.round)
        or (r.episode is not None and any(r.episode.startswith(p) for p in prefixes))
    ]


@then("each step's spend is the meter's for its work units, by role family and by purpose")
def step_spends(ctx: Ctx) -> None:
    assert ctx.stream is not None
    rows = list(fold(ctx.stream.records(), ctx.settings().workspace.prices).rows)
    steps = ctx.steps()
    assert len(steps) >= 3, [(s.layer, s.outcome) for s in steps]
    for step in steps:
        mine = expected(ctx, step, rows)
        dollars = sum(r.totals.usd or 0.0 for r in mine)
        assert step.spend.usd == pytest.approx(dollars, abs=1e-6), step.layer
        purposes: dict[str, float] = {}
        for row in mine:
            key = purpose_of(row.work)
            purposes[key] = purposes.get(key, 0.0) + (row.totals.usd or 0.0)
        assert step.spend.by_purpose == pytest.approx(
            {k: v for k, v in purposes.items() if v > 0}, abs=1e-6
        )
        assert {role_family(r.role) for r in mine} <= {"agent", "customer"}
        assert step.spend.by_family.keys() <= {"episodes"}


@then("the run's total is the meter's for its account")
def total_is_meter(ctx: Ctx) -> None:
    assert ctx.stream is not None
    account = fold(ctx.stream.records(), ctx.settings().workspace.prices).account(RUN)
    (measured,) = [e.payload for e in ctx.log() if isinstance(e.payload, LabMeasured)]
    stopped = [
        e.payload
        for e in ctx.log()
        if isinstance(e.payload, LabStopped) and e.payload.layer is None
    ]
    assert stopped[-1].spend is not None
    assert stopped[-1].spend.usd == pytest.approx(
        (account.usd or 0.0) + measured.spend.usd, abs=1e-6
    )
    # The grader's aggregate, priced at the model it names: the measurement's spend.
    aggregate = 12_000 * 0.33 / 1e6 + 1_200 * 2.75 / 1e6
    assert measured.spend.usd == pytest.approx(aggregate)
    assert measured.spend.by_purpose == {"measurement": pytest.approx(aggregate)}


@then("the baseline, the steps and the measurement sum to it")
def sums(ctx: Ctx) -> None:
    (measured,) = [e.payload for e in ctx.log() if isinstance(e.payload, LabMeasured)]
    total = ctx.result.spent.usd
    parts = sum(s.spend.usd for s in ctx.steps()) + measured.spend.usd
    assert parts == pytest.approx(total, abs=1e-5)


# --- B103.13: a measurement short of its archives -------------------------------------------


@given(
    parsers.parse(
        "a sealed measurement whose aggregate holds {answered:d} answered agent calls while "
        "its arms archived {episodes:d} episodes"
    )
)
def short_measurement(ctx: Ctx, answered: int, episodes: int) -> None:
    from .fake_services import sealed_summary

    sealed = sealed_summary(0.70, 0.60, n=episodes // 6)
    assert sealed.pooled.candidate.episodes + sealed.pooled.incumbent.episodes == episodes
    arms = sealed.pooled.model_copy(
        update={
            "candidate": sealed.pooled.candidate.model_copy(update={"spend_usd": 0.5}),
            "incumbent": sealed.pooled.incumbent.model_copy(update={"spend_usd": 0.4}),
        }
    )
    aggregate = (
        MeteredUsage(
            role="agent.gus.resolve", model="stub-agent", calls=answered, answered=answered,
            input_tokens=answered * 1_000, output_tokens=answered * 100,
        ),
    )  # fmt: skip
    ctx.fakes.sealed = sealed.model_copy(update={"pooled": arms, "metered": aggregate})


@when("control's meter reads the measurement")
def meter_reads_measurement(ctx: Ctx) -> None:
    from habitat_core.lab_types import LabConfig

    lines: list[str] = []
    runner = ctx.runner()
    executor = runner.executor
    assert isinstance(executor, StackExecutor)
    executor.progress = lines.append
    with ctx.fakes.client() as http:
        settings = ctx.settings()
        active = resolve_context(settings, REGISTRY, ensure_run(settings, RUN), "gus", http)
    assert active is not None
    from habitat_core.context import context_id

    config = LabConfig(context=context_id(active))
    ctx.result = executor.measure(config, config)
    ctx.values["lines"] = lines


@then("the measurement's spend is the arms' archived spend")
def archived_spend(ctx: Ctx) -> None:
    _, spend = ctx.result
    assert spend.usd == pytest.approx(0.9)


@then("the run names the gap")
def names_gap(ctx: Ctx) -> None:
    lines: list[str] = ctx.values["lines"]
    assert any("short of its 36 archived episodes" in line for line in lines), lines
    assert any("30 answered agent calls" in line for line in lines), lines


# --- B103.12 and B103.15: budgets above the run ---------------------------------------------


def write_campaign(ctx: Ctx, eur: float) -> Any:
    from habitat_core.lab import CampaignSpec

    data = {
        "version": 0, "kind": "campaign", "budget": {"eur": eur},
        "runs": [{"experiment": SPEC, "seeds": [0, 1]}],
    }  # fmt: skip
    path = spec_file(ctx.root, "constitution", "campaign")
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return CampaignSpec.model_validate(data)


@given(
    parsers.parse(
        "an experiment whose first run was interrupted after spending €{eur:f} on the meter, "
        "measurement and failed episodes included"
    )
)
def interrupted_experiment(ctx: Ctx, eur: float) -> None:
    from habitat_core.lab_types import LabConfig, SpendTotal

    from .fake_services import sealed_summary

    assert ctx.stream is not None
    ctx.values["campaign"] = write_campaign(ctx, 40.0)
    measured = 1.00
    rest = usd(eur) - measured
    # A graded episode and a failed one, each half of what is left, on the stream.
    for episode in ("graded", "failed"):
        ctx.stream.emit(
            tag=episode_tag(RUN, "panel", episode), role="agent.gus.resolve", model="stub-agent",
            uncached=round(rest / 2 / 0.33 * 1e6),
        )  # fmt: skip
    store = ensure_run(ctx.settings(), RUN, 0)
    config = LabConfig(context="sha256:" + "0" * 64)
    store.append(
        ExperimentStarted(
            experiment=SPEC, arm="layers", seed=0, spec="sha256:" + "1" * 64, overrides={}
        ),
        Actor(kind="system", id="control"),
        datetime.now(UTC),
    )
    store.append(
        LabMeasured(
            final=config,
            baseline=config,
            sealed=sealed_summary(0.6, 0.5),
            spend=SpendTotal(usd=measured),
        ),
        Actor(kind="system", id="lab"),
        datetime.now(UTC),
    )
    store.append(
        LabInterrupted(reason="defect", step=1, text="a round failed"),
        Actor(kind="system", id="lab"),
        datetime.now(UTC),
    )


@when("the experiment's spend is read")
def experiment_spend_read(ctx: Ctx) -> None:
    ctx.result = campaign_spent(ctx.settings(), ctx.values["campaign"])


@then(parsers.parse("it is €{eur:f}"))
def spend_is(ctx: Ctx, eur: float) -> None:
    assert ctx.result / USD_PER_EUR == pytest.approx(eur, abs=1e-4)


@given(parsers.parse("an experiment capped at €{cap:d} that has spent €{spent:f} over its runs"))
def experiment_spent(ctx: Ctx, cap: int, spent: float) -> None:
    ctx.values["experiment"] = (usd(cap), usd(spent))


@given(parsers.parse("its current run, capped at €{cap:d}, has spent €{spent:g}"))
def current_run(ctx: Ctx, cap: int, spent: float) -> None:
    assert ctx.stream is not None
    ctx.stream.emit(
        tag=episode_tag(RUN, "panel", "earlier"), role="agent.gus.resolve", model="stub-agent",
        uncached=round(usd(spent) / 0.33 * 1e6),
    )  # fmt: skip
    experiment_cap, experiment_spent_usd = ctx.values["experiment"]
    others = experiment_spent_usd - usd(spent)
    ctx.meter = ctx.run_meter(
        caps=(
            Cap(name="run", cap=usd(cap)),
            Cap(
                name="experiment", cap=experiment_cap, reserve=0.05 * experiment_cap, others=others
            ),
        )
    )


@when(parsers.parse("a panel episode estimated at €{eur:f} would start"))
def episode_would_start(ctx: Ctx, eur: float) -> None:
    assert ctx.meter is not None
    ctx.meter.estimate_usd = usd(eur)
    try:
        run_episode(
            ctx.metered(), REGISTRY, department="retail", task_id="7", agent="gus", seed=0,
            run_id=RUN, client=ctx.fakes.client, round_id="panel", with_baselines=False,
        )  # fmt: skip
    except MeterRefusedError as error:
        ctx.error = error


@then("it is not played")
def it_is_not_played(ctx: Ctx) -> None:
    assert isinstance(ctx.error, MeterRefusedError)
    assert ctx.fakes.sessions == {}


@then("the run stops for its experiment's budget")
def experiment_budget(ctx: Ctx) -> None:
    assert isinstance(ctx.error, MeterRefusedError)
    assert ctx.error.admission.scope == "experiment"
    assert ctx.error.admission.cause == "meter"
    assert "the experiment's budget" in str(ctx.error)


@given(parsers.parse("an experiment capped at €{cap:d} with no spend"))
def experiment_no_spend(ctx: Ctx, cap: int) -> None:
    ctx.values["campaign"] = write_campaign(ctx, float(cap))


@given(
    parsers.parse(
        'a baseline condition for "{department}" measured under its own cap of €{cap:d}, '
        "spending €{spent:f}"
    )
)
def baseline_condition(ctx: Ctx, department: str, cap: int, spent: float) -> None:
    assert ctx.stream is not None
    account = f"baseline-{department}-v1"
    for episode in ("held-out", "selection"):
        ctx.stream.emit(
            tag=episode_tag(account, "baseline", episode), role="agent.gus.resolve",
            model="stub-agent", uncached=round(usd(spent) / 2 / 0.33 * 1e6),
        )  # fmt: skip
    ctx.values["baseline"] = ctx.run_meter(account, caps=(Cap(name="baseline", cap=usd(cap)),))


@when("the experiment's spend and the baseline's are read")
def both_read(ctx: Ctx) -> None:
    ctx.values["experiment_usd"] = campaign_spent(ctx.settings(), ctx.values["campaign"])
    ctx.values["baseline_usd"] = ctx.values["baseline"].spend(EVERYTHING).usd


@then(parsers.parse("the experiment's spend is €{eur:d}"))
def experiment_is(ctx: Ctx, eur: int) -> None:
    assert ctx.values["experiment_usd"] == pytest.approx(usd(eur))


@then(parsers.parse('the baseline\'s spend is €{eur:f} on account "{account}"'))
def baseline_is(ctx: Ctx, eur: float, account: str) -> None:
    assert ctx.values["baseline"].account == account
    assert ctx.values["baseline_usd"] / USD_PER_EUR == pytest.approx(eur, abs=1e-4)


# --- B103.11: habitat spend --account --------------------------------------------------------


@given("a usage stream with records of two accounts")
def two_accounts(ctx: Ctx) -> None:
    assert ctx.stream is not None
    ctx.stream.emit(
        tag="run-a/panel/e1", role="agent.gus.resolve", model="stub-agent", uncached=1_000,
        cached=4_000, output=200,
    )  # fmt: skip
    ctx.stream.emit(
        tag="run-a/r1/-", role="reflect.gepa", model="stub-text", uncached=3_000, output=700
    )
    ctx.stream.emit(tag="run-a/panel/e1", role="customer.retail", model="stub-customer", status=429)
    ctx.stream.emit(
        tag="run-b/panel/e9", role="agent.gus.resolve", model="stub-agent", uncached=9_999
    )


@when(parsers.parse('"{command}" runs'))
def command_runs(ctx: Ctx, command: str) -> None:
    assert ctx.stream is not None
    arguments = command.split()[1:]
    ctx.result = CliRunner().invoke(
        cli.app, [*arguments, "--workspace", str(ctx.root), "--stream", str(ctx.stream.path)]
    )
    assert ctx.result.exit_code == 0, ctx.result.output


@then("it prints run-a's calls, tokens by class and dollars per work unit and role family")
def prints_account(ctx: Ctx) -> None:
    out = ctx.result.output
    assert "account run-a" in out
    lines = out.splitlines()
    panel = [line for line in lines if line.strip().startswith("panel ")]
    assert any("agent" in line and "1,000" in line and "4,000" in line for line in panel), out
    assert any("customer" in line and " 1 " in line for line in panel), out
    assert any(line.strip().startswith("r1 ") and "reflection" in line for line in lines), out
    assert any(line.strip().startswith("total") for line in lines)


@then("it prints nothing of the other account")
def nothing_else(ctx: Ctx) -> None:
    assert "run-b" not in ctx.result.output
    assert "9,999" not in ctx.result.output


# --- B103.11 amended (25 Oct 2026): a run counts no earlier run's calls under its name ---------


def _agent_call(ctx: Ctx, tokens: int) -> None:
    assert ctx.stream is not None
    ctx.stream.emit(
        tag=f"{RUN}/panel/lab-0-x", role="agent.gus.resolve", model="stub-agent", uncached=tokens
    )


@given("a usage stream holding calls an archived run made under the account of the run")
def archived_calls(ctx: Ctx) -> None:
    ctx.clock.at = datetime.now(UTC) - timedelta(hours=2)
    _agent_call(ctx, 50_000)


@when("a new run of the same name opens its meter and makes its own calls")
def new_run_meter(ctx: Ctx) -> None:
    from habitat_control.lab_cli import run_meter

    ctx.meter = run_meter(ctx.settings(), RUN)
    ctx.clock.at = datetime.now(UTC) + timedelta(seconds=5)
    _agent_call(ctx, 1_000)


@then("the run's total counts only the new run's calls")
def only_new_calls(ctx: Ctx) -> None:
    assert ctx.meter is not None
    ctx.meter.settle = 0
    assert ctx.meter.total().tokens == 1_000


@given("a run that made calls before its job stopped")
def started_an_hour_ago(ctx: Ctx) -> None:
    ctx.clock.at = datetime.now(UTC) - timedelta(hours=3)
    _agent_call(ctx, 50_000)
    store = ensure_run(ctx.settings(), RUN, 0)
    first = store.read()[0].at
    ctx.clock.at = first + timedelta(seconds=1)
    _agent_call(ctx, 2_000)


@when("its job is started again and its meter opens")
def job_again(ctx: Ctx) -> None:
    from habitat_control.lab_cli import run_meter

    ctx.meter = run_meter(ctx.settings(), RUN)
    ctx.clock.at += timedelta(seconds=5)
    _agent_call(ctx, 1_000)


@then("the run's total counts the calls made since the run started")
def since_started(ctx: Ctx) -> None:
    assert ctx.meter is not None
    ctx.meter.settle = 0
    assert ctx.meter.total().tokens == 3_000


# --- Design note 156 D3 (found 8 Dec 2026): the context window's refused call -----------------


def _ended(ctx: Ctx, termination: str) -> None:
    record = EpisodeRecord(
        session_id="s1", task=TaskRef(id="t1", department="banking_knowledge", split="train"),
        pack="tau", domain="banking_knowledge", seed=0, counterpart="simulator",
        transcript=(Message(role="agent", content="Hi! How can I help you today?"),),
        calls=(), initial="d0", final="d0", termination=termination,  # type: ignore[arg-type]
        customer_usage=Usage(role="customer.banking_knowledge", calls=8, input_tokens=800,
                             output_tokens=80),
    )  # fmt: skip
    summary = EpisodeSummary(
        agent="fatima",
        harness="habitat.dspy_react",
        steps=24,
        tool_calls=12,
        termination=termination,  # type: ignore[arg-type]
        usage=(Usage(role="agent.fatima.resolve", calls=24, input_tokens=2400, output_tokens=240),),
    )
    ctx.ended = (summary, record)


@given(
    "an episode the rollout ended at the context window, its harness counting 24 agent calls and "
    "the customer 8"
)
def ended_at_window(ctx: Ctx) -> None:
    _ended(ctx, "context_window")


@given("an episode that ended otherwise, its harness counting 24 agent calls and the customer 8")
def ended_otherwise(ctx: Ctx) -> None:
    _ended(ctx, "customer_stop")


@when("its archive's witness is read")
def witness_read(ctx: Ctx) -> None:
    assert ctx.ended is not None
    summary, record = ctx.ended
    ctx.witness = archive_witness(ctx.settings(), summary, record)[1]


@then(parsers.parse("the witness counts {agent:d} agent calls and {customer:d} customer calls"))
def witness_counts(ctx: Ctx, agent: int, customer: int) -> None:
    assert ctx.witness == {"agent": agent, "customer": customer}


@then("records of 23 answered agent calls, one refused and 8 answered customer calls cover it")
def records_cover(ctx: Ctx) -> None:
    answered: dict[Family, int] = {"agent": 23, "customer": 8}
    assert covered(answered, ctx.witness)
