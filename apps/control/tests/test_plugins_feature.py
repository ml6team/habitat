"""Step definitions for features/plugins.feature (design notes 052 and 053). Offline: fake
services, and a fake sandbox runner that runs the sandbox's real suite runner (loaded from
its file, as the runner mounts it) on the workspace's constitution suites."""

import importlib.util
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from habitat_core.events import (
    Actor,
    CandidateProposed,
    PluginApproved,
    PluginRungs,
    PluginTested,
    RungRecord,
)
from habitat_core.harness import HarnessProfile, profile_id
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import JobRequest
from habitat_core.plugins import Plugin, plugin_id, plugin_profile
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.contexts import operator, propose_profile, propose_settings
from habitat_control.shell.gate import GateRun, reward_policy, run_gate
from habitat_control.shell.jobs import Ledger, create_jobs_app
from habitat_control.shell.plugins import (
    PluginRefusedError,
    RunnerSuites,
    approve_plugin,
    ensure_seed,
    run_plugin_suite,
)
from habitat_control.shell.runner import SYSTEM, EpisodeError, ensure_run, manifest, run_episode
from habitat_control.shell.services import Registry, Service

from . import fake_services
from .fake_services import REGISTRY, FakeServices, settings_for

scenarios("plugins.feature")

REPO = Path(__file__).resolve().parents[3]
LIBRARY = REPO / "fixtures" / "library-desk"
SANDBOX_SRC = REPO / "apps" / "sandbox" / "src" / "habitat_sandbox"
RUN = "library-desk"
TOKEN = "round-token"
LEARNER = Actor(kind="learner", id="code_proposer")
FIND_MEMBER: dict[str, JsonValue] = {
    "name": "find_member",
    "description": "Find members.",
    "kind": "read",
    "side": "agent",
    "parameters": {
        "type": "object",
        "properties": {"query": {"title": "Query", "type": "string"}},
        "required": ["query"],
    },
}


def suite_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "sandbox_plugin_suite", SANDBOX_SRC / "plugin_suite.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SUITE = suite_module()


class Ctx:
    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp / "library-desk"
        shutil.copytree(LIBRARY, self.root)
        self.data = tmp / "runs"
        self.tmp = tmp
        self.fakes = FakeServices()
        self.suites = self.root / "constitution" / "plugins"
        self.sandbox_calls: list[dict[str, Any]] = []
        self.registry = Registry(
            workspace="library-desk",
            services={**REGISTRY.services, "sandbox": Service(url="http://sandbox", pid=0)},
        )
        self.plugin: Plugin | None = None
        self.refusal: Exception | None = None
        self.candidate: HarnessProfile | None = None
        self.gate: GateRun | None = None
        self.rollouts_before = 0
        self.sessions_before = 0
        self.response: Any = None
        self.jobs: TestClient | None = None
        self.changed: Plugin | None = None
        self.argv: list[str] = []
        self.env: dict[str, str] = {}
        lock = json.loads((self.root / "constitution" / "splits.lock.json").read_text())
        desk = lock["departments"]["desk"]
        monkeypatch.setitem(fake_services.TASKS, ("desk", "train"), list(desk["train"][:3]))
        monkeypatch.setitem(
            fake_services.TASKS, ("desk", "validation"), list(desk["validation"][:2])
        )

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "sandbox" and request.url.path == "/call/plugin":
            payload = json.loads(request.content)
            self.sandbox_calls.append(payload)
            report = SUITE.run(payload, SANDBOX_SRC / "worker.py", self.suites)
            return httpx.Response(200, json=report, headers={"habitat-sandbox-runtime": "test"})
        if request.url.path == "/departments":
            self.fakes.calls.append(f"GET {request.url.host}/departments")
            return httpx.Response(
                200, json=[{"id": "desk", "domain": "library", "pack": "library",
                            "tools": [FIND_MEMBER], "policy": "Find the member."}],
            )  # fmt: skip
        return self.fakes.handle(request)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def runner(self) -> RunnerSuites:
        return RunnerSuites("http://sandbox", self.client)

    def store(self):  # type: ignore[no-untyped-def]
        return ensure_run(self.settings(), RUN)

    def loaded(self) -> Loaded:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Ctx:
    return Ctx(tmp_path, monkeypatch)


def events(ctx: Ctx, kind: type) -> list[Any]:
    return [e for e in ctx.loaded().log if isinstance(e.payload, kind)]


