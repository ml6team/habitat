"""Step definitions for features/sealed_gate.feature (design note 021). Offline.

The env runtime and the rollout worker are fakes behind an httpx mock transport; the
records they return are scripted through the desk pack, so the real grader replays and
grades every one of them.
"""

import json
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from habitat_core.context import AgentContext
from habitat_core.domain import ToolCall
from habitat_core.episodes import EpisodeRecord, EpisodeSummary, Usage
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.plugins import Plugin, plugin_id, plugin_profile
from habitat_core.splits import LOCK_FILE, SplitLock
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.api import create_app
from habitat_grader.shell import selftest
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.replay import scripted_record

from .desk_pack import SEALED, DeskEnvironment, DeskSuite, make_desk_workspace, module

scenarios("sealed_gate.feature")

TOKEN = "sealed-token-for-tests"
HARNESS = "habitat.dspy_react"


def context(text: str) -> AgentContext:
    return AgentContext(agent="robin", harness=HARNESS, instructions={"resolve": text})


CANDIDATE = context("Cancel the order.")
INCUMBENT = context("Do nothing.")
SEED_PROFILE = HarnessProfile(agent="robin", harness=HARNESS)
REPAIRED = SEED_PROFILE.model_copy(
    update={
        "settings": HarnessSettings.model_validate(
            {"middleware": ["argument_repair"], "retrieval": "bm25"}
        )
    }
)


class FakeServices:
    """The env runtime and the rollout: sessions remember what the agent did."""

    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.seeds: list[int] = []
        self.runs: dict[tuple[str, str], int] = {}
        self.tokens: list[str | None] = []
        self.agents: list[dict[str, Any]] = []
        self.retrievals: list[str | None] = []
        # Note 059: what each episode reports, and whether the candidate hands off.
        self.usage: Usage | None = None
        self.hand_off = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/sessions":
            body = json.loads(request.content)
            self.tokens.append(request.headers.get("habitat-sealed-token"))
            session = f"s{len(self.sessions)}"
            self.sessions[session] = {"task": body["task_id"], "seed": body["seed"], "calls": ()}
            self.retrievals.append(body.get("retrieval"))
            self.seeds.append(body["seed"])
            return httpx.Response(
                201,
                json={
                    "session_id": session,
                    "department": body["department"],
                    "policy": "Cancel the pending order.",
                    "tools": [],
                    "transcript": [],
                    "ended": False,
                },
            )
        if path == "/episodes":
            body = json.loads(request.content)
            session = self.sessions[body["session_id"]]
            self.agents.append(body["agent"])
            instructions = body["agent"]["context"]["instructions"]["resolve"]
            profile = body["agent"].get("profile") or {}
            repaired = "argument_repair" in (profile.get("settings") or {}).get("middleware", [])
            candidate = instructions == CANDIDATE.instructions["resolve"] or repaired
            arm = "candidate" if candidate else "incumbent"
            key = (session["task"], arm)
            self.runs[key] = self.runs.get(key, 0) + 1
            session["calls"] = (
                (ToolCall(id="c0", name="cancel", arguments={}),) if arm == "candidate" else ()
            )
            if arm == "candidate" and self.hand_off:
                session["calls"] = (
                    *session["calls"],
                    ToolCall(id="c1", name="transfer_to_human_agents", arguments={}),
                )
            summary = EpisodeSummary(
                agent="robin", harness=HARNESS, steps=1, tool_calls=1,
                usage=(self.usage,) if self.usage else (),
            )  # fmt: skip
            return httpx.Response(200, json=summary.model_dump(mode="json"))
        if path.endswith("/close"):
            session = self.sessions[path.split("/")[2]]
            record = scripted_record(
                DeskEnvironment(), "desk", session["task"], session["calls"], session["seed"]
            )
            return httpx.Response(200, json=record.model_dump(mode="json"))
        return httpx.Response(404)


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.repeats = 3
        self.services = FakeServices()
        self.token: str | None = TOKEN
        self.response: Any = None
        self.extra: dict[str, object] = {}
        self.module = module
        self.ticks = 0.0
        self.step = 0.0
        self.reads = 0
        self.grades: dict[str, Any] = {}

    def clock(self) -> float:
        """Each episode reads the clock at its start and its end: `step` seconds apart."""
        self.reads += 1
        if self.reads % 2 == 0:
            self.ticks += self.step
        return self.ticks


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def loaded(ctx: Ctx) -> GraderContext:
    workspace = make_desk_workspace(ctx.root / "workspace", repeats=ctx.repeats)
    first = load_context(workspace, importer=lambda _: ctx.module())
    assert isinstance(first, GraderContext), first
    lock = selftest.draw_splits(first)
    assert isinstance(lock, SplitLock)
    (workspace / "constitution" / LOCK_FILE).write_text(lock.model_dump_json())
    found = load_context(workspace, importer=lambda _: ctx.module())
    assert isinstance(found, GraderContext), found
    return found


