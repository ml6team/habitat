"""Step definitions for features/curriculum_exposure.feature (design note 102). The sampler is
driven directly through GEPA's batch sampler seam, with GEPA's own data loader and a stand-in
for the engine's state (it reads only the iteration index)."""

import random
from dataclasses import dataclass

import pytest
from gepa.core.data_loader import ListDataLoader
from gepa.strategies.batch_sampler import EpochShuffledBatchSampler
from habitat_core.environment import EnvVariant
from habitat_core.learning import LearnTask
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.shell.sampler import exposure_sampler

scenarios("curriculum_exposure.feature")


@dataclass
class Iteration:
    """GEPA's state as a batch sampler reads it: the iteration index."""

    i: int


class Ctx:
    def __init__(self) -> None:
        self.items: list[LearnTask] = []
        self.draws: list[list[list[LearnTask]]] = []
        self.variants = 0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def variant(task_id: str) -> EnvVariant:
    return EnvVariant(department="retail", task_id=task_id, rules=f"rule for {task_id}")


def items(base: int, variants: int) -> list[LearnTask]:
    return [
        *(LearnTask(department="retail", task_id=str(i), split="train") for i in range(base)),
        *(
            LearnTask(department="retail", task_id=str(i), split="train", variant=variant(str(i)))
            for i in range(variants)
        ),
    ]


@given(parsers.parse("{base:d} base train tasks and {variants:d} variants"))
def with_variants(ctx: Ctx, base: int, variants: int) -> None:
    ctx.items = items(base, variants)
    ctx.variants = variants


@given(parsers.parse("{base:d} base train tasks and no variant"))
def without_variants(ctx: Ctx, base: int) -> None:
    ctx.items = items(base, 0)


def draw(ctx: Ctx, n: int, size: int, seed: int) -> list[list[LearnTask]]:
    loader = ListDataLoader(ctx.items)
    sampler = exposure_sampler(ctx.items, size, seed)
    if sampler == "epoch_shuffled":
        sampler = EpochShuffledBatchSampler(minibatch_size=size, rng=random.Random(seed))
    return [loader.fetch(sampler.next_minibatch_ids(loader, Iteration(i))) for i in range(n)]  # type: ignore[arg-type]


@when(parsers.parse("{n:d} minibatches of {size:d} are drawn with seed {seed:d}"))
def drawn(ctx: Ctx, n: int, size: int, seed: int) -> None:
    ctx.draws = [draw(ctx, n, size, seed)]


@when(parsers.parse("{n:d} minibatches of {size:d} are drawn with seed {seed:d}, twice"))
def drawn_twice(ctx: Ctx, n: int, size: int, seed: int) -> None:
    ctx.draws = [draw(ctx, n, size, seed), draw(ctx, n, size, seed)]


def variants_in(batch: list[LearnTask]) -> list[str]:
    return [t.task_id for t in batch if t.variant is not None]


@then("each holds exactly one variant")
def one_each(ctx: Ctx) -> None:
    assert all(len(variants_in(b)) == 1 for b in ctx.draws[0])


@then(parsers.parse("the first {n:d} minibatches hold {m:d} different variants"))
def first_distinct(ctx: Ctx, n: int, m: int) -> None:
    found = [variants_in(b)[0] for b in ctx.draws[0][:n]]
    assert len(set(found)) == m


@then("no variant is drawn a third time before every variant is drawn twice")
def balanced(ctx: Ctx) -> None:
    counts: dict[str, int] = {}
    for batch in ctx.draws[0]:
        (found,) = variants_in(batch)
        counts[found] = counts.get(found, 0) + 1
        if counts[found] == 3:
            assert len(counts) == ctx.variants
            assert all(c >= 2 for c in counts.values())


@then("both variants were drawn")
def both_drawn(ctx: Ctx) -> None:
    assert {v for b in ctx.draws[0] for v in variants_in(b)} == {"0", "1"}


@then("both draws are equal")
def equal_draws(ctx: Ctx) -> None:
    first, second = ctx.draws
    assert first == second


@then(parsers.parse("they equal GEPA's epoch-shuffled draws with seed {seed:d}"))
def gepas_own(ctx: Ctx, seed: int) -> None:
    # Without variants the round hands GEPA its own sampler, which shares GEPA's generator.
    assert exposure_sampler(ctx.items, len(ctx.draws[0][0]), seed) == "epoch_shuffled"
    loader = ListDataLoader(ctx.items)
    size = len(ctx.draws[0][0])
    gepa = EpochShuffledBatchSampler(minibatch_size=size, rng=random.Random(seed))
    expected = [
        loader.fetch(gepa.next_minibatch_ids(loader, Iteration(i)))  # type: ignore[arg-type]
        for i in range(len(ctx.draws[0]))
    ]
    assert ctx.draws[0] == expected
