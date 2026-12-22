"""Step definitions for features/owned_training_removed.feature (design note 121). Pure where
it can be: the workspace's validation and the registry's fold; the repository and the Makefile
are read as files."""

import re
import subprocess
from pathlib import Path

import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.approvals import Answer, Pending, answer, pending
from habitat_core.context import context_id
from habitat_core.events import (
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateProposed,
    GateDecided,
    Log,
    TriageDecided,
)
from habitat_core.problems import Problem
from habitat_core.registry import Registry, active_artefact, registry
from habitat_core.workspace import RawFile, Workspace, validate_workspace
from tests.registry_logs import FIRST, GATE, LEARNER, SEED, SYSTEM, register, started
from tests.workspaces import REFERENCE, REPO, raw_reference

scenarios("owned_training_removed.feature")

ROUTE = "sha256:" + "b" * 64
ROUTE_SEED = "sha256:" + "c" * 64


class Ctx:
    def __init__(self) -> None:
        self.agent: dict[str, object] = {}
        self.validated: Workspace | tuple[object, ...] | None = None
        self.help = ""
        self.log: Log = ()
        self.found: Registry | None = None
        self.waiting: tuple[Pending, ...] = ()
        self.answered: Answer | Problem | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('an agent manifest with "owned_model: true"'))
def owned_manifest(ctx: Ctx) -> None:
    ctx.agent = yaml.safe_load((REFERENCE / "agents" / "ava.yaml").read_text(encoding="utf-8"))
    ctx.agent["owned_model"] = True


@when("the workspace is validated")
def validated(ctx: Ctx) -> None:
    raw = raw_reference()
    agents = tuple(
        RawFile(name=f.name, data=ctx.agent) if f.name == "agents/ava.yaml" else f
        for f in raw.agents
    )
    ctx.validated = validate_workspace(raw.model_copy(update={"agents": agents}))