def seed(ctx: Ctx) -> Plugin:
    return ensure_seed(ctx.settings(), ctx.store(), "argument_repair")


def refused(ctx: Ctx, action: Any) -> None:
    try:
        action()
    except EpisodeError as error:
        ctx.refusal = error


@given(
    "the library desk workspace with fake services and a sandbox runner that runs the real "
    "suite runner"
)
def background(ctx: Ctx) -> None:
    assert (ctx.suites / "argument_repair").is_dir()


# --- Tests ----------------------------------------------------------------------------------


@given(parsers.parse('a plugin "{name}" with no suite in the constitution'))
def no_suite(ctx: Ctx, name: str) -> None:
    ctx.plugin = Plugin(
        name=name, hooks=("on_call",), source="def on_call(call, tool):\n    return None\n"
    )


@when("control tests it")
def control_tests_it(ctx: Ctx) -> None:
    assert ctx.plugin is not None
    plugin = ctx.plugin
    refused(ctx, lambda: run_plugin_suite(ctx.settings(), ctx.store(), plugin, ctx.runner()))


@then("the test is refused saying a person writes the suite first")
def refused_no_suite(ctx: Ctx) -> None:
    assert isinstance(ctx.refusal, PluginRefusedError)
    assert "a person writes the suite first" in str(ctx.refusal)


@then("the sandbox runner was not called")
def runner_not_called(ctx: Ctx) -> None:
    assert ctx.sandbox_calls == []


@then("no test was recorded")
def no_test(ctx: Ctx) -> None:
    assert events(ctx, PluginTested) == []


@given("a sandbox runner that holds another workspace's suite")
def other_suite(ctx: Ctx) -> None:
    other = ctx.tmp / "other-suites"
    shutil.copytree(ctx.suites, other)
    feature = other / "argument_repair" / "argument_repair.feature"
    feature.write_text(feature.read_text() + "\n# another workspace's edition\n")
    ctx.suites = other


@when(parsers.parse('control tests the seed plugin "{name}"'))
def control_tests_seed(ctx: Ctx, name: str) -> None:
    plugin = seed(ctx)
    ctx.refusal = None
    refused(ctx, lambda: run_plugin_suite(ctx.settings(), ctx.store(), plugin, ctx.runner()))


@then(parsers.parse('the test is refused naming "{text}"'))
def refused_naming(ctx: Ctx, text: str) -> None:
    assert ctx.refusal is not None
    assert text in str(ctx.refusal)


@then("no passing test was recorded")
def no_passing(ctx: Ctx) -> None:
    assert not any(e.payload.passed for e in events(ctx, PluginTested))


@when(parsers.parse('control tests a candidate of "{name}" that imports subprocess'))
def subprocess_candidate_tested(ctx: Ctx, name: str) -> None:
    plugin = Plugin(
        name=name,
        hooks=("on_call",),
        source="import subprocess\n\ndef on_call(call, tool):\n    return None\n",
    )
    run_plugin_suite(ctx.settings(), ctx.store(), plugin, ctx.runner())


@then(parsers.parse('a refused test is recorded by the system naming "{text}"'))
def refused_recorded(ctx: Ctx, text: str) -> None:
    (tested,) = events(ctx, PluginTested)
    assert tested.actor.kind == "system"
    assert tested.payload.outcome == "refused"
    assert any(text in problem for problem in tested.payload.problems)


# --- Clearance ------------------------------------------------------------------------------


@given("robin's seed context and profile are active")
def seeded(ctx: Ctx) -> None:
    task_id = fake_services.TASKS[("desk", "train")][0]
    run_episode(
        ctx.settings(), ctx.registry, department="desk", task_id=task_id, agent="robin", seed=0,
        run_id=RUN, client=ctx.client,
    )  # fmt: skip


@given(parsers.parse('the seed plugin "{name}" passed its suite'))
def seed_passed(ctx: Ctx, name: str) -> None:
    tested = run_plugin_suite(ctx.settings(), ctx.store(), seed(ctx), ctx.runner())
    assert tested.passed, tested


@given(parsers.parse('the seed plugin "{name}" passed its suite and climbed the ladder'))
def seed_laddered(ctx: Ctx, name: str) -> None:
    seed_passed(ctx, name)
    plugin = seed(ctx)
    rungs = tuple(
        RungRecord(rung=r, passed=True) for r in ("static", "suite", "sealed", "replay", "canary")
    )
    ctx.store().append(
        PluginRungs(plugin=plugin.name, candidate=plugin_id(plugin), passed=True, rungs=rungs),
        SYSTEM, datetime.now(UTC),
    )  # fmt: skip


