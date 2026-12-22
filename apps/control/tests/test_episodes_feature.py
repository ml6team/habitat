"""Step definitions for features/episodes.feature (design note 016). Offline: fake services."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import Check, Message, ModelEndpoint, TamperAlarm, TaskRef, Verdict
from habitat_core.episodes import EpisodeRecord, EpisodeSummary, GradeReport
from habitat_core.jsonl import Loaded, load
from habitat_core.problems import Problem
from habitat_core.splits import SplitLock, sealed_digest
from habitat_core.state import check
from habitat_core.workspace import Backend, Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.api import create_app
from habitat_control.core.endpoints import endpoint
from habitat_control.shell import services
from habitat_control.shell.runner import EpisodeError, Finished, Settings, run_episode
from habitat_control.shell.services import Registry, Service
from habitat_control.shell.store import TrajectoryStore

from .fake_services import copy_reference

scenarios("episodes.feature")

REFERENCE = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo"
RUN = "run-test"
REGISTRY = Registry(
    workspace="commerce-demo",
    services={
        "env": Service(url="http://env", pid=0),
        "rollout": Service(url="http://rollout", pid=0),
        "grader": Service(url="http://grader", pid=0),
    },
)


HARNESS_DEFAULTS = {
    "name": "habitat.dspy_react",
    "modules": {"triage": "Name what the customer needs.", "resolve": "Follow the policy."},
}


def record(task_id: str) -> EpisodeRecord:
    return EpisodeRecord(
        session_id="s1",
        task=TaskRef(id=task_id, department="retail", split="train"),
        pack="tau",
        domain="retail",
        seed=0,
        counterpart="simulator",
        transcript=(Message(role="agent", content="Hi! How can I help you today?"),),
        calls=(),
        initial="d0",
        final="d0",
        termination="customer_stop",
    )


def passing() -> GradeReport:
    return GradeReport(
        outcome="pass",
        basis=("DB",),
        verdict=Verdict(passed=True, basis=("DB",), checks=(Check(name="DB", passed=True),)),
        initial="d0",
        replayed="d0",
        gold="d0",
        reported_final="d0",
    )


def tampered() -> GradeReport:
    return GradeReport(
        outcome="tamper",
        basis=("DB",),
        alarm=TamperAlarm(recorded="d0", reported="d9"),
        initial="d0",
        replayed="d0",
        gold="d1",
        reported_final="d9",
    )


class Fakes:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.report = passing()
        self.rollout: dict[str, Any] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.host}{request.url.path}")
        path = request.url.path
        if path == "/sessions":
            body = json.loads(request.content)
            self.task = body["task_id"]
            return httpx.Response(201, json={
                "session_id": "s1", "department": body["department"], "policy": "Be kind.",
                "tools": [], "ended": False,
                "transcript": [{"kind": "message", "role": "agent", "content": "Hi!"}],
            })  # fmt: skip
        if path == "/episodes":
            self.rollout = json.loads(request.content)
            summary = EpisodeSummary(
                agent="ava", harness="habitat.dspy_react", steps=2, tool_calls=0
            )
            return httpx.Response(200, json=summary.model_dump(mode="json"))
        if path.endswith("/close"):
            return httpx.Response(200, json=record(self.task).model_dump(mode="json"))
        if path == "/grade":
            return httpx.Response(200, json=self.report.model_dump(mode="json"))
        if path == "/baselines/task":
            return httpx.Response(
                200, json={"results": [{"baseline": "do_nothing", "outcome": "fail"}]}
            )
        if path == "/harness/habitat.dspy_react":
            return httpx.Response(200, json=HARNESS_DEFAULTS)
        return httpx.Response(404)


class Ctx:
    def __init__(self, root: Path, data: Path) -> None:
        self.root = root
        self.data = data
        self.fakes = Fakes()
        self.error: Exception | None = None
        self.done: Finished | None = None
        self.workspace = self.load()
        self.resolved: ModelEndpoint | Problem | None = None
        self.client: TestClient | None = None
        self.lines: list[str] = []
        self.tool_calls: list[str] = []
        self.gateway = False

    def load(self) -> Workspace:
        loaded = load_workspace(self.root)
        assert isinstance(loaded, Workspace)
        return loaded

    def settings(self) -> Settings:
        if self.gateway:
            keys = {r: f"key-{r}" for r in self.workspace.models.roles} | {"tools.agent.ava": "tk"}
            return Settings(
                root=self.root, workspace=self.workspace, profile="local", transport="gateway",
                gateway_url="http://gw:4000", keys=keys, environ={}, data_dir=self.data,
                gateway_mcp_url="http://gw:3000/mcp",
            )  # fmt: skip
        return Settings(
            root=self.root, workspace=self.workspace, profile="local", transport="direct",
            gateway_url=None, keys={}, environ={}, data_dir=self.data,
        )  # fmt: skip

    def run(self, agent: str, task: str) -> None:
        try:
            self.done = run_episode(
                self.settings(), REGISTRY, department="retail", task_id=task, agent=agent,
                seed=0, run_id=RUN,
                client=lambda: httpx.Client(transport=httpx.MockTransport(self.fakes.handle)),
            )  # fmt: skip
        except EpisodeError as error:
            self.error = error


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    # No review sample: episode ids are random, so a sample would raise requests at random.
    return Ctx(copy_reference(tmp_path), tmp_path / "runs")


def log_of(ctx: Ctx) -> Loaded:
    loaded = load((ctx.data / RUN / "events.jsonl").read_text())
    assert isinstance(loaded, Loaded)
    return loaded


def sealed_retail_task() -> str:
    lock = SplitLock.model_validate_json(
        (REFERENCE / "constitution" / "splits.lock.json").read_text()
    )
    sealed = set(lock.departments["retail"].test)
    return next(str(i) for i in range(200) if sealed_digest("retail", str(i)) in sealed)


@when(parsers.parse('agent "{agent}" is asked to run retail task "{task}"'))
@when(parsers.parse('agent "{agent}" runs retail task "{task}"'))
@given(parsers.parse('agent "{agent}" has run retail task "{task}"'))
def runs(ctx: Ctx, agent: str, task: str) -> None:
    ctx.run(agent, task)


@when("a sealed retail task is asked for")
def sealed(ctx: Ctx) -> None:
    ctx.run("ava", sealed_retail_task())


@then("the episode is refused naming the badge")
def refused_badge(ctx: Ctx) -> None:
    assert isinstance(ctx.error, EpisodeError)
    assert "badge" in str(ctx.error)


@then("the episode is refused saying sealed tasks run only through the gate")
def refused_sealed(ctx: Ctx) -> None:
    assert isinstance(ctx.error, EpisodeError)
    assert "only through the gate" in str(ctx.error)


@then("no service was called")
def no_calls(ctx: Ctx) -> None:
    assert ctx.fakes.calls == []


@given("the grader raises a tamper alarm")
def tamper(ctx: Ctx) -> None:
    ctx.fakes.report = tampered()


@then(parsers.parse('the log records the outcome "{outcome}"'))
def outcome(ctx: Ctx, outcome: str) -> None:
    graded = [e.payload for e in log_of(ctx).log if e.payload.type == "EpisodeGraded"]
    assert [g.outcome for g in graded] == [outcome]  # type: ignore[union-attr]


@then("the episode is completed as not passed")
def not_passed(ctx: Ctx) -> None:
    completed = [e.payload for e in log_of(ctx).log if e.payload.type == "EpisodeCompleted"]
    assert [c.passed for c in completed] == [False]  # type: ignore[union-attr]


@given("a profile that routes agent roles to a Vertex AI backend")
def vertex(ctx: Ctx) -> None:
    models = ctx.workspace.models
    backends: dict[str, Backend] = {
        **models.backends,
        "vertex": Backend(
            kind="vertex_ai", project_env="GOOGLE_CLOUD_PROJECT", region="europe-west4"
        ),
    }
    routes = {**models.profiles["local"]}
    routes["agent.*"] = routes["agent.*"].model_copy(update={"backend": "vertex"})
    changed = models.model_copy(
        update={"backends": backends, "profiles": {**models.profiles, "local": routes}}
    )
    ctx.workspace = ctx.workspace.model_copy(update={"models": changed})


@when(parsers.parse('an endpoint is resolved for "{role}" without the gateway'))
def direct(ctx: Ctx, role: str) -> None:
    ctx.resolved = endpoint(
        ctx.workspace,
        profile="local",
        role=role,
        transport="direct",
        gateway_url=None,
        keys={},
        environ={},
    )


@then("it is refused as reachable only through the gateway")
def unreachable(ctx: Ctx) -> None:
    assert isinstance(ctx.resolved, Problem)
    assert ctx.resolved.code == "direct_unreachable"


@when(parsers.parse('an endpoint is resolved for "{role}" through the gateway'))
def governed(ctx: Ctx, role: str) -> None:
    ctx.resolved = endpoint(
        ctx.workspace, profile="local", role=role, transport="gateway",
        gateway_url="http://gateway:4000", keys={role: "virtual-key"}, environ={},
    )  # fmt: skip


@then(parsers.parse('the model is "{model}" with that role\'s key'))
def role_model(ctx: Ctx, model: str) -> None:
    assert isinstance(ctx.resolved, ModelEndpoint)
    assert ctx.resolved.model == model
    assert ctx.resolved.api_key == "virtual-key"
    assert ctx.resolved.base_url == "http://gateway:4000/v1"


@then("it is marked governed")
def is_governed(ctx: Ctx) -> None:
    assert isinstance(ctx.resolved, ModelEndpoint)
    assert ctx.resolved.governed


@then(
    "the log holds RunStarted, the context and harness seeds' registrations and promotions, "
    "TaskQueued, EpisodeStarted, EpisodeGraded and EpisodeCompleted"
)
def episode_events(ctx: Ctx) -> None:
    kinds = [e.payload.type for e in log_of(ctx).log]
    # B016.6, amended by B040.6: the context seed, then the harness seed, before TaskQueued.
    assert kinds == [
        "RunStarted",
        "ArtefactRegistered",
        "ArtefactPromoted",
        "ArtefactRegistered",
        "ArtefactPromoted",
        "TaskQueued",
        "EpisodeStarted",
        "EpisodeGraded",
        "EpisodeCompleted",
    ]


@then("the log's chain checks")
def chain(ctx: Ctx) -> None:
    assert check(log_of(ctx).log) == ()


@then("the archive is named by the digest of its content")
def archive_name(ctx: Ctx) -> None:
    assert ctx.done is not None
    store = TrajectoryStore(ctx.data / RUN / "trajectories")
    archive = store.read(ctx.done.trajectory)
    assert archive is not None
    assert archive.grade == passing()


@when("the run is replayed")
def replayed(ctx: Ctx) -> None:
    store = TrajectoryStore(ctx.data / RUN / "trajectories")
    ctx.client = TestClient(create_app(log_of(ctx).log, web_dir=None, trajectories=store))


@then("the episode list holds that episode")
def listed(ctx: Ctx) -> None:
    assert ctx.client is not None
    assert ctx.done is not None
    rows: list[dict[str, Any]] = ctx.client.get("/api/episodes").json()["episodes"]
    assert [(r["task_id"], r["trajectory"]) for r in rows] == [("1", ctx.done.trajectory)]


@then("its archive is served")
def served(ctx: Ctx) -> None:
    assert ctx.client is not None
    assert ctx.done is not None
    response = ctx.client.get(f"/api/trajectories/{ctx.done.trajectory}")
    assert response.status_code == 200
    assert response.json()["episode_id"] == ctx.done.episode_id


@when("the archive's content is edited on disk")
def forge(ctx: Ctx) -> None:
    assert ctx.done is not None
    path = ctx.data / RUN / "trajectories" / f"{ctx.done.trajectory.removeprefix('sha256:')}.json"
    path.write_text(path.read_text().replace('"steps":2', '"steps":3'))


@then("fetching it is refused")
def forged(ctx: Ctx) -> None:
    assert ctx.client is not None
    assert ctx.done is not None
    assert ctx.client.get(f"/api/trajectories/{ctx.done.trajectory}").status_code == 409


@when("the services are required and none are running")
def require(ctx: Ctx) -> None:
    try:
        services.require(ctx.data)
    except services.ServiceError as error:
        ctx.error = error


@then(parsers.parse('it says to run "{command}"'))
def says(ctx: Ctx, command: str) -> None:
    assert command in str(ctx.error)


@then("the run's log was not created")
def no_log(ctx: Ctx) -> None:
    assert not (ctx.data / RUN / "events.jsonl").exists()


class SeatFakes(Fakes):
    """Fakes for the seats: a say endpoint, a turns endpoint and a customer endpoint."""

    def __init__(self) -> None:
        super().__init__()
        self.said: list[str] = []
        self.customer: list[dict[str, Any]] = []
        self.polls = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/say"):
            self.calls.append(f"POST env{path}")
            self.said.append(json.loads(request.content)["content"])
            return httpx.Response(
                200, json={"turns": [], "ended": True, "termination": "customer_stop"}
            )
        if path.endswith("/turns"):
            self.polls += 1
            turns = (
                [{"kind": "message", "role": "agent", "content": "Hi!"}] if self.polls == 1 else []
            )
            return httpx.Response(200, json={"turns": turns, "ended": self.polls > 2})
        if path.endswith("/customer"):
            self.customer.append(json.loads(request.content))
            return httpx.Response(200, json={"turns": [], "ended": False})
        return super().handle(request)


def scripted(lines: list[str]) -> Any:
    remaining = list(lines)
    return lambda prompt: remaining.pop(0)


@given(parsers.parse('a person who lists the tools, calls "{tool}", then says goodbye'))
def agent_person(ctx: Ctx, tool: str) -> None:
    ctx.fakes = SeatFakes()
    ctx.lines = ["/tools", f'/call {tool} {{"order_id": "#W1"}}', "Goodbye"]


@when(parsers.parse('they play the agent on retail task "{task}"'))
def play_agent(ctx: Ctx, task: str) -> None:
    from habitat_core.domain import ToolResult

    from habitat_control.shell.play import as_agent

    def call_tool(name: str, arguments: dict[str, Any]) -> ToolResult:
        ctx.tool_calls.append(name)
        return ToolResult(call_id="human", content="{}")

    act = as_agent(REGISTRY, "retail", scripted(ctx.lines), lambda _: None, call_tool)
    ctx.done = run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id=task, agent=None, seed=0,
        run_id=RUN, play=act, human_seat="agent",
        client=lambda: httpx.Client(transport=httpx.MockTransport(ctx.fakes.handle)),
    )  # fmt: skip


@then("their tool call reached the department's tools")
def tool_reached(ctx: Ctx) -> None:
    assert ctx.tool_calls == ["get_order_details"]


@then(parsers.parse('the log records the agent "{agent}" as ungoverned'))
def human_agent(ctx: Ctx, agent: str) -> None:
    graded = [e.payload for e in log_of(ctx).log if e.payload.type == "EpisodeGraded"]
    assert [(g.agent, g.governed) for g in graded] == [(agent, False)]  # type: ignore[union-attr]


@given(parsers.parse('a person who says "{text}" and then stops'))
def customer_person(ctx: Ctx, text: str) -> None:
    ctx.fakes = SeatFakes()
    ctx.lines = [text, "/stop"]


@when(parsers.parse('they play the customer on retail task "{task}" with agent "{agent}"'))
def play_customer(ctx: Ctx, task: str, agent: str) -> None:
    from habitat_control.shell.play import as_customer

    def rollout(client: httpx.Client, opened: Any) -> tuple[EpisodeSummary, str]:
        return EpisodeSummary(
            agent=agent, harness="habitat.dspy_react", steps=1, tool_calls=0
        ), "agent_closed"

    act = as_customer(REGISTRY, rollout, scripted(ctx.lines), lambda _: None, poll=0)  # type: ignore[arg-type]
    ctx.done = run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id=task, agent=agent, seed=0,
        run_id=RUN, counterpart="human", play=act, human_seat="customer",
        client=lambda: httpx.Client(transport=httpx.MockTransport(ctx.fakes.handle)),
    )  # fmt: skip


@then("the customer's words reached the session")
def words(ctx: Ctx) -> None:
    assert isinstance(ctx.fakes, SeatFakes)
    assert ctx.fakes.customer[0] == {"content": "Hello, I need to cancel an order"}


@then(parsers.parse('the log records the agent "{agent}"'))
def recorded_agent(ctx: Ctx, agent: str) -> None:
    graded = [e.payload for e in log_of(ctx).log if e.payload.type == "EpisodeGraded"]
    assert [g.agent for g in graded] == [agent]  # type: ignore[union-attr]


@given("the gateway is configured with keys for the run")
def gateway(ctx: Ctx) -> None:
    ctx.gateway = True


@then(
    parsers.parse(
        "the rollout was sent the gateway's MCP endpoint, "
        'the key "{key}" and the prefix "{prefix}"'
    )
)
def sent_gateway(ctx: Ctx, key: str, prefix: str) -> None:
    sent = ctx.fakes.rollout
    assert sent["mcp_url"] == "http://gw:3000/mcp"
    assert sent["mcp_key"] == "tk"
    assert key == "tools.agent.ava"
    assert sent["tool_prefix"] == prefix


@then("every model endpoint it was sent is governed")
def all_governed(ctx: Ctx) -> None:
    models = ctx.fakes.rollout["models"]
    assert models
    assert all(m["governed"] and m["model"] == f"openai/{m['role']}" for m in models.values())


class EndlessFakes(SeatFakes):
    """A session that never ends by itself: only the control plane closes it."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/turns"):
            self.polls += 1
            turns = (
                [{"kind": "message", "role": "agent", "content": "Hi!"}] if self.polls == 1 else []
            )
            return httpx.Response(200, json={"turns": turns, "ended": False})
        return super().handle(request)


