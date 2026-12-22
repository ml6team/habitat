"""Step definitions for features/dev_panel.feature (design note 124 §3 and §4)."""

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.dev import (
    DevEpisodeResult,
    DevPanel,
    DevReport,
    dev_panel_problems,
    dev_report,
    draw_dev_panel,
    render_dev_report,
)
from habitat_core.episodes import Usage
from habitat_core.problems import Problem
from habitat_core.splits import SplitLock, sealed_digest
from habitat_core.workspace import OrgManifest, process_departments

scenarios("dev_panel.feature")

ROOT = Path(__file__).resolve().parents[3]
TAU_TOWN = ROOT / "examples" / "commerce-demo"


def lock() -> SplitLock:
    path = TAU_TOWN / "constitution" / "splits.lock.json"
    return SplitLock.model_validate(json.loads(path.read_text(encoding="utf-8")))


def journeys() -> frozenset[str]:
    """The reference workspace's journey departments, which the dev panel skips (note 126)."""
    org = yaml.safe_load((TAU_TOWN / "org.yaml").read_text(encoding="utf-8"))
    return process_departments(OrgManifest.model_validate(org))


def train_episodes(count: int) -> list[dict[str, Any]]:
    found = lock()
    pairs = [(d, t) for d, split in sorted(found.departments.items()) for t in split.train[:3]]
    return [{"department": d, "task_id": t, "seed": 0} for d, t in pairs[:count]]


class Ctx:
    def __init__(self) -> None:
        self.panel: dict[str, Any] = {}
        self.problems: tuple[Problem, ...] = ()
        self.refusal = ""
        self.lock = lock()
        self.drawn: DevPanel | None = None
        self.results: list[DevEpisodeResult] = []
        self.wall = 0.0
        self.budget = 10
        self.report: DevReport | None = None
        self.text = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def task_of(ctx: Ctx, kind: str) -> str:
    retail = ctx.lock.departments["retail"]
    if kind == "validation":
        return retail.validation[0]
    if kind == "evaluation":
        return retail.evaluation[0]
    if kind == "sealed":
        # A test task's id is never in the lock, only its digest; find one by brute force.
        sealed = set(retail.test)
        return next(str(n) for n in range(1000) if sealed_digest("retail", str(n)) in sealed)
    return "no-such-task"


@given(parsers.parse('a dev panel whose first episode is retail task "{kind}"'))
def first_episode(ctx: Ctx, kind: str) -> None:
    episodes = train_episodes(9)
    episodes[0] = {"department": "retail", "task_id": task_of(ctx, kind), "seed": 0}
    ctx.panel = {"version": 0, "budget_minutes": 10, "episodes": episodes}


@given(parsers.parse("a dev panel of {count:d} episodes"))
def panel_of(ctx: Ctx, count: int) -> None:
    ctx.panel = {"version": 0, "budget_minutes": 10, "episodes": train_episodes(count)}


@given(parsers.parse("a dev panel of {count:d} episodes with a budget of {minutes:d} minutes"))
def panel_with_budget(ctx: Ctx, count: int, minutes: int) -> None:
    ctx.panel = {"version": 0, "budget_minutes": minutes, "episodes": train_episodes(count)}


@when("the dev panel is checked against the split lock")
def checked(ctx: Ctx) -> None:
    ctx.problems = dev_panel_problems(DevPanel.model_validate(ctx.panel), ctx.lock)


@when("the dev panel is parsed")
def parse(ctx: Ctx) -> None:
    ctx.refusal = ""
    try:
        DevPanel.model_validate(ctx.panel)
    except ValidationError as error:
        ctx.refusal = str(error)