def request(purpose: str = "gate", **extra: object) -> dict[str, object]:
    return {
        "purpose": purpose,
        "agent": {
            "id": "robin",
            "name": "Robin",
            "role_card": "Desk agent.",
            "harness": HARNESS,
            "modules": ["resolve"],
        },
        "candidate": CANDIDATE.model_dump(mode="json"),
        "incumbent": INCUMBENT.model_dump(mode="json"),
        "models": {
            "resolve": {
                "role": "agent.robin.resolve",
                "model": "openai/agent.robin.resolve",
                "base_url": "http://gateway.invalid",
                "governed": True,
            }
        },
        "customers": {"desk": None},
        "tools": {"desk": {"mcp_url": "http://env.invalid/mcp/desk"}},
        "env_url": "http://env.invalid",
        "rollout_url": "http://rollout.invalid",
        **extra,
    }


def post(ctx: Ctx, body: dict[str, object]) -> None:
    app = create_app(
        loaded(ctx),
        sealed_token=ctx.token,
        sealed_dir=ctx.root / "sealed",
        http=lambda: httpx.Client(transport=httpx.MockTransport(ctx.services.handle)),
        clock=ctx.clock,
    )
    ctx.response = TestClient(app).post("/gate/sealed", json=body)


@given(parsers.parse('a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"'))
def workspace(ctx: Ctx) -> None:
    assert SEALED == ("s1", "s2", "s3")


@given("a candidate that passes every sealed task and an incumbent that passes none")
def arms(ctx: Ctx) -> None:
    """The fake rollout cancels the order for the candidate's context only."""


@given(parsers.parse("a gate policy with {repeats:d} repeats"))
def gate_policy(ctx: Ctx, repeats: int) -> None:
    ctx.repeats = repeats


@given("a grader that holds no sealed token")
def no_token(ctx: Ctx) -> None:
    ctx.token = None


@when("the grader runs the sealed evidence")
def runs_sealed(ctx: Ctx) -> None:
    post(ctx, {**request(), **ctx.extra})


@given(parsers.parse('arms with the same context whose candidate profile turns on "{middleware}"'))
def harness_arms(ctx: Ctx, middleware: str) -> None:
    assert middleware == "argument_repair"
    ctx.extra = {
        "candidate": None,
        "incumbent": None,
        "arms": {
            "candidate": {
                "context": INCUMBENT.model_dump(mode="json"),
                "harness": REPAIRED.model_dump(mode="json"),
            },
            "incumbent": {
                "context": INCUMBENT.model_dump(mode="json"),
                "harness": SEED_PROFILE.model_dump(mode="json"),
            },
        },
    }


@when("a request without arms or an incumbent context reaches the grader")
def no_arms(ctx: Ctx) -> None:
    post(ctx, {**request(), "incumbent": None})


@then("no rollout request carried a harness profile")
def no_profiles(ctx: Ctx) -> None:
    assert ctx.services.agents
    assert all(agent.get("profile") is None for agent in ctx.services.agents)


