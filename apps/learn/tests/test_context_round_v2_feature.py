"""Step definitions for features/context_round_v2.feature (design note 107 §4, §5, §7). Offline.

The real GEPA engine runs a context round against a scripted job API and a scripted reflection
model. The job API numbers its episodes in order, delivers every playbook item and exemplar the
context carries (`context_items`), plays one transcript with a tool error in it, and grades as
each scenario scripts it: by default an episode's reward is the share of the searched
components whose text the context changed. The reflection model answers by the kind of prompt
it is shown.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from habitat_core.context import AgentContext, item_version
from habitat_core.domain import ModelEndpoint
from habitat_core.learning import ContextRequest, ContextResult, LearnTask
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.sections import seed_candidate
from habitat_learn.shell.gepa_round import run_round

from .archives import ACTIVE
from .context_jobs import (
    CURATOR,
    DEFAULTS,
    GOOD,
    GUIDED,
    GUIDES,
    TEXTS,
    Grade,
    ScriptedJobs,
    delta,
    guides,
    tool,
)

scenarios("context_round_v2.feature")


@dataclass
class Ctx:
    tmp: Path
    active: AgentContext = GUIDED
    components: tuple[str, ...] = ()
    tools: tuple[str, ...] = ("find_user", "get_order")
    train: int = 4
    budget: int = 6
    tie_saving: float | None = None
    selection: str = "pareto"
    grade: Grade | None = None
    cheaper: Callable[[AgentContext], bool] = lambda _: False
    answer: Callable[[str], str] = lambda _: "[]"
    jobs: ScriptedJobs | None = None
    prompts: list[str] = field(default_factory=lambda: list[str]())
    logs: list[str] = field(default_factory=lambda: list[str]())
    seed: dict[str, str] | None = None
    result: ContextResult | None = None

    def request(self) -> ContextRequest:
        modules = tuple(m for m in ("triage", "resolve") if m in self.active.instructions)
        return ContextRequest(
            agent="ava",
            round="r1",
            active=self.active,
            modules=modules,
            train=tuple(
                LearnTask(department="retail", task_id=str(i), split="train")
                for i in range(self.train)
            ),
            validation=(LearnTask(department="retail", task_id="100", split="validation"),),
            budget=self.budget,
            minibatch=2,
            selection=self.selection,  # type: ignore[arg-type]
            reflection=ModelEndpoint(
                role="reflect.gepa", model="scripted", base_url="http://x", governed=False
            ),
            jobs_url="http://jobs.invalid",
            run_dir=str(self.tmp / "round"),
            tie_saving=self.tie_saving,
            components=self.components,
            tools=tuple(tool(name) for name in self.tools),
            departments=("retail",),
            defaults=DEFAULTS,
        )

    def ran(self) -> ScriptedJobs:
        assert self.jobs is not None
        return self.jobs

    def found(self) -> ContextResult:
        assert self.result is not None
        return self.result


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def quoted(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r'"([^"]+)"', text))


def changed(ctx: Ctx, context: AgentContext) -> int:
    """How many of the searched components the context changed from the round's start."""
    start = ctx.active
    marks = {
        "playbook": context.playbook != start.playbook,
        "exemplars": context.exemplars != start.exemplars,
        "tool_guides": context.tool_guides != start.tool_guides,
        "resolve": GOOD in context.instructions.get("resolve", ""),
    }
    return sum(marks.get(c, False) for c in ctx.components)


# --- Givens ----------------------------------------------------------------------------------


@given(parsers.parse('an active context with instructions for "{first}" and "{second}"'))
def active_context(ctx: Ctx, first: str, second: str) -> None:
    ctx.active = ACTIVE
    assert set(ctx.active.instructions) == {first, second}


@given(
    parsers.re(
        r"a round request whose components are (?P<names>.+?)"
        r"(?: with the tools (?P<tools>.+))?"
    )
)
def round_request(ctx: Ctx, names: str, tools: str | None) -> None:
    ctx.components = quoted(names)
    if tools is not None:
        ctx.tools = quoted(tools)


@given(
    parsers.parse(
        "a scripted reflection model that answers with the delta add a {kind} citing the first "
        "train episode"
    )
)
def answers_delta(ctx: Ctx, kind: str) -> None:
    ctx.answer = lambda _: delta(kind, ctx.ran().train()[0].episode_id)


@given(
    parsers.parse('a scripted reflection model that answers guides for "{first}" and "{second}"')
)
def answers_guides(ctx: Ctx, first: str, second: str) -> None:
    ctx.answer = lambda _: guides(first, second)


@given(parsers.parse('a scripted reflection model that answers "{text}"'))
def answers_text(ctx: Ctx, text: str) -> None:
    ctx.answer = lambda _: text


@given("a scripted reflection model that answers each component's prompt")
def answers_each(ctx: Ctx) -> None:
    def answer(prompt: str) -> str:
        if CURATOR in prompt:
            return delta("strategy", ctx.ran().train()[0].episode_id)
        if GUIDES in prompt:
            return guides("get_order")
        return f"```\nFollow the policy, {GOOD} 1.\n```"

    ctx.answer = answer


@given("a scripted job API whose train episodes pass")
def train_passes(ctx: Ctx) -> None:
    # Every episode passes; a context with exemplars spends half the tokens, so the round keeps
    # the equal, cheaper child by its tie saving (design note 102), as the lab's rounds do.
    ctx.grade = lambda task, context: 1.0
    ctx.cheaper = lambda context: bool(context.exemplars)
    ctx.tie_saving = 0.10