@given(parsers.parse('the seed plugin "{name}" is registered but untested'))
def seed_registered(ctx: Ctx, name: str) -> None:
    seed(ctx)


@given(parsers.parse('the seed plugin "{name}" is approved'))
def seed_approved(ctx: Ctx, name: str) -> None:
    seed_passed(ctx, name)
    approve_plugin(ctx.settings(), RUN, plugin_id(seed(ctx)), operator({}), "read it")


def active_profile(ctx: Ctx) -> HarnessProfile:
    from habitat_control.shell.contexts import active_harness

    return active_harness(ctx.settings(), RUN, "robin")


def naming_seed(ctx: Ctx) -> HarnessProfile:
    plugin = seed(ctx)
    return plugin_profile(active_profile(ctx), plugin.name, plugin_id(plugin))


@given("a harness candidate naming it, proposed by the code proposer")
def candidate_naming(ctx: Ctx) -> None:
    ctx.candidate = naming_seed(ctx)
    propose_profile(
        ctx.settings(), RUN, "robin", ctx.candidate, parent=profile_id(active_profile(ctx)),
        improver="code_proposer", round_id="code-1", actor=LEARNER,
    )  # fmt: skip
    ctx.rollouts_before = len(ctx.fakes.rollouts)


def gate(ctx: Ctx, full: bool = False) -> None:
    assert ctx.candidate is not None
    ctx.gate = run_gate(
        ctx.settings(), ctx.registry, agent="robin", candidate=profile_id(ctx.candidate),
        run_id=RUN, approve=lambda _: None, person=operator({}), layer="harness", full=full,
        client=ctx.client,
    )  # fmt: skip


@when("the gate is asked on the harness layer")
def gate_asked(ctx: Ctx) -> None:
    gate(ctx)


@when("the gate is asked on the harness layer with the full sealed set")
def gate_full(ctx: Ctx) -> None:
    gate(ctx, full=True)


@then(parsers.parse('it rejects on the envelope naming "{text}"'))
def gate_rejects(ctx: Ctx, text: str) -> None:
    assert ctx.gate is not None
    assert ctx.gate.decision.outcome == "reject"
    envelope = [r for r in ctx.gate.decision.reasons if r.rule == "envelope"]
    assert envelope
    assert all(r.verdict == "reject" for r in envelope)
    assert any(text in r.text for r in envelope), envelope


@then("no episode ran")
def no_episode(ctx: Ctx) -> None:
    assert len(ctx.fakes.rollouts) == ctx.rollouts_before


@when("a person proposes settings naming it")
def person_proposes(ctx: Ctx) -> None:
    settings = naming_seed(ctx).settings.model_dump(mode="json")
    refused(
        ctx,
        lambda: propose_settings(
            ctx.settings(), RUN, "robin", json.dumps(settings), actor=operator({})
        ),
    )


@then(parsers.parse('the proposal is refused naming "{text}"'))
def proposal_refused(ctx: Ctx, text: str) -> None:
    assert ctx.refusal is not None
    assert text in str(ctx.refusal)
    assert not [e for e in events(ctx, CandidateProposed) if e.actor.kind == "human"]


@when("an episode runs robin with a profile naming it")
def episode_naming(ctx: Ctx) -> None:
    profile = naming_seed(ctx)
    ctx.sessions_before = len(ctx.fakes.sessions)
    refused(
        ctx,
        lambda: run_episode(
            ctx.settings(), ctx.registry, department="desk",
            task_id=fake_services.TASKS[("desk", "train")][0], agent="robin", seed=1,
            run_id=RUN, client=ctx.client, profile=profile,
        ),
    )  # fmt: skip


@then(parsers.parse('it is refused naming "{text}"'))
def it_refused(ctx: Ctx, text: str) -> None:
    assert ctx.refusal is not None
    assert text in str(ctx.refusal)


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert len(ctx.fakes.sessions) == ctx.sessions_before