@then(parsers.parse('it is refused naming the removed field "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.validated, tuple), "the workspace was accepted"
    text = " ".join(str(p) for p in ctx.validated)
    assert name in text, text
    assert "removed" in text, text


@when("the repository is read")
def repository(ctx: Ctx) -> None:
    ctx.help = subprocess.run(
        ["make", "-s", "-C", str(REPO), "help"], capture_output=True, text=True, check=True
    ).stdout


def tracked(*patterns: str) -> list[str]:
    found = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", *patterns], capture_output=True, text=True, check=True
    )
    return [line for line in found.stdout.splitlines() if line]


@then("there is no trainer app, model round, model route, model gate or owned-model view")
def nothing_owned(ctx: Ctx) -> None:
    assert not (REPO / "apps" / "trainer").exists()
    names = (
        "model_round", "improve_model", "model_routes", "triage_jobs", "model_gate",
        "model_layer",
    )  # fmt: skip
    left = [
        path
        for path in tracked("apps", "packages", "web/src", "web/tests", "scripts")
        if any(n in Path(path).name for n in names) and (REPO / path).exists()
    ]
    assert left == [], left
    # Note 047's owned-model view: its projection and its adapters. Note 129's Model view
    # (routes and the model frontier) is a different view and shows no owned model.
    assert not (REPO / "web" / "src" / "model" / "view.ts").exists()
    model_files = [p for p in tracked("web/src") if "/model/" in p or "ModelView" in p]
    owned = [p for p in model_files if "adapter" in (REPO / p).read_text(encoding="utf-8").lower()]
    assert owned == [], owned


@then('"make help" lists none of train, serve-owned and gate-model')
def help_lists_none(ctx: Ctx) -> None:
    names = {
        re.sub(r"\x1b\[[0-9;]*m", "", line.split()[0])
        for line in ctx.help.splitlines()
        if line.startswith("  ")
    }
    assert names
    assert not names & {"train", "serve-owned", "gate-model", "trainer-check", "trainer-ci"}


@then("scripts/check.py names no native-only project")
def no_native_only(ctx: Ctx) -> None:
    text = (REPO / "scripts" / "check.py").read_text(encoding="utf-8")
    assert "trainer" not in text
    assert "NATIVE_ONLY" not in text


@given(
    "a run log recorded with a model-layer proposal, a model-layer promotion and a triage decision"
)
def owned_log(ctx: Ctx) -> None:
    log = register(register(started(), SEED), FIRST, (context_id(SEED),))
    log = add(log, promote("context", context_id(SEED), None, None, "seed"), SYSTEM)
    log = add(
        log,
        ArtefactRegistered(artefact_id=ROUTE_SEED, kind="model", level=0, parents=()),
        SYSTEM,
    )
    log = add(log, promote("model", ROUTE_SEED, None, None, "seed"), SYSTEM)
    log = add(
        log,
        TriageDecided(
            agent="ava",
            department="retail",
            task_id="1",
            split="train",
            seed=0,
            route=ROUTE_SEED,
            backend="rented",
            label="return",
            correct=True,
            purpose="collect",
            round="model-1",
        ),
        SYSTEM,
    )
    log = add(
        log,
        ArtefactRegistered(artefact_id=ROUTE, kind="model", level=0, parents=(ROUTE_SEED,)),
        SYSTEM,
    )
    log = add(
        log,
        CandidateProposed(
            agent="ava",
            layer="model",
            candidate=ROUTE,
            parent=ROUTE_SEED,
            improver="sft",
            round="model-1",
        ),
        LEARNER,
    )
    decided = len(log)
    log = add(log, gate_decided("model", ROUTE, ROUTE_SEED), GATE)
    log = add(log, promote("model", ROUTE, ROUTE_SEED, decided, "gate"), GATE)
    log = add(
        log,
        CandidateProposed(
            agent="ava",
            layer="context",
            candidate=context_id(FIRST),
            parent=context_id(SEED),
            improver="gepa",
            round="context-1",
        ),
        LEARNER,
    )
    decided = len(log)
    log = add(log, gate_decided("context", context_id(FIRST), context_id(SEED)), GATE)
    log = add(log, promote("context", context_id(FIRST), context_id(SEED), decided, "gate"), GATE)
    ctx.log = log


def add(log: Log, payload: object, actor: object) -> Log:
    from tests.factories import add as add_event

    return add_event(log, payload, actor)  # type: ignore[arg-type]


def promote(
    layer: str, artefact: str, previous: str | None, gate: int | None, reason: str
) -> ArtefactPromoted:
    return ArtefactPromoted(
        agent="ava",
        layer=layer,  # type: ignore[arg-type]
        artefact=artefact,
        previous=previous,
        gate=gate,
        reason=reason,
    )


def gate_decided(layer: str, candidate: str, incumbent: str) -> GateDecided:
    return GateDecided(
        agent="ava",
        layer=layer,  # type: ignore[arg-type]
        candidate=candidate,
        incumbent=incumbent,
        outcome="promote",
        mode="autonomous",
        reasons=(),
        validation=None,
        sealed=None,
    )


@when("the log is read and its registry folded")
def folded(ctx: Ctx) -> None:
    ctx.found = registry(ctx.log)


@then("it loads and the events stay in its history")
def in_history(ctx: Ctx) -> None:
    assert ctx.found is not None
    promotions = [(h.layer, h.artefact) for h in ctx.found.history if h.kind == "promote"]
    assert ("model", ROUTE) in promotions
    assert ("model", ROUTE_SEED) in promotions
    assert any(isinstance(e.payload, TriageDecided) for e in ctx.log)
    assert any(c.layer == "model" for c in ctx.found.candidates)


@then("the active context and harness are those the log's other events set")
def actives(ctx: Ctx) -> None:
    assert ctx.found is not None
    assert active_artefact(ctx.found, "ava", "context") == context_id(FIRST)
    assert active_artefact(ctx.found, "ava", "harness") is None
    assert all(row.layer != "model" for row in ctx.found.active)


@given("a run log recorded with a model-layer gate decision held for a person")
def held_model_decision(ctx: Ctx) -> None:
    log = register(started(), SEED)
    log = add(log, promote("context", context_id(SEED), None, None, "seed"), SYSTEM)
    log = add(
        log,
        ArtefactRegistered(artefact_id=ROUTE_SEED, kind="model", level=0, parents=()),
        SYSTEM,
    )
    log = add(log, promote("model", ROUTE_SEED, None, None, "seed"), SYSTEM)
    log = add(
        log,
        ArtefactRegistered(artefact_id=ROUTE, kind="model", level=0, parents=(ROUTE_SEED,)),
        SYSTEM,
    )
    log = add(
        log,
        CandidateProposed(
            agent="ava",
            layer="model",
            candidate=ROUTE,
            parent=ROUTE_SEED,
            improver="sft",
            round="model-1",
        ),
        LEARNER,
    )
    held = gate_decided("model", ROUTE, ROUTE_SEED).model_copy(
        update={"outcome": "hold", "mode": "supervised"}
    )
    ctx.log = add(log, held, GATE)


@when("its decisions that wait for a person are listed, and a person approves it")
def listed_and_answered(ctx: Ctx) -> None:
    ctx.waiting = pending(ctx.log, "ava", "model")
    ctx.answered = answer(ctx.log, "ava", "model", len(ctx.log) - 1, approve=True, reason="ok")


@then("none waits, and the approval is refused naming note 121")
def none_waits(ctx: Ctx) -> None:
    assert ctx.waiting == ()
    assert isinstance(ctx.answered, Problem)
    assert "note 121" in ctx.answered.message