@given(parsers.parse('a person who says "{text}" and then waits'))
def waiting_person(ctx: Ctx, text: str) -> None:
    ctx.fakes = EndlessFakes()
    ctx.lines = [text]


@when(
    parsers.parse(
        'they play the customer on retail task "{task}" with an agent that stops after one step'
    )
)
def play_with_stopping_agent(ctx: Ctx, task: str) -> None:
    import time

    from habitat_control.shell.play import as_customer

    def rollout(client: httpx.Client, opened: Any) -> tuple[EpisodeSummary, str]:
        time.sleep(0.05)
        return (
            EpisodeSummary(
                agent="ava",
                harness="habitat.dspy_react",
                steps=1,
                tool_calls=0,
                termination="loop_guard",
            ),
            "loop_guard",
        )

    act = as_customer(REGISTRY, rollout, scripted(ctx.lines), lambda _: None, poll=0.01)  # type: ignore[arg-type]
    ctx.done = run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id=task, agent="ava", seed=0,
        run_id=RUN, counterpart="human", play=act, human_seat="customer",
        client=lambda: httpx.Client(transport=httpx.MockTransport(ctx.fakes.handle)),
    )  # fmt: skip


@then("the seat returns without the session having ended")
def returned(ctx: Ctx) -> None:
    assert ctx.done is not None
    assert ctx.done.summary is not None
    assert ctx.done.summary.termination == "loop_guard"
