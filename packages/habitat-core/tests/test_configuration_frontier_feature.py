"""Step definitions for features/configuration_frontier.feature and
features/configuration_frontier_report.feature (design note 123)."""

import re
from datetime import UTC, datetime
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.cfrontier import (
    Claim,
    Play,
    Register,
    Tune,
    cfrontier_problems,
    config_key,
    configurations,
    decide_block,
    fold_cfrontier,
    interaction,
    load_cfrontier_spec,
    next_step,
    register,
    substitution,
    tuning_effect,
    tuning_start,
)
from habitat_core.cfrontier_report import render_cfrontier
from habitat_core.cfrontier_types import CfPlay
from habitat_core.events import (
    Actor,
    ArmTuned,
    ConfigurationBlockPlayed,
    ConfigurationFrontierClaimed,
    Log,
    Payload,
)
from habitat_core.events import append as append_event
from habitat_core.frontier import TaskOutcome
from habitat_core.lab_types import LabConfig
from habitat_core.problems import Problem
from habitat_core.simulators import Customers, draw_digest
from habitat_core.workspace import AgentManifest

scenarios("configuration_frontier.feature", "configuration_frontier_report.feature")

SYSTEM = Actor(kind="system", id="control")
MODELS = ("qwen3.5:4b-16k", "qwen3.5:2b-16k", "gemma4:e4b-16k", "qwen3.5:9b")
START = LabConfig(context="ctx-start", harness="harness-start")


def arm(index: int) -> dict[str, Any]:
    level = "none"
    return {
        "scope": "gus",
        "model": MODELS[index],
        "reasoning": level,
        "option": None if index == 0 else f"opt-{index}",
        "digest": f"sha256:{index:064d}",
    }


def agent_entry(name: str, arms: int, share: float = 1.0) -> dict[str, Any]:
    return {
        "agent": name,
        "department": "retail",
        "held_out": {"split": "evaluation", "limit": 6},
        "budget_share": share,
        "modules": ["triage", "resolve"],
        "arms": [{**arm(i), "scope": name} for i in range(arms)],
        "tuning": {
            "context": {"episodes": 8, "minibatch": 2, "validation_limit": 1},
            "harness": {"episodes": 8, "minibatch": 2, "validation_limit": 1},
        },
    }


def spec_data(agents: list[str], arms: int = 2) -> dict[str, Any]:
    return {
        "version": 0,
        "kind": "configuration_frontier",
        "profile": "local_fast",
        "cost_axis": "tokens_priced_as_hosted",
        "budget": {"tokens": 20_000_000, "reserve_share": 0.1},
        "statistics": {"alpha": 0.05, "margin": 0.10, "futility": 0.1, "block": 3, "cap": 6},
        "seeds": [0],
        "agents": [agent_entry(a, arms, 1.0 / len(agents)) for a in agents],
    }


class Ctx:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.problems: tuple[Problem, ...] = ()
        self.log: Log = ()
        self.step: Any = None
        self.stopped: Any = ()
        self.outcomes: dict[str, list[TaskOutcome]] = {}
        self.claim: Any = None
        self.effects: Any = None
        self.report = ""
        self.charts: dict[str, str] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def append(ctx: Ctx, payload: Payload) -> None:
    at = datetime(2026, 10, 20, tzinfo=UTC)
    ctx.log = append_event(ctx.log, run="exp-cf-cfrontier-s0", at=at, actor=SYSTEM, payload=payload)


def quoted(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r'"([^"]+)"', text))


# --- Loading --------------------------------------------------------------------------------


@given(
    parsers.re(
        r'a configuration frontier spec for agents (?P<names>"[^"]+"(?:,? (?:and )?"[^"]+")*)$'
    )
)
def spec_for(ctx: Ctx, names: str) -> None:
    ctx.data = spec_data(list(quoted(names)))


@given(parsers.parse('a configuration frontier spec for agents "{name}" with {arms:d} arms'))
def spec_with_arms(ctx: Ctx, name: str, arms: int) -> None:
    ctx.data = spec_data([name], arms)


