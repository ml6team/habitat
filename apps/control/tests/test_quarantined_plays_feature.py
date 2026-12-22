"""Step definitions for features/quarantined_plays.feature (design note 109, amendment of 20
Oct 2026). Offline: the comparison's stack executor and the exploratory runner's on the fakes,
the reference workspace's version 2 plugin `find_order`, and its suite and ladder recorded in
the experiment's run by the system, as the workshop records them."""

import dataclasses
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.events import PluginRungs, PluginTested, RungRecord
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.lab_types import LabConfig, PanelItem
from habitat_core.plugins import Plugin, plugin_id, plugin_profile
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.artefacts import get_context, get_profile, put_profile
from habitat_control.shell.comparison import Play, StackComparison
from habitat_control.shell.lab import LoadedLab, load_layers, spec_file
from habitat_control.shell.lab_stack import LabLearners, StackExecutor
from habitat_control.shell.plugins import PluginRefusedError, ensure_seed
from habitat_control.shell.runner import (
    SYSTEM,
    EpisodeError,
    artefact_store,
    ensure_run,
    manifest,
    run_episode,
)

from .fake_services import REGISTRY
from .test_comparison_feature import (
    SEED,
    StackComparisonCase,
    loaded_spec,
    write_calibration,
    write_spec,
)

scenarios("quarantined_plays.feature")

NAME = "comparison-quarantine"
PLUGIN = "find_order"


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.case = StackComparisonCase(tmp)
        self.executor: StackComparison | None = None
        self.plugin: Plugin | None = None
        self.context = ""
        self.refusal: Exception | None = None
        self.sessions_before = 0
        self.rollouts_before = 0

    @property
    def run_id(self) -> str:
        assert self.executor is not None
        return self.executor.run_id

    def store(self) -> Any:
        return ensure_run(self.case.settings, self.run_id, SEED)

    def profile(self) -> str:
        """The baseline's profile with the plugin named in it, in the artefact store."""
        assert self.plugin is not None
        owner = manifest(self.case.settings, "gus")
        base = HarnessProfile(agent="gus", harness=owner.harness, settings=HarnessSettings())
        named = plugin_profile(base, self.plugin.name, plugin_id(self.plugin))
        return put_profile(artefact_store(self.case.settings), named)

    def attempt(self, action: Any) -> None:
        self.sessions_before = len(self.case.fakes.sessions)
        self.rollouts_before = len(self.case.fakes.rollouts)
        try:
            action()
        except (PluginRefusedError, EpisodeError) as error:
            self.refusal = error


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def rungs(*failed: str) -> tuple[RungRecord, ...]:
    found: list[RungRecord] = []
    for rung in ("static", "suite", "sealed", "replay", "canary"):
        found.append(RungRecord(rung=rung, passed=rung not in failed))  # type: ignore[arg-type]
        if rung in failed:
            break
    return tuple(found)


@given("a comparison run on the reference workspace with its baseline condition measured")
def comparison_run(ctx: Ctx) -> None:
    case = ctx.case
    case.measured(size=5, block=5)
    write_calibration(case.root, "comparison-check", block=5, cap=5, candidates=1)
    write_spec(
        case.root, NAME, layers=("harness",), block=5, cap=5, calibration="comparison-check"
    )  # fmt: skip
    executor = case.executor(loaded_spec(case.settings, NAME), {})
    ctx.executor = executor
    ctx.context = executor.resolve(None).configuration.context


@given(parsers.parse('the plugin "{name}" registered in the run and passing its suite there'))
def passing(ctx: Ctx, name: str) -> None:
    store = ctx.store()
    ctx.plugin = ensure_seed(ctx.case.settings, store, name)
    assert ctx.plugin.version == 2
    store.append(
        PluginTested(
            plugin=name, candidate=plugin_id(ctx.plugin), passed=True, outcome="passed",
            suite="0" * 64, cases=3, failed=0, runtime="test", seconds=0.1,
        ),
        SYSTEM, datetime.now(UTC),
    )  # fmt: skip


