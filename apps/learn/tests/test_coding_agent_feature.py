"""Step definitions for features/coding_agent.feature (design note 109 §1, §5, §7). Offline.

The workshop's department is scripted (`workshop_jobs`): cancelling an order before looking it
up fails unless the profile names the guard `lookup_before_write`. Coding models are scripted
per turn and reached through the round's `Models`, whose admission the scenarios watch. The
last scenario runs the real GEPA engine through the real job client over httpx's mock
transport: episodes, the ladder and admission.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import HarnessEnvelope
from habitat_core.harness import HarnessProfile, settings_text
from habitat_core.learning import HarnessRequest, HarnessResult, LearnTask
from habitat_core.weakness import clusters as mined
from habitat_core.weakness import route
from habitat_core.workshop import Bundle, BundlePlugin, bundle_text, parse_bundle
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.coding import TURN_LIMIT, Loop
from habitat_learn.core.mining import failure_of
from habitat_learn.core.workspace import Workspace
from habitat_learn.shell.coding_agent import CodingAgent
from habitat_learn.shell.harness_round import component_order, run_harness_round
from habitat_learn.shell.jobs import JobClient
from habitat_learn.shell.models import Models, text_model
from habitat_learn.shell.workshop import Workshop

from .archives import HARNESS
from .workshop_jobs import (
    CANCEL,
    GUARD,
    GUARD_ID,
    SUITE,
    TOOLS,
    Admissions,
    ScriptedAPI,
    ScriptedLM,
    action,
    brief_cluster,
    drafts_the_guard,
    guard_manifest,
    guard_source,
    manifest_of,
    played,
    turn,
)

scenarios("coding_agent.feature")

CODING = ModelEndpoint(role="reflect.code", model="scripted", base_url="http://x", governed=False)
SETTINGS = ModelEndpoint(
    role="reflect.harness", model="scripted", base_url="http://x", governed=False
)
REPAIR = BundlePlugin.model_validate(
    {
        "source": "def on_call(event, state):\n    return None\n",
        "manifest": {"kind": "argument_repair"},
    }
)


def train(task_id: str) -> LearnTask:
    return LearnTask(department="retail", task_id=task_id, split="train")


def validation(task_id: str) -> LearnTask:
    return LearnTask(department="retail", task_id=task_id, split="validation")


@dataclass
class Ctx:
    tmp: Path
    parent: Bundle = field(default_factory=Bundle)
    api: ScriptedAPI = field(default_factory=ScriptedAPI)
    workshop: Workshop | None = None
    reply: Callable[[list[dict[str, Any]], int], str] = lambda _m, _n: "Nothing to do."
    coding: ScriptedLM | None = None
    admissions: Admissions = field(default_factory=Admissions)
    space: Workspace | None = None
    loop: Loop | None = None
    proposed: dict[str, str] = field(default_factory=dict[str, str])
    result: HarnessResult | None = None
    validation_episodes: list[str] = field(default_factory=lambda: list[str]())
    context_episodes: list[str] = field(default_factory=lambda: list[str]())

    def request(self, **changes: Any) -> HarnessRequest:
        fields: dict[str, Any] = {
            "agent": "ava",
            "round": "h1",
            "active": HarnessProfile(agent="ava", harness=HARNESS),
            "envelope": HarnessEnvelope(),
            "train": (train("c1"), train("p1"), train("c2"), train("m1"), train("p2")),
            "validation": (validation("v1"), validation("v2")),
            "budget": 20,
            "minibatch": 2,
            "reflection": SETTINGS,
            "jobs_url": "http://jobs",
            "run_dir": str(self.tmp / "round"),
            "bundle": dict(self.parent.plugins),
            "coding": CODING,
            "tools": TOOLS,
            "suites": {GUARD: SUITE},
            **changes,
        }
        return HarnessRequest.model_validate(fields)

    def seen(self, task: LearnTask, episode: str) -> None:
        assert self.workshop is not None
        self.workshop.seen("seed", played(task, episode))


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def workshop(ctx: Ctx) -> Workshop:
    assert ctx.workshop is not None
    return ctx.workshop


# --- B109.3: the workspace --------------------------------------------------------------------


@given("a harness round whose job results include train and validation episodes")
def round_results(ctx: Ctx) -> None:
    ctx.parent = Bundle(plugins={"repair_order_id": REPAIR})
    ctx.workshop = Workshop(ctx.request(), ctx.api, log=lambda _: None)
    ctx.seen(train("c1"), "e-1")
    ctx.seen(train("c2"), "e-2")
    ctx.seen(train("p1"), "e-3")
    ctx.seen(validation("v1"), "e-4")
    ctx.validation_episodes.append("e-4")


@given("clusters routed to harness code and to the context")
def two_surfaces(ctx: Ctx) -> None:
    ctx.seen(train("m1"), "e-5")
    ctx.context_episodes.append("e-5")
    surfaces = {c.cluster.id: c.surface for c in workshop(ctx).clusters()}
    assert sorted(surfaces.values()) == ["context", "harness_code"], surfaces


@when("the coding agent's workspace is built")
def build_workspace(ctx: Ctx) -> None:
    found = workshop(ctx)
    cluster = next(c.cluster for c in found.clusters() if c.surface == "harness_code")
    child = Bundle(
        plugins={
            **ctx.parent.plugins,
            GUARD: BundlePlugin(
                source=guard_source(), manifest=manifest_of(cluster.id, list(cluster.episodes))
            ),
        }
    )
    # An earlier proposal of the round, refused at the people's suite.
    ctx.api.ladder_fails = True
    found.proposed(bundle_text(child), found.seed)
    refused = found.profile(ctx.request().active, bundle_text(child))
    assert isinstance(refused, tuple)
    ctx.space = found.workspace(found.seed)


def space(ctx: Ctx) -> Workspace:
    assert ctx.space is not None
    return ctx.space


@then(
    "it holds the harness-code clusters' train traces, the people's suites, the parent's plugins "
    "and the earlier candidates"
)
def holds_train_evidence(ctx: Ctx) -> None:
    files = space(ctx).files
    harness = [c.cluster for c in workshop(ctx).clusters() if c.surface == "harness_code"]
    assert [sorted(c.episodes) for c in harness] == [["e-1", "e-2"]]
    assert {"traces/e-1.md", "traces/e-2.md"} <= set(files)
    assert "Customer: Please cancel my order #Wc1." in files["traces/e-1.md"]
    cluster_files = [p for p in files if p.startswith("clusters/")]
    assert len(cluster_files) == 1
    assert harness[0].id in files[cluster_files[0]]
    assert files[f"suites/{GUARD}/{GUARD}.feature"] == SUITE
    assert files["bundle/repair_order_id/plugin.py"] == REPAIR.source
    assert json.loads(files["bundle/repair_order_id/manifest.json"])["kind"] == "argument_repair"
    assert files[f"candidates/1/{GUARD}/plugin.py"] == guard_source()
    assert "suite" in files["results/1.md"]
    assert {"protocol.md", "kinds.md"} <= set(files)


@then("no validation trace, no context cluster, no reward file and no sealed property")
def holds_nothing_else(ctx: Ctx) -> None:
    files = space(ctx).files
    for episode in (*ctx.validation_episodes, *ctx.context_episodes):
        assert f"traces/{episode}.md" not in files
        assert not any(episode in text for text in files.values()), episode
    context = [c.cluster.id for c in workshop(ctx).clusters() if c.surface == "context"]
    assert context
    assert not any(cid in text for cid in context for text in files.values())
    for path in files:
        assert not re.search(r"reward|sealed|propert|grader|gold", path), path
    assert not any("properties.yaml" in text or "plugins-sealed" in text for text in files.values())


# --- B109.4: the loop -------------------------------------------------------------------------


@given(parsers.parse('a coding model that writes "{path}"'))
def writes_outside(ctx: Ctx, path: str) -> None:
    ctx.parent = Bundle(plugins={"repair_order_id": REPAIR})
    ctx.reply = lambda m, _n: (
        action(tool="write", path=path, text="def on_call(event, state):\n    return 1\n")
        if turn(m) == 1
        else "That is all."
    )


@given(parsers.parse('a coding model that drafts a plugin importing "{module}" and submits it'))
def drafts_import(ctx: Ctx, module: str) -> None:
    source = f"import {module}\n\n\ndef on_call(event, state):\n    return None\n"

    def reply(messages: list[dict[str, Any]], _n: int) -> str:
        cluster, episodes = brief_cluster(messages)
        manifest = guard_manifest(cluster, episodes)
        steps = [
            action(tool="write", path="draft/guard_os/plugin.py", text=source),
            action(tool="write", path="draft/guard_os/manifest.json", text=json.dumps(manifest)),
            action(tool="submit"),
        ]
        at = turn(messages)
        return steps[at - 1] if at <= len(steps) else "I give up."

    ctx.reply = reply


@given("a coding model that only ever lists files")
def only_lists(ctx: Ctx) -> None:
    ctx.reply = lambda _m, _n: action(tool="list", dir=".")


@when("the loop runs")
def loop_runs(ctx: Ctx) -> None:
    request = ctx.request()
    ctx.workshop = Workshop(request, ctx.api, log=lambda _: None)
    ctx.seen(train("c1"), "e-1")
    ctx.coding = ScriptedLM(ctx.reply)
    coding = ctx.coding
    models = Models(build=lambda _: coding, admission=ctx.admissions)
    agent = CodingAgent(
        ctx.workshop, models.reflection(CODING, text_model), settings=None, log=lambda _: None
    )
    seed = {"bundle": ctx.workshop.seed, "settings": settings_text(request.active.settings)}
    proposal, _ = agent.reflect(seed, {"bundle": [{"Task": "retail task c1"}]}, ["bundle"])
    ctx.proposed = proposal.new_texts
    ctx.loop = agent.last


def loop(ctx: Ctx) -> Loop:
    assert ctx.loop is not None
    return ctx.loop


@then("the write is refused and the bundle is unchanged")
def write_refused(ctx: Ctx) -> None:
    found = loop(ctx)
    assert any("refused" in o and "draft/" in o for o in found.observations), found.observations
    assert found.draft == {}
    assert found.submitted is None
    assert ctx.proposed == {}, "no child: the parent's bundle stays"
    assert workshop(ctx).workspace(workshop(ctx).seed).files[
        "bundle/repair_order_id/plugin.py"
    ] == (REPAIR.source)


@then("the submission is refused with the check's problems")
def submission_refused(ctx: Ctx) -> None:
    refusals = [o for o in loop(ctx).observations if o.startswith("submission refused")]
    assert len(refusals) == 1, loop(ctx).observations
    assert "a plugin may not import os" in refusals[0]


@then("the loop answers the parent's bundle unchanged")
def answers_parent(ctx: Ctx) -> None:
    assert loop(ctx).submitted is None
    assert ctx.proposed == {}


@then(parsers.parse("it ends after {n:d} model calls"))
def ends_after(ctx: Ctx, n: int) -> None:
    assert n == TURN_LIMIT
    assert ctx.coding is not None
    assert len(ctx.coding.history) == n
    assert loop(ctx).turns == n
    assert loop(ctx).ended
    assert ctx.proposed == {}


@then(parsers.parse('each call was admitted on the meter under "{role}"'))
def admitted_under(ctx: Ctx, role: str) -> None:
    assert ctx.coding is not None
    assert len(ctx.admissions.asked) == len(ctx.coding.history)
    assert all(a.role == role for a in ctx.admissions.asked)


# --- B109.12: the round -----------------------------------------------------------------------


@given("a harness round with a scripted job API on which cancelling before a lookup fails")
def scripted_round(ctx: Ctx) -> None:
    ctx.api = ScriptedAPI()


@given(
    parsers.parse('a scripted coding model that drafts "{name}" for that cluster and submits it')
)
def scripted_coder(ctx: Ctx, name: str) -> None:
    assert name == GUARD
    ctx.reply = drafts_the_guard


@when("the real GEPA engine runs the round")
def engine_runs(ctx: Ctx) -> None:
    request = ctx.request(budget=24, seed=3)
    transport = httpx.MockTransport(ctx.api.handle)
    jobs = JobClient(
        "http://jobs", "token-1", httpx.Client(base_url="http://jobs", transport=transport)
    )
    ctx.coding = ScriptedLM(ctx.reply)
    coding = ctx.coding
    settings = ScriptedLM(lambda _m, _n: "I would keep the settings as they are.")

    def build(endpoint: ModelEndpoint) -> ScriptedLM:
        return coding if endpoint.role == CODING.role else settings

    ctx.workshop = Workshop(request, jobs, log=lambda _: None)
    ctx.result = run_harness_round(
        request,
        jobs,
        log=lambda _: None,
        models=Models(build=build, admission=jobs),
        workshop=ctx.workshop,
    )


def result(ctx: Ctx) -> HarnessResult:
    assert ctx.result is not None
    return ctx.result


@then("the bundle child climbed the ladder through the job API")
def climbed(ctx: Ctx) -> None:
    assert ctx.api.ladders, "the ladder was asked"
    first = ctx.api.ladders[0]
    assert set(first.bundle) == {GUARD}
    assert first.parent == {}
    assert first.bundle[GUARD].manifest.kind == "prerequisite_guard"
    assert set(ctx.api.tokens) == {"Bearer token-1"}
    guarded = [e for e in ctx.api.episodes if e.profile and GUARD in e.profile.settings.plugins]
    assert guarded, "the child ran episodes once it climbed"
    assert all(e.profile and e.profile.settings.plugins[GUARD] == GUARD_ID for e in guarded)
    coded = [a for a in ctx.api.admissions if a.role == CODING.role]
    assert coded
    assert ctx.coding is not None
    assert len(coded) == len(ctx.coding.history), "every coding call was admitted"


@then("it was admitted on a second minibatch disjoint from the first")
def admitted_second(ctx: Ctx) -> None:
    decided = workshop(ctx).admissions
    assert decided, "a bundle child was played on a second minibatch"
    admitted = [a for a in decided if a.admitted]
    assert admitted
    for found in decided:
        assert found.second
        assert len(found.second) <= len(found.first)
        assert not set(found.second) & set(found.first)
        assert not set(found.second) & set(found.excluded)
        assert all(key.split("/")[2].startswith("c") for key in found.excluded)
    # The parent and the child both played the second minibatch's tasks.
    first = admitted[0]
    played_by = {
        (e.task_id, bool(e.profile and GUARD in e.profile.settings.plugins))
        for e in ctx.api.episodes
    }
    for key in first.second:
        task_id = key.split("/")[2]
        assert (task_id, True) in played_by
        assert (task_id, False) in played_by


@then("it is the round's best")
def is_best(ctx: Ctx) -> None:
    found = result(ctx)
    assert found.best != 0
    best = found.candidates[found.best]
    assert best.bundle is not None
    assert GUARD in best.bundle
    assert best.settings.plugins == {GUARD: GUARD_ID}
    assert best.validation == 1.0
    assert found.candidates[0].validation == 0.0
    assert found.retired == (), "the guard fired in the best's selection episodes"
    text = parse_bundle(bundle_text(Bundle(plugins=best.bundle)))
    assert isinstance(text, Bundle)


@then("the round reports every cluster with its surface")
def reports_clusters(ctx: Ctx) -> None:
    found = result(ctx)
    writes = frozenset(t.name for t in TOOLS if t.kind == "write")
    failed = [r for r in ctx.api.results if r.outcome == "fail"]
    expected = mined(failure_of(r, writes) for r in failed)
    assert [c.cluster for c in found.clusters] == list(expected)
    assert all(c.surface == route(c.cluster) for c in found.clusters)
    surfaces = {c.cluster.id: c.surface for c in found.clusters}
    assert surfaces == {
        f"DB/write_without_lookup/{CANCEL}": "harness_code",
        "DB/missing_write/orders": "context",
    }


# --- Design note 131 ----------------------------------------------------------------------


@then(parsers.parse("a request naming the components {names} walks settings first"))
def settings_first(ctx: Ctx, names: str) -> None:
    named = tuple(n.strip() for n in names.split(","))
    request = ctx.request(components=named)
    assert component_order(request.components) == ("settings", "bundle")


@then("a request naming no components walks the bundle first")
def bundle_first(ctx: Ctx) -> None:
    request = ctx.request()
    assert "components" not in request.model_dump(mode="json")
    assert component_order(request.components) == ("bundle", "settings")