@given(parsers.parse('the agent entry also sets "{field}"'))
def agent_sets(ctx: Ctx, field: str) -> None:
    ctx.data["agents"][0][field] = [0]


@given(parsers.parse('the top level also sets "{field}"'))
def top_sets(ctx: Ctx, field: str) -> None:
    ctx.data[field] = ["triage"]


@given(parsers.parse('the agent "{name}" is listed twice'))
def listed_twice(ctx: Ctx, name: str) -> None:
    ctx.data["agents"] = [agent_entry(name, 2, 0.5), agent_entry(name, 2, 0.5)]


@given(parsers.parse("the budget shares sum to {total:f}"))
def shares(ctx: Ctx, total: float) -> None:
    ctx.data["agents"][0]["budget_share"] = total


@given("the customers are crossed")
def crossed(ctx: Ctx) -> None:
    ctx.data["customers"] = {"mode": "crossed"}


@given(parsers.re(r'the customers name the pool "(?P<name>[^"]+)"$'))
def pool(ctx: Ctx, name: str) -> None:
    ctx.data["customers"] = {"pool": [name], "mode": "fixed"}


@given(parsers.re(r'the customers name the pool "(?P<a>[^"]+)" and "(?P<b>[^"]+)"$'))
def pool_of_two(ctx: Ctx, a: str, b: str) -> None:
    ctx.data["customers"] = {"pool": [a, b], "mode": "fixed"}


@given(parsers.parse('its customers are the crossed pool "{a}" and "{b}"'))
def crossed_pool(ctx: Ctx, a: str, b: str) -> None:
    ctx.data["customers"] = {"pool": [a, b], "mode": "crossed"}


@given(
    parsers.parse(
        'the agent "{name}" plays the department "{department}" with the modules "{a}" and "{b}"'
    )
)
def plays(ctx: Ctx, name: str, department: str, a: str, b: str) -> None:
    ctx.data["agents"][0].update({"department": department, "modules": [a, b]})


@when("the spec is loaded")
def loaded(ctx: Ctx) -> None:
    found = load_cfrontier_spec(ctx.data, "experiments/cf.yaml")
    ctx.problems = found if isinstance(found, tuple) else ()


@then(parsers.parse('it loads with the customers "{name}" in mode "{mode}"'))
def loads_with(ctx: Ctx, name: str, mode: str) -> None:
    found = load_cfrontier_spec(ctx.data, "experiments/cf.yaml")
    assert not isinstance(found, tuple), found
    assert found.customers == Customers(pool=(name,), mode=mode)  # type: ignore[arg-type]


@when("the spec is checked against the workspace")
def checked(ctx: Ctx) -> None:
    found = load_cfrontier_spec(ctx.data, "experiments/cf.yaml")
    assert not isinstance(found, tuple), found
    gus = AgentManifest(
        version=0, id="gus", name="Gus", role_card="Retail.", badges=("retail",),
        harness="habitat.dspy_react", modules=("triage", "resolve"),
    )  # fmt: skip
    ctx.problems = cfrontier_problems(found, "experiments/cf.yaml", agents={"gus": gus})


@then(parsers.parse("it is refused naming {names}"))
def refused(ctx: Ctx, names: str) -> None:
    assert ctx.problems, "nothing was refused"
    text = " ".join(p.render() for p in ctx.problems)
    for name in quoted(names):
        assert name in text, text


# --- Planning and playing -------------------------------------------------------------------


def registered(ctx: Ctx, arms: int) -> None:
    data = ctx.data if ctx.data else spec_data(["gus"], arms)
    found = load_cfrontier_spec(data, "experiments/cf.yaml")
    assert not isinstance(found, tuple), found
    tasks = ("1", "2", "3", "4", "5", "6", "7", "8")
    append(
        ctx,
        register(
            found, experiment="cf", seed=0, spec_digest="sha256:" + "0" * 64,
            starts={"gus": START}, held_out={"gus": tasks},
        ),
    )  # fmt: skip


