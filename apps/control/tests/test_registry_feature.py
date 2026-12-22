"""Step definitions for features/registry.feature (design note 020). Offline: fake services."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from habitat_core.context import AgentContext, Lesson, context_id
from habitat_core.events import ArtefactPromoted, ArtefactRegistered, GateDecided, RolledBack
from habitat_core.gate import Reason
from habitat_core.jsonl import Loaded, load
from habitat_core.registry import active_artefact, registry
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.artefacts import ArtefactError, FileArtefactStore, put_context
from habitat_control.shell.contexts import operator, propose, roll_back
from habitat_control.shell.runner import EpisodeError, Settings, event_store, run_episode

from .fake_services import DEFAULTS, HARNESS, REGISTRY, FakeServices, copy_reference, settings_for

scenarios("registry.feature")

RUN = "commerce-demo"
CANDIDATE = AgentContext(
    agent="ava",
    harness=HARNESS,
    instructions={**DEFAULTS, "resolve": "Follow the policy. Quote order ids with their #."},
    lessons=(Lesson(text="Order ids start with #.", cites=("e1",)),),
)
SEED = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.settings: Settings = settings_for(copy_reference(tmp), tmp / "runs")
        self.fakes = FakeServices()
        self.error: Exception | None = None
        self.before = ""
        self.store = FileArtefactStore(tmp / "runs" / "artefacts")
        self.stored = ""

    def run(self, task: str, agent: str = "ava") -> None:
        run_episode(
            self.settings, REGISTRY, department="retail", task_id=task, agent=agent, seed=0,
            run_id=RUN, client=self.fakes.client,
        )  # fmt: skip

    def log_text(self) -> str:
        path = self.settings.data_dir / RUN / "events.jsonl"
        return path.read_text() if path.exists() else ""

    def loaded(self) -> Loaded:
        found = load(self.log_text())
        assert isinstance(found, Loaded), found
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('a run in which "{agent}" has run one episode'))
def one_episode(ctx: Ctx, agent: str) -> None:
    ctx.run("1", agent)


@when(parsers.parse('a context owned by "{owner}" is proposed for "{agent}"'))
def propose_foreign(ctx: Ctx, owner: str, agent: str) -> None:
    ctx.before = ctx.log_text()
    foreign = CANDIDATE.model_copy(update={"agent": owner})
    try:
        propose(
            ctx.settings, RUN, agent, foreign,
            parent=context_id(SEED), improver="gepa", round_id="r1",
        )  # fmt: skip
    except EpisodeError as error:
        ctx.error = error


@then("it is refused naming the agent")
def refused_agent(ctx: Ctx) -> None:
    assert isinstance(ctx.error, EpisodeError)
    assert "belongs to 'ben'" in str(ctx.error)


@then("the run's log is unchanged")
def unchanged(ctx: Ctx) -> None:
    assert ctx.log_text() == ctx.before


@given("a stored context artefact")
def stored(ctx: Ctx) -> None:
    ctx.stored = put_context(ctx.store, CANDIDATE)


@when("its file is edited on disk")
def edit(ctx: Ctx) -> None:
    path = ctx.store.directory / (ctx.stored.removeprefix("sha256:") + ".json")
    path.write_text(path.read_text().replace("Quote", "Never quote"))


@then("reading it is refused")
def read_refused(ctx: Ctx) -> None:
    with pytest.raises(ArtefactError, match="does not match"):
        ctx.store.get(ctx.stored)


@given("a new run")
def new_run(ctx: Ctx) -> None:
    assert ctx.log_text() == ""


@when(parsers.parse('agent "{agent}" runs retail task "{task}"'))
def agent_runs(ctx: Ctx, agent: str, task: str) -> None:
    ctx.run(task, agent)


@then("the seed context is registered and promoted once, by the system")
def seeded_once(ctx: Ctx) -> None:
    log = ctx.loaded().log
    # The harness layer seeds itself beside the context since Phase 5 (B040.6).
    registered = [
        e for e in log if isinstance(e.payload, ArtefactRegistered) and e.payload.kind == "context"
    ]
    promoted = [
        e for e in log if isinstance(e.payload, ArtefactPromoted) and e.payload.layer == "context"
    ]
    assert [e.payload.artefact_id for e in registered] == [context_id(SEED)]  # type: ignore[union-attr]
    assert [(e.payload.artefact, e.actor.kind) for e in promoted] == [  # type: ignore[union-attr]
        (context_id(SEED), "system")
    ]


@then("both episodes record the seed's id")
def both_seed(ctx: Ctx) -> None:
    started = [e.payload for e in ctx.loaded().log if e.payload.type == "EpisodeStarted"]
    assert [s.context for s in started] == [context_id(SEED)] * 2  # type: ignore[union-attr]


@given(parsers.parse('a run in which a candidate context for "{agent}" was promoted by a person'))
def promoted_candidate(ctx: Ctx, agent: str) -> None:
    ctx.run("1", agent)
    propose(
        ctx.settings, RUN, agent, CANDIDATE,
        parent=context_id(SEED), improver="gepa", round_id="r1",
    )  # fmt: skip
    store = event_store(ctx.settings, RUN)
    decided = store.append(
        GateDecided(
            agent=agent,
            layer="context",
            candidate=context_id(CANDIDATE),
            incumbent=context_id(SEED),
            outcome="promote",
            mode="supervised",
            reasons=(Reason(rule="validation", verdict="pass", text="gained"),),
            validation=None,
            sealed=None,
        ),
        operator().model_copy(update={"kind": "system", "id": "gate"}),
        datetime.now(UTC),
    )
    store.append(
        ArtefactPromoted(
            agent=agent,
            layer="context",
            artefact=context_id(CANDIDATE),
            previous=context_id(SEED),
            gate=decided.seq,
            reason="approved",
        ),
        operator(),
        datetime.now(UTC),
    )
    ctx.fakes.rollouts.clear()


@then("the rollout received the candidate's instructions and lessons")
def rollout_got_candidate(ctx: Ctx) -> None:
    sent = ctx.fakes.rollouts[-1]["agent"]["context"]
    assert sent["instructions"] == CANDIDATE.instructions
    assert sent["lessons"] == [{"text": "Order ids start with #.", "cites": ["e1"]}]


@then("the episode records the candidate's id")
def records_candidate(ctx: Ctx) -> None:
    started = [e.payload for e in ctx.loaded().log if e.payload.type == "EpisodeStarted"]
    assert started[-1].context == context_id(CANDIDATE)  # type: ignore[union-attr]


@when(parsers.parse('the operator rolls "{agent}" back'))
def operator_rolls_back(ctx: Ctx, agent: str) -> None:
    roll_back(ctx.settings, RUN, agent, to=None, reason="regression seen", actor=operator())


@then(parsers.parse('the seed context of "{agent}" is active again'))
def seed_again(ctx: Ctx, agent: str) -> None:
    assert active_artefact(registry(ctx.loaded().log), agent, "context") == context_id(SEED)


@then("the log records the rollback by a person")
def rollback_by_person(ctx: Ctx) -> None:
    rollbacks = [e for e in ctx.loaded().log if isinstance(e.payload, RolledBack)]
    assert [e.actor.kind for e in rollbacks] == ["human"]
