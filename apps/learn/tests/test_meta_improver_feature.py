"""Step definitions for features/meta_improver.feature (design note 049). Offline.

A scripted job API answers each probe round with a gain that depends only on the config it
ran; scripted reflection models answer with fixed proposals. The rounds run the real
`optimize_anything` engine, at level 2 and, nested, at level 1.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import ImproversEnvelope
from habitat_core.improver_kinds import ImproverKind
from habitat_core.improvers import (
    CONFIG_ADAPTER,
    GepaConfig,
    ImproverConfig,
    MetaConfig,
    config_text,
    improver_config_id,
    seed_config,
)
from habitat_core.learning import MetaEvaluationResult, MetaRequest, MetaResult
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.meta import REFUSED
from habitat_learn.shell.meta_round import MetaEvaluator, run_meta_round

scenarios("meta_improver.feature")

ENDPOINT = ModelEndpoint(role="reflect.meta", model="scripted", base_url="http://x", governed=False)
ROLLOUTS = 10
ASKS = "Prefer a larger minibatch."


def per_100(gain: float, rollouts: int) -> float:
    return 100.0 * gain / rollouts if rollouts else 0.0


def result_for(
    config: ImproverConfig, seed: int, gain: float, rollouts: int
) -> MetaEvaluationResult:
    return MetaEvaluationResult(
        config=improver_config_id(config),
        kind=config.kind,
        seed=seed,
        probe_run=f"meta-test-s{seed}",
        probe_round=f"probe-{seed}",
        start="sha256:start",
        best=None if gain <= 0 else "sha256:best",
        gain=gain,
        rollouts=rollouts,
        score=per_100(gain, rollouts),
        proposed=1 if gain > 0 else 0,
        start_score=0.0,
        best_score=gain,
        train_rate=0.0,
    )


class LevelOneProbes:
    """Probe rounds of `gepa` configs: a fixed gain per config, ten rollouts each."""

    def __init__(self, gain: Callable[[ImproverConfig], float]) -> None:
        self.gain = gain
        self.seen: list[tuple[ImproverConfig, int]] = []

    def meta_evaluation(self, config: ImproverConfig, seed: int) -> MetaEvaluationResult:
        self.seen.append((config, seed))
        return result_for(config, seed, self.gain(config), ROLLOUTS)


def larger_minibatch(config: ImproverConfig) -> float:
    return 0.25 if isinstance(config, GepaConfig) and config.minibatch >= 5 else 0.0


@dataclass
class Nested:
    meta: str
    result: MetaResult
    rollouts: int


class LevelTwoProbes:
    """Probe rounds of `meta` configs: each is a whole meta round over the seed `gepa` config,
    run by the same code path, its probes answered by level-1 probes (B049.12)."""

    def __init__(self, tmp: Path, reflect: Callable[[object], str]) -> None:
        self.tmp = tmp
        self.reflect = reflect
        self.seen: list[tuple[ImproverConfig, int]] = []
        self.nested: list[Nested] = []

    def meta_evaluation(self, config: ImproverConfig, seed: int) -> MetaEvaluationResult:
        assert isinstance(config, MetaConfig)
        self.seen.append((config, seed))
        inner = LevelOneProbes(larger_minibatch)
        request = MetaRequest(
            round=f"inner-{len(self.seen)}",
            kind="gepa",
            target=seed_config("gepa"),
            meta=config,
            probe_agent="robin",
            seeds=tuple(range(seed * 10, seed * 10 + config.seeds)),
            budget=config.budget,
            envelope=ImproversEnvelope(),
            reflection=ENDPOINT,
            jobs_url="http://jobs.invalid",
            run_dir=str(self.tmp / f"inner-{len(self.seen)}"),
        )
        found = run_meta_round(request, inner, reflection=self.reflect, log=lambda _: None)
        rollouts = ROLLOUTS * len(inner.seen)
        best = found.candidates[found.best].validation or 0.0
        start = found.candidates[0].validation or 0.0
        self.nested.append(Nested(improver_config_id(config), found, rollouts))
        return result_for(config, seed, best - start, rollouts)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.kind: ImproverKind = "gepa"
        self.probe_kind: ImproverKind | None = None
        self.target: ImproverConfig = seed_config("gepa")
        self.caps: dict[ImproverKind, int] = {}
        self.jobs: LevelOneProbes | LevelTwoProbes = LevelOneProbes(lambda _: 0.0)
        self.answer: Callable[[object], str] = lambda _: ""
        self.prompts: list[str] = []
        self.score: float | None = None
        self.info: dict[str, object] = {}
        self.result: MetaResult | None = None

    def request(self, budget: int, seeds: tuple[int, ...]) -> MetaRequest:
        return MetaRequest(
            round="meta-test",
            kind=self.kind,
            target=self.target,
            meta=MetaConfig(),
            probe_agent="robin",
            probe_kind=self.probe_kind,
            seeds=seeds,
            budget=budget,
            envelope=ImproversEnvelope(),
            caps=self.caps,
            reflection=ENDPOINT,
            jobs_url="http://jobs.invalid",
            run_dir=str(self.tmp / "round"),
        )

    def reflect(self, prompt: object) -> str:
        self.prompts.append(str(prompt))
        return self.answer(prompt)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def fenced(config: ImproverConfig) -> str:
    return f"```json\n{config_text(config)}\n```"


@given(parsers.parse('the seed "{kind}" config as the target and no caps'))
def target_no_caps(ctx: Ctx, kind: ImproverKind) -> None:
    ctx.kind = kind
    ctx.target = seed_config(kind)


@given(
    parsers.parse(
        'the seed "{kind}" config as the target and a cap of {cap:d} episodes per "{capped}" round'
    )
)
def target_capped(ctx: Ctx, kind: ImproverKind, cap: int, capped: ImproverKind) -> None:
    ctx.kind = kind
    ctx.target = seed_config(kind)
    ctx.caps = {capped: cap}


def evaluate(ctx: Ctx, text: str, seed: int) -> None:
    evaluator = MetaEvaluator(ctx.request(6, (0, 1)), ctx.jobs, log=lambda _: None)
    ctx.score, ctx.info = evaluator(text, seed)


@when(parsers.parse('the candidate text "{text}" is evaluated on seed {seed:d}'))
def evaluate_text(ctx: Ctx, text: str, seed: int) -> None:
    evaluate(ctx, text, seed)


@when(parsers.parse('the seed "{kind}" config\'s text is evaluated on seed {seed:d}'))
def evaluate_other_kind(ctx: Ctx, kind: ImproverKind, seed: int) -> None:
    evaluate(ctx, config_text(seed_config(kind)), seed)


@when(parsers.parse('a "{kind}" candidate with budget {budget:d} is evaluated on seed {seed:d}'))
def evaluate_budget(ctx: Ctx, kind: str, budget: int, seed: int) -> None:
    evaluate(
        ctx, config_text(CONFIG_ADAPTER.validate_python({"kind": kind, "budget": budget})), seed
    )


@then("it scores below any probe")
def below_any(ctx: Ctx) -> None:
    assert ctx.score == REFUSED


@then(parsers.parse('its side information names "{text}"'))
def info_names(ctx: Ctx, text: str) -> None:
    assert text in json.dumps(ctx.info), ctx.info


@then("no meta-evaluation was submitted")
def none_submitted(ctx: Ctx) -> None:
    assert ctx.jobs.seen == []


@given("a job API whose probes gain only with a minibatch of at least 5")
def rewards_minibatch(ctx: Ctx) -> None:
    ctx.jobs = LevelOneProbes(larger_minibatch)


@given("a job API whose probes never gain")
def never_gains(ctx: Ctx) -> None:
    ctx.jobs = LevelOneProbes(lambda _: 0.0)


@given(parsers.parse("a reflection model that proposes the target with a minibatch of {size:d}"))
def proposes_minibatch(ctx: Ctx, size: int) -> None:
    better = ctx.target.model_copy(update={"minibatch": size})
    ctx.answer = lambda _: fenced(better)


@given(parsers.parse('the seed "{kind}" config as the target, probing "{probe}" configs'))
def level_three(ctx: Ctx, kind: ImproverKind, probe: ImproverKind) -> None:
    ctx.kind = kind
    ctx.probe_kind = probe
    ctx.target = seed_config(kind)


@given("level-1 probes that gain only with a minibatch of at least 5")
def level_one_probes(ctx: Ctx) -> None:
    ctx.jobs = LevelTwoProbes(ctx.tmp, ctx.reflect)


@given(
    "reflection models that propose a larger minibatch only when the objective asks for one, "
    "and a meta config that asks for one"
)
def layered_reflection(ctx: Ctx) -> None:
    asking = MetaConfig(objective_addition=ASKS)
    gepa = seed_config("gepa")

    def answer(prompt: object) -> str:
        text = str(prompt)
        if '"kind": "meta"' in text:
            return fenced(asking)
        if ASKS in text:
            return fenced(gepa.model_copy(update={"minibatch": 5}))
        return fenced(gepa.model_copy(update={"selection": "current_best"}))

    ctx.answer = answer


@when(parsers.parse("a meta round runs with a budget of {budget:d} on seeds {a:d} and {b:d}"))
def meta_round(ctx: Ctx, budget: int, a: int, b: int) -> None:
    ctx.result = run_meta_round(
        ctx.request(budget, (a, b)), ctx.jobs, reflection=ctx.reflect, log=lambda _: None
    )


def result(ctx: Ctx) -> MetaResult:
    assert ctx.result is not None
    return ctx.result


@then(parsers.parse("the best config has a minibatch of {size:d}"))
def best_minibatch(ctx: Ctx, size: int) -> None:
    found = result(ctx)
    best = found.candidates[found.best].config
    assert found.best != 0
    assert isinstance(best, GepaConfig)
    assert best.minibatch == size


@then("its parent is the target, candidate 0")
def parent_is_target(ctx: Ctx) -> None:
    found = result(ctx)
    assert found.candidates[0].config == ctx.target
    assert found.candidates[found.best].parents == (0,)


@then("the reflection model read the probes' gains and rollouts")
def read_probes(ctx: Ctx) -> None:
    assert any("Score (gain per 100 rollouts)" in p and "episodes" in p for p in ctx.prompts)


@then("the best config is the target")
def best_is_target(ctx: Ctx) -> None:
    assert result(ctx).best == 0


@then("the best config is a level-2 config whose objective addition asks for a larger minibatch")
def best_level_two(ctx: Ctx) -> None:
    found = result(ctx)
    best = found.candidates[found.best].config
    assert isinstance(best, MetaConfig)
    assert best.objective_addition == ASKS
    assert improver_config_id(best).startswith("sha256:")


@then(parsers.parse('each of its probes ran a nested meta round over a "{kind}" config'))
def nested_rounds(ctx: Ctx, kind: str) -> None:
    assert isinstance(ctx.jobs, LevelTwoProbes)
    found = result(ctx)
    best = improver_config_id(found.candidates[found.best].config)
    mine = [n for n in ctx.jobs.nested if n.meta == best]
    assert len(mine) >= 2
    assert all(n.result.candidates[0].config.kind == kind for n in mine)


@then(
    parsers.parse(
        'the nested rounds under it found the "{kind}" config with a minibatch of {size:d}'
    )
)
def nested_found(ctx: Ctx, kind: str, size: int) -> None:
    assert isinstance(ctx.jobs, LevelTwoProbes)
    found = result(ctx)
    best = improver_config_id(found.candidates[found.best].config)
    for nested in (n for n in ctx.jobs.nested if n.meta == best):
        chosen = nested.result.candidates[nested.result.best].config
        assert isinstance(chosen, GepaConfig)
        assert chosen.minibatch == size