@when("the run is registered and planned")
def planned(ctx: Ctx) -> None:
    registered(ctx, len(ctx.data["agents"][0]["arms"]))


@then(parsers.parse('"{name}" has {count:d} configurations, each arm plain and tuned'))
def has_configurations(ctx: Ctx, name: str, count: int) -> None:
    state = fold_cfrontier(ctx.log)
    assert state.registration is not None
    (agent,) = state.registration.agents
    found = configurations(agent)
    assert len(found) == count
    arms = len(agent.arms)
    assert set(found) == {config_key(name, a, t) for a in range(arms) for t in (False, True)}


@then("every arm's tuning starts from the same configuration with the arm's option")
def same_start(ctx: Ctx) -> None:
    state = fold_cfrontier(ctx.log)
    assert state.registration is not None
    (agent,) = state.registration.agents
    for index, found in enumerate(agent.arms):
        start = tuning_start(agent, index)
        assert (start.context, start.harness) == (START.context, START.harness)
        assert start.option == found.option
    step = next_step(state)
    assert isinstance(step, Tune), step
    assert (step.agent, step.arm) == ("gus", 0)


@then("every arm's context and harness rounds get the same episodes")
def same_episodes(ctx: Ctx) -> None:
    state = fold_cfrontier(ctx.log)
    assert state.registration is not None
    (agent,) = state.registration.agents
    assert agent.tuning.context is not None
    assert agent.tuning.harness is not None
    assert (agent.tuning.context.episodes, agent.tuning.harness.episodes) == (8, 8)


@then(
    parsers.parse(
        'each of "{name}"\'s held-out tasks carries one member of the pool, balanced in every block'
    )
)
def members_balanced(ctx: Ctx, name: str) -> None:
    state = fold_cfrontier(ctx.log)
    assert state.registration is not None
    agent = state.agent(name)
    pool = state.registration.customers.pool
    assert len(agent.members) == len(agent.tasks)
    assert set(agent.members) == set(pool)
    size = state.registration.statistics.block
    for start in range(0, len(agent.members), size):
        chunk = agent.members[start : start + size]
        counts = [chunk.count(m) for m in pool]
        assert max(counts) - min(counts) <= 1, chunk


@then("the registration records the pool, the mode and the draw's digest")
def draw_recorded(ctx: Ctx) -> None:
    state = fold_cfrontier(ctx.log)
    registration = state.registration
    assert registration is not None
    assert registration.customers == Customers(pool=("e4b", "qwen4b"), mode="crossed")
    orders = {a.agent: a.tasks for a in registration.agents}
    assert registration.draw == draw_digest(registration.customers, registration.seed, orders)


@given(
    parsers.parse('a registered configuration frontier for "{name}" with {arms:d} arms, all tuned')
)
def all_tuned(ctx: Ctx, name: str, arms: int) -> None:
    registered(ctx, arms)
    for index in range(arms):
        tuned = LabConfig(
            context=f"ctx-tuned-{index}", harness=f"h-tuned-{index}", option=arm(index)["option"]
        )
        append(ctx, ArmTuned(agent=name, arm=index, tuned=tuned, note="", episodes=16, tokens=1000))


@when("the next step is asked for")
def asked(ctx: Ctx) -> None:
    ctx.step = next_step(fold_cfrontier(ctx.log))


@then(
    parsers.parse(
        "it plays block {block:d} with all {count:d} configurations on the first {tasks:d} "
        "held-out tasks"
    )
)
def plays_block(ctx: Ctx, block: int, count: int, tasks: int) -> None:
    step = ctx.step
    assert isinstance(step, Play), step
    state = fold_cfrontier(ctx.log)
    assert state.registration is not None
    (agent,) = state.registration.agents
    assert step.block == block
    assert len(step.configs) == count
    assert step.tasks == agent.tasks[:tasks]