@then(parsers.parse('it is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    rendered = ctx.refusal or " ".join(p.render() for p in ctx.problems)
    assert rendered, "nothing was refused"
    named = text if text not in ("validation", "evaluation", "sealed", "unknown") else ""
    assert named in rendered, rendered
    if not ctx.refusal:
        assert ctx.panel["episodes"][0]["task_id"] in rendered, rendered


@given("the reference workspace's split lock")
def reference_lock(ctx: Ctx) -> None:
    ctx.lock = lock()


@when(parsers.parse("the dev panel is drawn with seed {seed:d} for {size:d} episodes"))
def drawn(ctx: Ctx, seed: int, size: int) -> None:
    ctx.drawn = draw_dev_panel(ctx.lock, seed=seed, size=size, skip=journeys())


@then("every episode is a train task of its department")
def all_train(ctx: Ctx) -> None:
    assert ctx.drawn is not None
    assert dev_panel_problems(ctx.drawn, ctx.lock) == ()
    for e in ctx.drawn.episodes:
        assert e.task_id in ctx.lock.departments[e.department].train


@then("every department has two or three episodes")
def stratified(ctx: Ctx) -> None:
    assert ctx.drawn is not None
    counts = Counter(e.department for e in ctx.drawn.episodes)
    assert set(counts) == set(ctx.lock.departments) - journeys()
    assert all(2 <= n <= 3 for n in counts.values()), counts


@then(parsers.parse("drawing again with seed {seed:d} gives the same panel"))
def same(ctx: Ctx, seed: int) -> None:
    size = len(ctx.drawn.episodes)  # type: ignore[union-attr]
    assert ctx.drawn == draw_dev_panel(ctx.lock, seed=seed, size=size, skip=journeys())
    assert ctx.drawn != draw_dev_panel(ctx.lock, seed=seed + 1, size=size, skip=journeys())


def usage(role: str, first: float, later: float, calls: int = 5) -> Usage:
    """A role whose first call of 8,000 tokens takes `first` seconds per 1,000 tokens, and
    whose later calls (growing by 300 tokens each) take `later` seconds per 1,000 tokens."""
    prompts = tuple(8_000 + 300 * n for n in range(calls))
    latencies = (first * prompts[0] / 1000, *(later * p / 1000 for p in prompts[1:]))
    return Usage(
        role=role, calls=calls, input_tokens=sum(prompts), output_tokens=150 * calls,
        latencies=latencies, prompts=prompts,
    )  # fmt: skip


def arm_results(
    arm: str, count: int, *, later: float, rejected: int = 0, empty: int = 0
) -> list[DevEpisodeResult]:
    tasks = train_episodes(count)
    return [
        DevEpisodeResult(
            arm=arm,
            department=t["department"],
            task_id=t["task_id"],
            passed=n % 3 != 0,
            seconds=30.0 + n,
            rejected_calls=rejected if n == 0 else 0,
            empty_steps=empty if n == 0 else 0,
            usage=(usage("agent.gus.resolve", 1.0, later), usage("customer.retail", 1.0, 0.1)),
        )
        for n, t in enumerate(tasks)
    ]


@given(parsers.parse("a dev run of {arms:d} arms of {count:d} episodes each"))
def dev_run(ctx: Ctx, arms: int, count: int) -> None:
    names = ["qwen4b-none", "e2b-none"][:arms]
    ctx.results = [r for name in names for r in arm_results(name, count, later=0.1)]
    ctx.wall = 300.0


@given(
    parsers.parse(
        "a dev run of {arms:d} arms of {count:d} episodes each that took {minutes:d} minutes in all"
    )
)
def dev_run_timed(ctx: Ctx, arms: int, count: int, minutes: int) -> None:
    dev_run(ctx, arms, count)
    ctx.wall = minutes * 60.0


@given(
    parsers.parse(
        'in arm "{arm}" the resolve role\'s later calls cost a tenth of its first per input token'
    )
)
def reuses(ctx: Ctx, arm: str) -> None:
    keep = [r for r in ctx.results if r.arm != arm]
    ctx.results = keep + arm_results(arm, 9, later=0.1)


@given(
    parsers.parse(
        'in arm "{arm}" the resolve role\'s later calls cost as much as its first per input token'
    )
)
def rereads(ctx: Ctx, arm: str) -> None:
    keep = [r for r in ctx.results if r.arm != arm]
    ctx.results = keep + arm_results(arm, 9, later=1.0)


@given(parsers.parse('arm "{arm}" has {rejected:d} rejected calls and {empty:d} empty step'))
def malformed(ctx: Ctx, arm: str, rejected: int, empty: int) -> None:
    keep = [r for r in ctx.results if r.arm != arm]
    later = 1.0
    ctx.results = keep + arm_results(arm, 9, later=later, rejected=rejected, empty=empty)


@when("the dev report is built")
def built(ctx: Ctx) -> None:
    ctx.report = dev_report(ctx.results, budget_minutes=ctx.budget, wall_seconds=ctx.wall)
    ctx.text = render_dev_report(ctx.report)


@when(parsers.parse("the dev report is built against a budget of {minutes:d} minutes"))
def built_against(ctx: Ctx, minutes: int) -> None:
    ctx.budget = minutes
    built(ctx)


@then(parsers.parse('it says "{text}"'))
def says(ctx: Ctx, text: str) -> None:
    assert text in ctx.text, ctx.text


def arm(ctx: Ctx, name: str) -> Any:
    assert ctx.report is not None
    return next(a for a in ctx.report.arms if a.arm == name)


@then(parsers.parse('arm "{name}" shows its passes, wall time per episode and no prompt re-read'))
def healthy(ctx: Ctx, name: str) -> None:
    found = arm(ctx, name)
    assert (found.episodes, found.passed) == (9, 6)
    assert found.median_seconds == pytest.approx(34.0)
    assert found.rereads == ()
    assert f"| {name} | 9 | 6 |" in ctx.text, ctx.text


@then(
    parsers.parse(
        'arm "{name}" shows {count:d} malformed calls and flags "{module}" as re-reading its prompt'
    )
)
def unhealthy(ctx: Ctx, name: str, count: int, module: str) -> None:
    found = arm(ctx, name)
    assert found.malformed == count
    assert any(module in role for role in found.rereads), found
    assert "re-reads its prompt" in ctx.text, ctx.text


@then("the verdict is within the budget")
def within(ctx: Ctx) -> None:
    assert ctx.report is not None
    assert ctx.report.within
    assert "within the budget" in ctx.text


@then(parsers.parse("the verdict is over the budget by {minutes:d} minutes"))
def over(ctx: Ctx, minutes: int) -> None:
    assert ctx.report is not None
    assert not ctx.report.within
    assert ctx.report.over_seconds == pytest.approx(minutes * 60.0)
    assert f"over the budget by {minutes} minutes" in ctx.text, ctx.text


@given("the reference workspace")
def reference(ctx: Ctx) -> None:
    ctx.lock = lock()


@then("its dev panel loads and holds only train tasks")
def reference_panel(ctx: Ctx) -> None:
    path = TAU_TOWN / "constitution" / "dev-panel.yaml"
    panel = DevPanel.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    assert dev_panel_problems(panel, ctx.lock) == ()