@then("every rollout request carried the same context and its arm's profile")
def arm_profiles(ctx: Ctx) -> None:
    assert ctx.services.agents
    assert all(
        AgentContext.model_validate(agent["context"]) == INCUMBENT for agent in ctx.services.agents
    )
    profiles = [HarnessProfile.model_validate(agent["profile"]) for agent in ctx.services.agents]
    assert profiles.count(REPAIRED) == profiles.count(SEED_PROFILE) == len(profiles) // 2


@when("the grader runs a sealed measurement")
def runs_measurement(ctx: Ctx) -> None:
    post(ctx, request("measure"))


@when(parsers.parse("a request that asks for {repeats:d} repeat reaches the grader"))
def asks_for_repeats(ctx: Ctx, repeats: int) -> None:
    post(ctx, request(repeats=repeats))


@then(
    parsers.parse(
        "the answer reports {n:d} tasks with a candidate rate of {candidate:f} "
        "and an incumbent rate of {incumbent:f}"
    )
)
def answer(ctx: Ctx, n: int, candidate: float, incumbent: float) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    pooled = ctx.response.json()["pooled"]
    assert (pooled["n"], pooled["candidate"]["rate"], pooled["incumbent"]["rate"]) == (
        n,
        candidate,
        incumbent,
    )


@then("no sealed task id, digest or transcript appears in the answer")
def aggregates_only(ctx: Ctx) -> None:
    text = ctx.response.text
    assert "sha256:" not in text
    assert not any(f'"{task}"' in text for task in SEALED)
    assert "transcript" not in text
    assert "Cancel the order" not in text


@then("every sealed episode's archive is in the grader's sealed directory")
def archives(ctx: Ctx) -> None:
    files = list((ctx.root / "sealed").glob("*.json"))
    assert len(files) == len(SEALED) * ctx.repeats * 2


@then(parsers.parse("every sealed task ran {repeats:d} times per arm"))
def ran(ctx: Ctx, repeats: int) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    assert ctx.services.runs == {
        (task, arm): repeats for task in SEALED for arm in ("candidate", "incumbent")
    }


@then(parsers.parse('it is refused naming "{name}"'))
def refused_naming(ctx: Ctx, name: str) -> None:
    assert ctx.response.status_code == 422
    assert name in ctx.response.text


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert ctx.services.sessions == {}


@then(parsers.parse("the sessions used the seeds {first:d} and {second:d}"))
def seeds(ctx: Ctx, first: int, second: int) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    assert set(ctx.services.seeds) == {first, second}
    assert set(ctx.services.tokens) == {TOKEN}


@then("it is refused saying the grader holds no sealed token")
def refused_without_token(ctx: Ctx) -> None:
    assert ctx.response.status_code == 503
    assert "no sealed token" in ctx.response.text
    assert ctx.services.sessions == {}