@given(
    "a scripted job API on which the child passes a task the parent failed, with the item delivered"
)
def child_passes_one(ctx: Ctx) -> None:
    # Two train tasks, both in the minibatch: task 0 passes for everyone, task 1 only with a
    # playbook item, which the job API delivers.
    ctx.train = 2
    ctx.grade = lambda task, context: 1.0 if task.task_id == "0" or context.playbook else 0.0


# --- Whens -----------------------------------------------------------------------------------


@when("the round's seed candidate is built")
def seed_is_built(ctx: Ctx) -> None:
    ctx.seed = seed_candidate(ctx.request())


def run(ctx: Ctx) -> None:
    def grade(task: LearnTask, context: AgentContext) -> float:
        return changed(ctx, context) / len(ctx.components)

    ctx.jobs = ScriptedJobs(ctx.grade or grade, ctx.cheaper)

    def reflection(prompt: object) -> str:
        ctx.prompts.append(str(prompt))
        return ctx.answer(str(prompt))

    ctx.result = run_round(ctx.request(), ctx.jobs, reflection=reflection, log=ctx.logs.append)  # type: ignore[arg-type]


@when("the round runs on a scripted job API")
def round_runs(ctx: Ctx) -> None:
    run(ctx)


@when("the round runs on a scripted job API with room for four iterations")
def round_runs_four(ctx: Ctx) -> None:
    # The seed's validation, then four iterations of two minibatches and one validation.
    ctx.budget = 1 + 4 * (2 + 2 + 1)
    ctx.selection = "current_best"
    run(ctx)


# --- Thens -----------------------------------------------------------------------------------


@then("it holds the planner's default instructions")
def holds_default(ctx: Ctx) -> None:
    assert ctx.seed is not None
    assert list(ctx.seed) == ["resolve", "planner"]
    assert ctx.seed["planner"] == DEFAULTS["planner"]
    assert ctx.seed["resolve"] == ACTIVE.instructions["resolve"]


@then(parsers.parse('a candidate\'s playbook holds that pitfall with the source "{source}"'))
def holds_pitfall(ctx: Ctx, source: str) -> None:
    items = [i for c in ctx.found().candidates for i in c.playbook or ()]
    assert [(i.type, i.text, i.source) for i in items] == [("pitfall", TEXTS["pitfall"], source)]


@then("its citation is a train episode of the round")
def cites_train(ctx: Ctx) -> None:
    items = [i for c in ctx.found().candidates for i in c.playbook or ()]
    train = {r.episode_id for r in ctx.ran().train()}
    assert items
    assert all(i.episodes and set(i.episodes) <= train for i in items)
    assert items[0].episodes == (ctx.ran().train()[0].episode_id,)


@then("a candidate holds exemplars built from the round's passing train episodes")
def holds_exemplars(ctx: Ctx) -> None:
    found = [e for c in ctx.found().candidates for e in c.exemplars or ()]
    passed = {r.episode_id for r in ctx.ran().train() if r.outcome == "pass"}
    assert found
    assert {e.episode for e in found} <= passed
    # The errored call is left out of the demonstration.
    assert [(s.tool, json.loads(s.arguments)) for s in found[0].steps] == [
        ("find_user", {"email": "ava@example.com"}),
        ("get_order", {"order_id": "#W2378156", "user_id": "u1"}),
    ]
    assert ctx.found().best != 0


@then("no reflection call was made for them")
def no_reflection(ctx: Ctx) -> None:
    assert ctx.prompts == []


@then(parsers.parse('a candidate\'s guides hold "{name}" only'))
def guides_hold(ctx: Ctx, name: str) -> None:
    changed_guides = [
        c.tool_guides
        for c in ctx.found().candidates
        if c.tool_guides is not None and c.tool_guides != ctx.active.tool_guides
    ]
    assert changed_guides
    assert all(set(g) == {name} for g in changed_guides)
    assert any(GUIDES in p for p in ctx.prompts)


@then("no candidate's guides differ from the active context's")
def guides_kept(ctx: Ctx) -> None:
    assert ctx.prompts, "the reflection model was asked"
    assert all(c.tool_guides == ctx.active.tool_guides for c in ctx.found().candidates)


@then(parsers.parse("the result's counts give that item {n:d} helpful"))
def counts_helpful(ctx: Ctx, n: int) -> None:
    items = [i for c in ctx.found().candidates for i in c.playbook or ()]
    assert len(items) == 1
    item = items[0]
    counted = [c for c in ctx.found().counts if c.item == item.id]
    assert [(c.version, c.helpful, c.harmful) for c in counted] == [(item_version(item), n, 0)]


@then("each component was proposed once, in that order")
def proposed_in_order(ctx: Ctx) -> None:
    proposed = [m.group(1) for line in ctx.logs if (m := re.match(r"proposed (\w+)", line))]
    assert proposed == list(ctx.components)
    assert ctx.found().iterations == 4


@then("the result carries every candidate's sections")
def carries_sections(ctx: Ctx) -> None:
    candidates = ctx.found().candidates
    assert len(candidates) == 5
    for c in candidates:
        assert set(c.instructions) == {"resolve"}
        assert c.playbook is not None
        assert c.exemplars is not None
        assert c.tool_guides is not None
    last = candidates[-1]
    assert last.playbook
    assert last.exemplars
    assert last.tool_guides is not None
    assert set(last.tool_guides) == {"get_order"}
    assert GOOD in last.instructions["resolve"]
    assert ctx.found().best == 4
    assert ctx.found().counts, "the playbook child's paired replays were counted"