def climbed(ctx: Ctx, *failed: str) -> None:
    assert ctx.plugin is not None
    ctx.store().append(
        PluginRungs(
            plugin=ctx.plugin.name, candidate=plugin_id(ctx.plugin), passed=not failed,
            rungs=rungs(*failed),
        ),
        SYSTEM, datetime.now(UTC),
    )  # fmt: skip


@given("the plugin failed the replay rung in the run")
def failed_replay(ctx: Ctx) -> None:
    climbed(ctx, "replay")


@given("the plugin climbed every rung in the run")
def climbed_every(ctx: Ctx) -> None:
    climbed(ctx)


@when("the comparison plays a held-out episode with a profile naming it")
def held_out(ctx: Ctx) -> None:
    assert ctx.executor is not None
    config = LabConfig(context=ctx.context, harness=ctx.profile())
    task = next(iter(ctx.executor.resolve(None).tasks.values()))
    play = Play(
        label="harness", config=config, department="retail", task_id=task.task_id, seed=0,
        name="cmp-quarantine-0", work="cmp-s0-evaluation",
    )  # fmt: skip
    executor = ctx.executor
    ctx.attempt(lambda: executor.play([play]))


@when("the exploratory runner's panel plays with a profile naming it")
def panel(ctx: Ctx) -> None:
    case = ctx.case
    spec = {
        "version": 0, "kind": "layers", "profile": case.settings.profile, "agent": "gus",
        "departments": ["retail"],
        "seeds": [0], "budget": {"tokens": 5_000_000}, "panel": {"tasks": 1, "repeats": 1},
        "layers": {"prompt": {"budget": 6, "minibatch": 2, "validation_limit": 1}},
        "priors": {"episode_usd": 0.01, "episode_tokens": 1_000, "round_tokens": 100},
    }  # fmt: skip
    path = spec_file(case.root, "constitution", "layers-quarantine")
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    loaded = load_layers(
        path, "layers-quarantine", models=case.settings.workspace.models,
        profile=case.settings.profile,
    )  # fmt: skip
    assert isinstance(loaded, LoadedLab), loaded

    def unused(*_: Any) -> Any:
        raise AssertionError("the panel runs no learner")

    executor = StackExecutor(
        settings=dataclasses.replace(case.settings, judges=None), services=REGISTRY,
        run_id=ctx.run_id, spec=loaded.spec, seed=SEED,
        learners=LabLearners(context=unused, harness=unused, searcher=unused),  # type: ignore[arg-type]
        client=case.fakes.client,
    )  # fmt: skip
    config = LabConfig(context=ctx.context, harness=ctx.profile())
    items = (PanelItem(department="retail", task_id="1", seed=0),)
    ctx.attempt(lambda: executor.panel(config, items))


@when("a plain episode runs in another run with a profile naming it")
def plain(ctx: Ctx) -> None:
    case = ctx.case
    profile = artefact_store(case.settings)
    context = get_context(profile, ctx.context)
    harness = get_profile(profile, ctx.profile())

    def play() -> None:
        run_episode(
            case.settings, REGISTRY, department="retail", task_id="1", agent="gus", seed=0,
            run_id="commerce-demo", client=case.fakes.client, context=context, profile=harness,
        )  # fmt: skip

    ctx.attempt(play)


@then(parsers.parse('the play is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert ctx.refusal is not None, "the play ran"
    assert text in str(ctx.refusal), str(ctx.refusal)


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert len(ctx.case.fakes.sessions) == ctx.sessions_before


@then("the episode ran with the plugin's source in the rollout request")
def ran_with_source(ctx: Ctx) -> None:
    assert ctx.refusal is None, str(ctx.refusal)
    assert ctx.plugin is not None
    sent = ctx.case.fakes.rollouts[ctx.rollouts_before :]
    assert sent, "no rollout ran"
    assert [p["source"] for p in sent[-1]["agent"]["plugins"]] == [ctx.plugin.source]