def play(config: str, task: str, passed: bool, usd: float) -> CfPlay:
    return CfPlay(
        config=config, task_id=task, episode=f"{config}-{task}", passed=passed,
        input_tokens=10_000, output_tokens=150, cached_input_tokens=0, usd=usd, seconds=10.0,
    )  # fmt: skip


@given("block 1 was played where the plain first arm failed every task at the highest cost")
def block_played(ctx: Ctx) -> None:
    state = fold_cfrontier(ctx.log)
    assert state.registration is not None
    (agent,) = state.registration.agents
    plays_: list[CfPlay] = []
    for key in configurations(agent):
        worst = key == config_key("gus", 0, False)
        for task in agent.tasks[:3]:
            plays_.append(play(key, task, passed=not worst, usd=0.5 if worst else 0.01))
    append(ctx, ConfigurationBlockPlayed(agent="gus", block=1, plays=tuple(plays_)))


@when("the block is decided")
def decided(ctx: Ctx) -> None:
    ctx.stopped = decide_block(fold_cfrontier(ctx.log), "gus", 1, seed=0)
    for stop in ctx.stopped:
        append(ctx, stop)


@then("the plain first arm stops for futility")
def stops(ctx: Ctx) -> None:
    assert [s.config for s in ctx.stopped] == [config_key("gus", 0, False)]
    assert all(s.probability < 0.1 for s in ctx.stopped)


@then(parsers.parse("the next block plays the other {count:d} configurations"))
def next_block(ctx: Ctx, count: int) -> None:
    step = next_step(fold_cfrontier(ctx.log))
    assert isinstance(step, Play), step
    assert step.block == 2
    assert len(step.configs) == count
    assert config_key("gus", 0, False) not in step.configs


# --- Statistics -----------------------------------------------------------------------------


def outcomes(passes: list[bool], cost: float, prefix: str = "") -> list[TaskOutcome]:
    return [
        TaskOutcome(task=f"{prefix}{n}", passed=p, cost=cost * (1 + (n % 3) / 10))
        for n, p in enumerate(passes)
    ]


@given(
    parsers.parse(
        "paired results of a cheaper configuration that matches a costlier one on {tasks:d} tasks"
    )
)
def matching(ctx: Ctx, tasks: int) -> None:
    passes = [n % 4 != 0 for n in range(tasks)]
    ctx.outcomes = {"cheap": outcomes(passes, 0.01), "costly": outcomes(passes, 0.05)}


@given(
    parsers.parse(
        "paired results of a cheaper configuration that loses {lost:d} of {tasks:d} tasks to a "
        "costlier one"
    )
)
def losing(ctx: Ctx, lost: int, tasks: int) -> None:
    costly = [True] * tasks
    cheap = [n >= lost for n in range(tasks)]
    ctx.outcomes = {"cheap": outcomes(cheap, 0.01), "costly": outcomes(costly, 0.05)}


@when(
    parsers.parse(
        "substitution is tested at alpha {alpha:f} and margin {margin:f} with {family:d} claims "
        "in the family"
    )
)
def substitution_is_tested(ctx: Ctx, alpha: float, margin: float, family: int) -> None:
    ctx.claim = substitution(
        ctx.outcomes["cheap"], ctx.outcomes["costly"], alpha=alpha, margin=margin, family=family
    )


@then("the cheaper configuration is claimed as good and cheaper")
def claimed(ctx: Ctx) -> None:
    assert ctx.claim.claimed, ctx.claim


@then("nothing is claimed and the success part fails")
def not_claimed(ctx: Ctx) -> None:
    assert not ctx.claim.claimed
    assert "success" in ctx.claim.failing


@given(
    parsers.parse(
        "the small model gains {small:d} tasks of {tasks:d} from tuning and the large model "
        "gains {large:d}"
    )
)
def gains(ctx: Ctx, small: int, tasks: int, large: int) -> None:
    base = [n % 2 == 0 for n in range(tasks)]  # half pass plain

    def gained(count: int) -> list[bool]:
        found = list(base)
        flipped = 0
        for n, passed in enumerate(found):
            if not passed and flipped < count:
                found[n] = True
                flipped += 1
        return found

    ctx.outcomes = {
        "small-plain": outcomes(base, 0.01),
        "small-tuned": outcomes(gained(small), 0.011),
        "large-plain": outcomes(base, 0.05),
        "large-tuned": outcomes(gained(large), 0.05),
    }


