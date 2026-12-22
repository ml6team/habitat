"""Step definitions for features/moving_minibatches.feature (design note 137). The sampler is
driven directly through GEPA's batch sampler seam, as in test_curriculum_exposure_feature."""

from collections import Counter
from dataclasses import dataclass

import pytest
from gepa.core.data_loader import ListDataLoader
from habitat_core.learning import LearnTask
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.shell.sampler import exposure_sampler

scenarios("moving_minibatches.feature")


@dataclass
class Iteration:
    """GEPA's state as a batch sampler reads it: the iteration index."""

    i: int


class Ctx:
    def __init__(self) -> None:
        self.items: list[LearnTask] = []
        self.draws: list[list[list[LearnTask]]] = []
        self.heavy: list[str] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(
    parsers.parse(
        "{n:d} train tasks, {heavy:d} of them weighing {high:f} and {light:d} weighing {low:f}"
    )
)
def weighted(ctx: Ctx, n: int, heavy: int, high: float, light: int, low: float) -> None:
    assert heavy + light == n
    ctx.items = [
        LearnTask(
            department="retail", task_id=str(i), split="train", weight=high if i < heavy else low
        )
        for i in range(n)
    ]
    ctx.heavy = [str(i) for i in range(heavy)]


@given(parsers.parse("{n:d} train tasks without weights"))
def unweighted(ctx: Ctx, n: int) -> None:
    ctx.items = [LearnTask(department="retail", task_id=str(i), split="train") for i in range(n)]


def draw(ctx: Ctx, n: int, size: int, seed: int) -> list[list[LearnTask]]:
    loader = ListDataLoader(ctx.items)
    sampler = exposure_sampler(ctx.items, size, seed)
    assert sampler != "epoch_shuffled"
    return [loader.fetch(sampler.next_minibatch_ids(loader, Iteration(i))) for i in range(n)]  # type: ignore[arg-type]


@when(parsers.parse("{n:d} minibatches of {size:d} are drawn with seed {seed:d}"))
def drawn(ctx: Ctx, n: int, size: int, seed: int) -> None:
    ctx.draws = [draw(ctx, n, size, seed)]


@when(parsers.parse("{n:d} minibatches of {size:d} are drawn with seed {seed:d}, twice"))
def drawn_twice(ctx: Ctx, n: int, size: int, seed: int) -> None:
    ctx.draws = [draw(ctx, n, size, seed), draw(ctx, n, size, seed)]


@then(parsers.parse("each of the {n:d} heavy tasks is drawn more often than any light task"))
def heavier(ctx: Ctx, n: int) -> None:
    counts = Counter(t.task_id for batch in ctx.draws[0] for t in batch)
    light = max(c for task, c in counts.items() if task not in ctx.heavy)
    assert len(ctx.heavy) == n
    assert all(counts[task] > light for task in ctx.heavy), counts


@then("no minibatch holds a task twice")
def distinct(ctx: Ctx) -> None:
    for batch in ctx.draws[0]:
        assert len({t.task_id for t in batch}) == len(batch)


@then("both draws are equal")
def equal_draws(ctx: Ctx) -> None:
    first, second = ctx.draws
    assert first == second


@then("the round hands GEPA its own sampler")
def gepas_own(ctx: Ctx) -> None:
    assert exposure_sampler(ctx.items, 3, 1) == "epoch_shuffled"