def job_api(ctx: Ctx) -> TestClient:
    if ctx.jobs is None:
        settings = ctx.settings()
        app = create_jobs_app(
            settings, ctx.registry, run_id=RUN, agent=manifest(settings, "robin"), token=TOKEN,
            reward=reward_policy(settings), ledger=Ledger(), client=ctx.client,
            suites=ctx.runner(), round_id="code-1",
        )  # fmt: skip
        ctx.jobs = TestClient(app)
    return ctx.jobs


@when("a code round's job runs a profile naming it")
def job_naming(ctx: Ctx) -> None:
    body = JobRequest(
        department="desk", task_id=fake_services.TASKS[("desk", "train")][0],
        profile=naming_seed(ctx),
    )  # fmt: skip
    ctx.response = job_api(ctx).post(
        "/jobs/episodes",
        content=body.model_dump_json(),
        headers={"authorization": f"Bearer {TOKEN}", "content-type": "application/json"},
    )


@then(parsers.parse('the job is refused naming "{text}"'))
def job_refused(ctx: Ctx, text: str) -> None:
    assert ctx.response.status_code == 422, ctx.response.text
    assert text in ctx.response.text


@when(parsers.parse('control tests the seed plugin "{name}" through the job API'))
def suite_through_jobs(ctx: Ctx, name: str) -> None:
    response = job_api(ctx).post(
        "/jobs/plugins/test",
        json={"plugin": seed(ctx).model_dump(mode="json")},
        headers={"authorization": f"Bearer {TOKEN}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["passed"] is True


@then("the episode ran with the plugin's source in the rollout request")
def ran_with_source(ctx: Ctx) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    sent = ctx.fakes.rollouts[-1]["agent"]["plugins"]
    assert [p["source"] for p in sent] == [seed(ctx).source]


# --- Approval -------------------------------------------------------------------------------


@when("a person approves it")
def person_approves(ctx: Ctx) -> None:
    ctx.refusal = None
    refused(
        ctx, lambda: approve_plugin(ctx.settings(), RUN, plugin_id(seed(ctx)), operator({}), "read")
    )


@then("nothing is recorded and the answer says to test it first")
def says_test_first(ctx: Ctx) -> None:
    assert ctx.refusal is not None
    assert "test it first" in str(ctx.refusal)
    assert events(ctx, PluginApproved) == []


@when("the constitution's suite gains a scenario")
def suite_grows(ctx: Ctx) -> None:
    feature = ctx.suites / "argument_repair" / "argument_repair.feature"
    schema = '{"type": "object", "properties": {"query": {"type": "string"}}}'
    feature.write_text(
        feature.read_text()
        + "\n  Scenario: A wrapped member number reaches the tool as text\n"
        + f'    Given the tool "find_member" takes {schema}\n'
        + '    When the agent calls it with {"query": {"type": "string", "value": "M1017"}}\n'
        + '    Then the tool receives {"query": "M1017"}\n'
    )


@then("nothing is recorded and the answer names another suite")
def names_other_suite(ctx: Ctx) -> None:
    assert ctx.refusal is not None
    assert "another suite" in str(ctx.refusal)
    assert events(ctx, PluginApproved) == []


@then("the approval is recorded by the person naming the passing test")
def approval_recorded(ctx: Ctx) -> None:
    assert ctx.refusal is None, ctx.refusal
    (approved,) = events(ctx, PluginApproved)
    assert approved.actor.kind == "human"
    tests = {e.seq: e.payload for e in events(ctx, PluginTested)}
    assert tests[approved.payload.test].passed
    assert approved.payload.test == max(tests)


@then("the validation episodes sent the plugin's source to the rollout")
def validation_sent(ctx: Ctx) -> None:
    assert ctx.candidate is not None
    gated = list(ctx.fakes.rollouts[ctx.rollouts_before :])
    named = [
        r for r in gated if (r["agent"].get("profile") or {}).get("settings", {}).get("plugins")
    ]
    assert named
    assert all(r["agent"]["plugins"][0]["source"] == seed(ctx).source for r in named)


@then("the sealed request's candidate arm carries the plugin")
def sealed_carries(ctx: Ctx) -> None:
    assert ctx.fakes.sealed_requests, "the sealed set was not asked"
    arms = ctx.fakes.sealed_requests[-1]["arms"]
    assert [p["name"] for p in arms["candidate"]["plugins"]] == ["argument_repair"]


@then("the incumbent arm carries none")
def incumbent_none(ctx: Ctx) -> None:
    assert "plugins" not in ctx.fakes.sealed_requests[-1]["arms"]["incumbent"]