@when("the tuning effects are computed")
def effects(ctx: Ctx) -> None:
    o = ctx.outcomes
    ctx.effects = (
        tuning_effect(o["small-plain"], o["small-tuned"]),
        interaction(o["small-plain"], o["small-tuned"], o["large-plain"], o["large-tuned"], seed=0),
    )


@then(parsers.parse("the small model's gain is {count:d} tasks of {tasks:d} with an interval"))
def small_gain(ctx: Ctx, count: int, tasks: int) -> None:
    effect = ctx.effects[0]
    assert (effect.wins, effect.losses, effect.tasks) == (count, 0, tasks)
    assert effect.low < effect.estimate < effect.high


@then(parsers.parse("the interaction is about {value:f} with an interval that excludes 0"))
def interaction_value(ctx: Ctx, value: float) -> None:
    found = ctx.effects[1]
    assert found.estimate == pytest.approx(value, abs=0.01)
    assert found.low > 0


# --- The report -----------------------------------------------------------------------------


def finished(ctx: Ctx, names: list[str], dev: bool) -> None:
    data = spec_data(names, 2)
    data["dev"] = dev
    found = load_cfrontier_spec(data, "experiments/cf.yaml")
    assert not isinstance(found, tuple), found
    tasks = ("1", "2", "3", "4", "5", "6")
    append(
        ctx,
        register(
            found, experiment="cf", seed=0, spec_digest="sha256:" + "0" * 64,
            starts=dict.fromkeys(names, START), held_out=dict.fromkeys(names, tasks),
        ),
    )  # fmt: skip
    for name in names:
        for index in range(2):
            tuned = LabConfig(context=f"ctx-{name}-{index}", option=arm(index)["option"])
            append(
                ctx, ArmTuned(agent=name, arm=index, tuned=tuned, note="", episodes=16, tokens=500)
            )
        for block in (1, 2):
            plays_ = [
                play(
                    config_key(name, a, t),
                    task,
                    passed=(int(task) + a + t) % 3 != 0,
                    usd=0.01 * (1 + 3 * a) * (1.1 if t else 1.0),
                )
                for a in range(2)
                for t in (False, True)
                for task in tasks[(block - 1) * 3 : block * 3]
            ]
            append(ctx, ConfigurationBlockPlayed(agent=name, block=block, plays=tuple(plays_)))
    append(ctx, ConfigurationFrontierClaimed(agents=tuple(names)))


@given(
    parsers.parse(
        'a finished configuration frontier for "{name}" on the crossed pool "{a}" and "{b}" '
        'whose first arm\'s tuning wins every task on "{wins}" and loses every task on '
        '"{loses}"'
    )
)
def finished_crossed(ctx: Ctx, name: str, a: str, b: str, wins: str, loses: str) -> None:
    data = spec_data([name], 2)
    data["customers"] = {"pool": [a, b], "mode": "crossed"}
    found = load_cfrontier_spec(data, "experiments/cf.yaml")
    assert not isinstance(found, tuple), found
    tasks = ("1", "2", "3", "4", "5", "6")
    append(
        ctx,
        register(
            found, experiment="cf", seed=0, spec_digest="sha256:" + "0" * 64,
            starts={name: START}, held_out={name: tasks},
        ),
    )  # fmt: skip
    for index in range(2):
        tuned = LabConfig(context=f"ctx-{name}-{index}", option=arm(index)["option"])
        append(ctx, ArmTuned(agent=name, arm=index, tuned=tuned, note="", episodes=16, tokens=500))
    agent = fold_cfrontier(ctx.log).agent(name)
    member = dict(zip(agent.tasks, agent.members, strict=True))

    def passed(a_: int, t: bool, task: str) -> bool:
        if a_ == 0:
            return member[task] == (wins if t else loses)
        return int(task) % 2 == 0

    for block in (1, 2):
        plays_ = [
            play(
                config_key(name, a_, t), task, passed(a_, t, task), usd=0.01 * (1 + 3 * a_)
            ).model_copy(update={"member": member[task]})
            for a_ in range(2)
            for t in (False, True)
            for task in agent.tasks[(block - 1) * 3 : block * 3]
        ]
        append(ctx, ConfigurationBlockPlayed(agent=name, block=block, plays=tuple(plays_)))
    append(ctx, ConfigurationFrontierClaimed(agents=(name,)))