@then("the candidate's sessions opened on its profile's retrieval variant")
def retrieval_variant(ctx: Ctx) -> None:
    assert sorted(ctx.services.retrievals, key=str) == sorted(
        ["bm25", None] * (len(ctx.services.retrievals) // 2), key=str
    )


PLUGIN = Plugin(
    name="argument_repair",
    hooks=("on_call",),
    source="def on_call(call, tool):\n    return None\n",
)


@given("arms with the same context whose candidate profile names a plugin carried in its arm")
def plugin_arms(ctx: Ctx) -> None:
    named = plugin_profile(SEED_PROFILE, PLUGIN.name, plugin_id(PLUGIN))
    ctx.extra = {
        "candidate": None,
        "incumbent": None,
        "arms": {
            "candidate": {
                "context": INCUMBENT.model_dump(mode="json"),
                "harness": named.model_dump(mode="json"),
                "plugins": [PLUGIN.model_dump(mode="json")],
            },
            "incumbent": {
                "context": INCUMBENT.model_dump(mode="json"),
                "harness": SEED_PROFILE.model_dump(mode="json"),
            },
        },
    }


@then(
    "every candidate rollout request carried the arm's plugin and no incumbent request carried one"
)
def plugins_carried(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    named = [agent for agent in ctx.services.agents if agent["profile"]["settings"].get("plugins")]
    plain = [
        agent for agent in ctx.services.agents if not agent["profile"]["settings"].get("plugins")
    ]
    assert named
    assert plain
    assert all(agent["plugins"] == [PLUGIN.model_dump(mode="json")] for agent in named)
    assert all("plugins" not in agent for agent in plain)


# --- Note 059: cost, closure and rework per arm; warranted handoffs --------------------------


class HandingSuite(DeskSuite):
    """The desk's suite, with a handoff in the gold of the tasks given."""

    def __init__(self, handing: frozenset[str]) -> None:
        self.handing = handing

    def gold(self, task_id: str) -> tuple[ToolCall, ...]:
        handoff = ToolCall(id="gold-1", name="transfer_to_human_agents", arguments={})
        return (*super().gold(task_id), *((handoff,) if task_id in self.handing else ()))


def handing_module(*tasks: str) -> ModuleType:
    pack = module()
    pack.evaluation = lambda env: HandingSuite(frozenset(tasks))  # type: ignore[attr-defined]
    return pack


@given(
    parsers.parse(
        "every sealed episode reports {input_:d} input tokens, {cached:d} of them cached, and "
        "{output:d} output tokens, and takes {seconds:d} seconds"
    )
)
def reports(ctx: Ctx, input_: int, cached: int, output: int, seconds: int) -> None:
    ctx.services.usage = Usage(
        role="agent.robin.resolve", calls=1, input_tokens=input_, cached_input_tokens=cached,
        output_tokens=output,
    )  # fmt: skip
    ctx.step = float(seconds)


def arm_of(ctx: Ctx, arm: str) -> dict[str, Any]:
    assert ctx.response.status_code == 200, ctx.response.text
    return ctx.response.json()["pooled"][arm]


@then(
    parsers.parse(
        "the candidate arm reports {passes:d} passes, {input_:d} input, {cached:d} cached and "
        "{output:d} output tokens, {seconds:d} seconds, {per_task:d} tokens and {per_second:d} "
        "seconds per resolved task"
    )
)
def candidate_costs(
    ctx: Ctx,
    passes: int,
    input_: int,
    cached: int,
    output: int,
    seconds: int,
    per_task: int,
    per_second: int,
) -> None:
    found = arm_of(ctx, "candidate")
    assert (found["passes"], found["input_tokens"], found["cached_input_tokens"]) == (
        passes, input_, cached,
    )  # fmt: skip
    assert (found["output_tokens"], found["seconds"]) == (output, seconds)
    assert (found["tokens_per_resolved"], found["seconds_per_resolved"]) == (per_task, per_second)


@then("the incumbent arm reports 0 passes and no cost per resolved task")
def incumbent_costs(ctx: Ctx) -> None:
    found = arm_of(ctx, "incumbent")
    assert found["passes"] == 0
    assert "tokens_per_resolved" not in found
    assert "seconds_per_resolved" not in found


@then(
    parsers.parse(
        "both arms report closure {closure:f} and the candidate a rework rate of {candidate:f} "
        "against {incumbent:f}"
    )
)
def closure_and_rework(ctx: Ctx, closure: float, candidate: float, incumbent: float) -> None:
    assert arm_of(ctx, "candidate")["closure"] == closure
    assert arm_of(ctx, "incumbent")["closure"] == closure
    assert arm_of(ctx, "candidate")["rework_rate"] == candidate
    assert arm_of(ctx, "incumbent")["rework_rate"] == incumbent


def keys(value: object) -> set[str]:
    if isinstance(value, dict):
        found: set[str] = set()
        for key, inner in value.items():  # type: ignore[union-attr]
            found |= {str(key), *keys(inner)}
        return found
    if isinstance(value, list):
        return {key for inner in value for key in keys(inner)}  # type: ignore[union-attr]
    return set()


@then("no per-task handoff appears in the answer")
def no_per_task_handoff(ctx: Ctx) -> None:
    found = keys(ctx.response.json())
    assert not found & {"handed_off", "handoff_warranted", "task_id", "tasks"}


@given(
    parsers.parse(
        'a workspace with sealed tasks "s1", "s2" and "s3" in department "desk", where the gold '
        'of "{task}" also hands the customer to a person'
    )
)
def gold_hands_off(ctx: Ctx, task: str) -> None:
    ctx.module = lambda: handing_module(task)


@given("a candidate that resolves every sealed task and hands the customer to a person on each")
def candidate_hands_off(ctx: Ctx) -> None:
    ctx.services.hand_off = True


@then(
    parsers.parse(
        "the candidate arm's unwarranted handoff rate is {hits:d} of {total:d} and its rework "
        "rate is {rework:d} of {total2:d}"
    )
)
def unwarranted(ctx: Ctx, hits: int, total: int, rework: int, total2: int) -> None:
    found = arm_of(ctx, "candidate")
    assert found["unwarranted_handoff_rate"] == pytest.approx(hits / total)
    assert found["rework_rate"] == pytest.approx(rework / total2)


@when(parsers.parse('the grader grades an episode of train task "{first}" and one of "{second}"'))
def grades(ctx: Ctx, first: str, second: str) -> None:
    app = create_app(loaded(ctx))
    client = TestClient(app)
    for task in (first, second):
        record: EpisodeRecord = scripted_record(
            DeskEnvironment(), "desk", task, (ToolCall(id="c0", name="cancel", arguments={}),)
        )
        response = client.post("/grade", json=record.model_dump(mode="json"))
        assert response.status_code == 200, response.text
        ctx.grades[task] = response.json()


@then(
    parsers.parse(
        'the grade of "{first}" says a handoff is warranted and the grade of "{second}" says it '
        "is not"
    )
)
def warranted_grades(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.grades[first]["handoff_warranted"] is True
    assert ctx.grades[second]["handoff_warranted"] is False


# --- Design note 069: sealed episodes in slots, in any finishing order, resumable ------------


class PacedServices:
    """The fake services behind a lock, with a delay per episode that sets the order they
    finish in, the most episodes in flight at once, and an optional failure after n."""

    def __init__(self, reverse: bool = False, fail_after: int | None = None) -> None:
        import threading

        self.inner = FakeServices()
        self.lock = threading.Lock()
        self.reverse = reverse
        self.fail_after = fail_after
        self.in_flight = 0
        self.peak = 0
        self.episodes = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        import time

        if request.url.path != "/episodes":
            with self.lock:
                return self.inner.handle(request)
        with self.lock:
            self.episodes += 1
            if self.fail_after is not None and self.episodes > self.fail_after:
                return httpx.Response(500, text="the rollout went away")
            self.in_flight += 1
            self.peak = max(self.peak, self.in_flight)
            body = json.loads(request.content)
            session = self.inner.sessions[body["session_id"]]
            order = SEALED.index(session["task"]) * 10 + session["seed"]
        delay = (60 - order if self.reverse else order) / 2000
        time.sleep(delay)
        with self.lock:
            self.in_flight -= 1
            return self.inner.handle(request)


def paced(slots: int) -> dict[str, int]:
    return {"slots": slots, "ramp_from": slots}


def post_paced(ctx: Ctx, services: PacedServices, body: dict[str, object]) -> Any:
    # A fixed clock: since note 059 the answer carries the arms' measured seconds, which no
    # two runs share; the order episodes finish in is what these scenarios vary.
    app = create_app(
        loaded(ctx),
        sealed_token=ctx.token,
        sealed_dir=ctx.root / "sealed",
        http=lambda: httpx.Client(transport=httpx.MockTransport(services.handle)),
        clock=lambda: 0.0,
    )
    return TestClient(app).post("/gate/sealed", json=body)


@when(
    parsers.parse(
        "the grader runs the sealed evidence with {slots:d} slots, twice, with episodes "
        "finishing in opposite orders"
    )
)
def opposite_orders(ctx: Ctx, slots: int) -> None:
    first = post_paced(ctx, PacedServices(), request(pacing=paced(slots)))
    second = post_paced(ctx, PacedServices(reverse=True), request(pacing=paced(slots)))
    ctx.answers = (first, second)  # type: ignore[attr-defined]


@then("both answers are byte-identical")
def identical(ctx: Ctx) -> None:
    first, second = ctx.answers  # type: ignore[attr-defined]
    assert first.status_code == second.status_code == 200, first.text
    assert first.content == second.content


@when(parsers.parse("the grader runs the sealed evidence with {slots:d} slots"))
def with_slots(ctx: Ctx, slots: int) -> None:
    ctx.paced = PacedServices()  # type: ignore[attr-defined]
    ctx.response = post_paced(ctx, ctx.paced, request(pacing=paced(slots)))  # type: ignore[attr-defined]


@then(parsers.parse("up to {slots:d} sealed episodes were in flight at once"))
def in_flight(ctx: Ctx, slots: int) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    assert ctx.paced.peak == slots  # type: ignore[attr-defined]


@given(parsers.parse("a sealed request that was interrupted after {n:d} episodes"))
def interrupted(ctx: Ctx, n: int) -> None:
    failed = post_paced(ctx, PacedServices(fail_after=n), request())
    assert failed.status_code >= 400
    ctx.finished = n  # type: ignore[attr-defined]


@when("the identical request reaches the grader again")
def again(ctx: Ctx) -> None:
    ctx.resumed = PacedServices()  # type: ignore[attr-defined]
    ctx.response = post_paced(ctx, ctx.resumed, request())  # type: ignore[attr-defined]


@then("only the missing sealed episodes run")
def only_missing(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    total = len(SEALED) * ctx.repeats * 2
    assert ctx.resumed.episodes == total - ctx.finished  # type: ignore[attr-defined]


@then("after its answer the same request runs fresh episodes")
def fresh(ctx: Ctx) -> None:
    services = PacedServices()
    answer = post_paced(ctx, services, request())
    assert answer.status_code == 200, answer.text
    assert answer.content == ctx.response.content
    assert services.episodes == len(SEALED) * ctx.repeats * 2


@then("every sealed archive carries its seconds")
def archive_seconds(ctx: Ctx) -> None:
    from habitat_core.episodes import EpisodeArchive

    files = list((ctx.root / "sealed").glob("*.json"))
    assert files
    for file in files:
        archive = EpisodeArchive.model_validate_json(file.read_text())
        assert archive.seconds is not None
        assert archive.cost_usd is None  # the desk workspace has no price table


def test_b069_8_a_transient_failure_runs_the_sealed_episode_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rollout that was down (503) runs the episode again; the evidence is unchanged."""
    from habitat_grader.shell import sealed as sealed_module

    monkeypatch.setattr(sealed_module, "TRANSIENT_DELAYS", (0.0, 0.0, 0.0))
    ctx = Ctx(tmp_path)
    healthy = post_paced(ctx, PacedServices(), request())
    flaky = PacedServices()
    first = flaky.handle

    def handle(request_: httpx.Request) -> httpx.Response:
        if request_.url.path == "/episodes" and flaky.episodes == 0:
            flaky.episodes += 1
            return httpx.Response(503, text="the rollout is restarting")
        return first(request_)

    flaky.handle = handle  # type: ignore[method-assign]
    answer = post_paced(ctx, flaky, request())
    assert answer.status_code == 200, answer.text
    assert answer.content == healthy.content
    assert flaky.episodes == len(SEALED) * ctx.repeats * 2 + 1