@then(parsers.parse('it shows each configuration\'s success on "{a}" and on "{b}"'))
def per_member(ctx: Ctx, a: str, b: str) -> None:
    section = ctx.report.split("### Per simulator", 1)[1].split("\n### ", 1)[0]
    header = next(line for line in section.splitlines() if line.startswith("| Model"))
    assert f"| {a} |" in header, header
    assert f"| {b} |" in header, header
    rows = [line for line in section.splitlines() if line.startswith(f"| {MODELS[0]} ")]
    assert len(rows) == 2, section


@then("the first arm's tuning gain is labelled simulator-sensitive")
def sensitive_gain(ctx: Ctx) -> None:
    section = ctx.report.split("### What tuning bought", 1)[1].split("\n### ", 1)[0]
    first = next(line for line in section.splitlines() if line.startswith(f"| {MODELS[0]} "))
    second = next(line for line in section.splitlines() if line.startswith(f"| {MODELS[1]} "))
    assert "simulator-sensitive" in first, first
    assert "simulator-sensitive" not in second, second


@given(parsers.parse('a finished configuration frontier with agents "{a}" and "{b}"'))
def finished_two(ctx: Ctx, a: str, b: str) -> None:
    finished(ctx, [a, b], dev=False)


@given(parsers.parse('a finished configuration frontier with agents "{a}" marked as a dev run'))
def finished_dev(ctx: Ctx, a: str) -> None:
    finished(ctx, [a], dev=True)


@when("its report is built")
def report(ctx: Ctx) -> None:
    state = fold_cfrontier(ctx.log)
    assert isinstance(next_step(state), type(next_step(state)))
    built = render_cfrontier(
        state, experiment="cf", run="exp-cf-cfrontier-s0", prices_date="2026-10-15"
    )
    ctx.report, ctx.charts = built.markdown, dict(built.charts)


@then(parsers.parse('it has an overview row for "{a}" and one for "{b}"'))
def overview(ctx: Ctx, a: str, b: str) -> None:
    section = ctx.report.split("## Overview", 1)[1].split("\n## ", 1)[0]
    assert f"| {a} |" in section, section
    assert f"| {b} |" in section, section


@then(parsers.parse('it has a section "{first}" and a section "{second}"'))
def sections(ctx: Ctx, first: str, second: str) -> None:
    assert f"## {first}" in ctx.report
    assert f"## {second}" in ctx.report


@then("every arm is named by its model and reasoning level, plain or tuned, never by an option")
def named(ctx: Ctx) -> None:
    for model in MODELS[:2]:
        assert f"| {model} | none | plain |" in ctx.report, ctx.report
        assert f"| {model} | none | tuned |" in ctx.report
    assert "opt-1" not in ctx.report


@then("it holds one SVG chart per agent")
def charts(ctx: Ctx) -> None:
    assert set(ctx.charts) == {"gus", "ben"}
    assert all(c.startswith("<svg") for c in ctx.charts.values())


@then(parsers.parse('it says "{text}"'))
def says(ctx: Ctx, text: str) -> None:
    assert text in ctx.report


def test_the_steps_are_the_runners_vocabulary() -> None:
    """Register, Tune, Play and Claim are what a runner executes (note 123 §3)."""
    assert fold_cfrontier(()).registration is None
    assert isinstance(next_step(fold_cfrontier(())), Register)
    assert Claim().kind == "claim"
