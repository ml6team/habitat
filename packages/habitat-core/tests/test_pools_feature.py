"""Step definitions for features/pools.feature (design note 104)."""

import json
from collections import Counter
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.domain import TaskInfo
from habitat_core.pools import (
    DrawSpec,
    Pool,
    PoolDraw,
    PoolsManifest,
    PoolTask,
    SplitStamp,
    case_type,
    draw,
    listing_problems,
    load_pools,
    stamp,
)
from habitat_core.problems import Problems
from habitat_core.splits import (
    SplitLock,
    SplitPolicy,
    lock_digest,
    sealed_digest,
    split_of,
)
from habitat_core.splits import draw as draw_splits

scenarios("pools.feature")


class Ctx:
    def __init__(self) -> None:
        self.pools_data: dict[str, object] = {}
        self.loaded: PoolsManifest | Problems | None = None
        self.pool: tuple[str, Pool] = ("", Pool(department="telecom", task_set="full"))
        self.catalogue: tuple[TaskInfo, ...] = ()
        self.catalogues: dict[str, tuple[TaskInfo, ...]] = {}
        self.policy = SplitPolicy(version=0, seed=20261008, validation_fraction=0.2)
        self.result: SplitLock | Problems | None = None
        self.problems: Problems = ()
        self.lock_text = ""
        self.lock: SplitLock | None = None
        self.listing: tuple[PoolTask, ...] = ()
        self.spec = DrawSpec(seed=0, size=1, block=1)
        self.draws: tuple[PoolDraw, ...] = ()
        self.stamp: SplitStamp | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def department(name: str, train: int, test: int) -> tuple[TaskInfo, ...]:
    return (
        *(TaskInfo(id=f"{name}-train-{i}", native_split="train") for i in range(train)),
        *(TaskInfo(id=f"{name}-test-{i}", native_split="test") for i in range(test)),
    )


def drawn(ctx: Ctx) -> SplitLock:
    assert isinstance(ctx.result, SplitLock), ctx.result
    return ctx.result


def pool_draw(ctx: Ctx, listing: tuple[PoolTask, ...], spec: DrawSpec) -> PoolDraw:
    result = draw(ctx.pool[0], listing, spec)
    assert isinstance(result, PoolDraw), result
    return result


def listing_of(counts: dict[str, int]) -> tuple[PoolTask, ...]:
    """Ids shaped like τ telecom's full set: the case type in a leading bracket."""
    ids = (f"[{kind}]task_{i:04d}" for kind, count in counts.items() for i in range(count))
    return tuple(PoolTask(id=i, case_type=case_type(i)) for i in ids)


# B104.3: the manifest and the listing


@given(parsers.parse('a pools file with the pool "{name}" for the department "{department}"'))
def pools_file(ctx: Ctx, name: str, department: str) -> None:
    ctx.pools_data = {"version": 0, "pools": {name: {"department": department, "task_set": "full"}}}


@when(parsers.parse("the pools are loaded against departments {first} and {second}"))
def load(ctx: Ctx, first: str, second: str) -> None:
    ctx.loaded = load_pools(ctx.pools_data, (first, second))


@then(parsers.parse('they are refused naming the pool "{name}" and the department "{department}"'))
def pools_refused(ctx: Ctx, name: str, department: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    assert any(name in p.message and department in p.message for p in ctx.loaded), ctx.loaded


@given(parsers.parse('the pool "{name}" that excludes the catalogue'))
def excluding_pool(ctx: Ctx, name: str) -> None:
    ctx.pool = (name, Pool(department="telecom", task_set="full"))
    assert ctx.pool[1].exclude_catalogue


@given(parsers.parse('a listing that holds the catalogue task "{task}"'))
def listing_with_catalogue_task(ctx: Ctx, task: str) -> None:
    ctx.catalogue = (TaskInfo(id=task, native_split="train"), TaskInfo(id="t-base-2"))
    ctx.listing = (
        PoolTask(id="t-full-1", case_type="all"),
        PoolTask(id=task, case_type="all"),
        PoolTask(id="t-full-2", case_type="all"),
    )


@when("the pool's listing is checked against the catalogue")
def check_listing(ctx: Ctx) -> None:
    name, pool = ctx.pool
    ctx.problems = listing_problems(name, pool, ctx.listing, (t.id for t in ctx.catalogue))


@then(parsers.parse('it is refused naming the task "{task}"'))
def listing_refused(ctx: Ctx, task: str) -> None:
    assert ctx.problems
    assert all(task in p.message and ctx.pool[0] in p.message for p in ctx.problems), ctx.problems


# B104.4: the evaluation split


@given(
    parsers.parse(
        'a department "{name}" with {train:d} train-native tasks and {test:d} test-native tasks'
    )
)
def native_department(ctx: Ctx, name: str, train: int, test: int) -> None:
    ctx.catalogues[name] = department(name, train, test)


@given(
    parsers.parse(
        "a split policy with a selection fraction of {fraction:g}"
        ' and an evaluation count of {count:d} for "{name}"'
    )
)
def evaluation_policy(ctx: Ctx, fraction: float, count: int, name: str) -> None:
    ctx.policy = SplitPolicy(
        version=0, seed=20261008, validation_fraction=fraction, evaluation_counts={name: count}
    )


@when("the splits are drawn")
def draw_lock(ctx: Ctx) -> None:
    ctx.result = draw_splits(ctx.policy, ctx.catalogues)


@then(
    parsers.parse(
        "{name} has {train:d} train, {selection:d} selection, {evaluation:d} evaluation"
        " and {sealed:d} sealed tasks"
    )
)
def split_sizes(
    ctx: Ctx, name: str, train: int, selection: int, evaluation: int, sealed: int
) -> None:
    lock = drawn(ctx)
    entry = lock.departments[name]
    sizes = (len(entry.train), len(entry.validation), len(entry.evaluation), len(entry.test))
    assert sizes == (train, selection, evaluation, sealed)
    answers = Counter(split_of(lock, name, t.id) for t in ctx.catalogues[name])
    assert answers == {
        "train": train,
        "validation": selection,
        "evaluation": evaluation,
        "test": sealed,
    }


@then("no task is in two splits")
def disjoint(ctx: Ctx) -> None:
    for name, entry in drawn(ctx).departments.items():
        catalogue = ctx.catalogues[name]
        native_train = {t.id for t in catalogue if t.native_split == "train"}
        sealed = {sealed_digest(name, t.id) for t in catalogue if t.native_split == "test"}
        open_splits = (*entry.train, *entry.validation, *entry.evaluation)
        assert len(set(open_splits)) == len(open_splits)
        assert set(open_splits) == native_train
        assert set(entry.test) == sealed


@then("the selection tasks are the ones drawn without an evaluation count")
def selection_unchanged(ctx: Ctx) -> None:
    without = draw_splits(ctx.policy.model_copy(update={"evaluation_counts": {}}), ctx.catalogues)
    assert isinstance(without, SplitLock)
    for name, entry in drawn(ctx).departments.items():
        assert entry.validation == without.departments[name].validation
        assert entry.test == without.departments[name].test
        assert set(entry.train) | set(entry.evaluation) == set(without.departments[name].train)


@then(parsers.parse("{name} has no evaluation tasks"))
def no_evaluation(ctx: Ctx, name: str) -> None:
    entry = drawn(ctx).departments[name]
    assert entry.evaluation == ()
    assert "evaluation" not in entry.model_dump(mode="json")


@then(parsers.parse('the draw is refused naming "{name}"'))
def draw_refused(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.result, tuple), ctx.result
    assert any(name in p.message for p in ctx.result), ctx.result


# B104.5: a lock from before this note


# The reference workspace's lock as committed before this note; retail's re-split (note 104
# §2) changed the live one.
LOCK_BEFORE_104 = Path(__file__).parent / "fixtures" / "splits-lock-before-104.json"


@given("the split lock of the reference workspace as committed before this note")
def committed_lock(ctx: Ctx) -> None:
    ctx.lock_text = LOCK_BEFORE_104.read_text(encoding="utf-8")


@when("it is loaded and digested")
def load_lock(ctx: Ctx) -> None:
    ctx.lock = SplitLock.model_validate_json(ctx.lock_text)


@then("it loads, no department has evaluation tasks, and its digest is unchanged")
def lock_unchanged(ctx: Ctx) -> None:
    assert ctx.lock is not None
    assert ctx.lock.departments
    assert all(entry.evaluation == () for entry in ctx.lock.departments.values())
    as_committed = canonical_json(json.loads(ctx.lock_text))
    assert canonical_json(ctx.lock.model_dump(mode="json")) == as_committed
    assert lock_digest(ctx.lock) == "sha256:" + sha256_hex(as_committed)


# B104.6: the draw


@given(
    parsers.parse('a pool listing of {a:d} "{kind_a}", {b:d} "{kind_b}" and {c:d} "{kind_c}" tasks')
)
def pool_listing(ctx: Ctx, a: int, kind_a: str, b: int, kind_b: str, c: int, kind_c: str) -> None:
    ctx.pool = ("telecom-full", Pool(department="telecom", task_set="full"))
    ctx.listing = listing_of({kind_a: a, kind_b: b, kind_c: c})


@when(parsers.parse("{size:d} tasks are drawn in blocks of {block:d} with seed {seed:d}"))
def draw_pool(ctx: Ctx, size: int, block: int, seed: int) -> None:
    ctx.spec = DrawSpec(seed=seed, size=size, block=block)
    ctx.draws = (pool_draw(ctx, ctx.listing, ctx.spec),)


@when(
    parsers.parse(
        "{size:d} tasks are drawn in blocks of {block:d} with seed {seed:d},"
        " once from the listing and once from it reversed"
    )
)
def draw_both_orders(ctx: Ctx, size: int, block: int, seed: int) -> None:
    ctx.spec = DrawSpec(seed=seed, size=size, block=block)
    ctx.draws = (
        pool_draw(ctx, ctx.listing, ctx.spec),
        pool_draw(ctx, ctx.listing[::-1], ctx.spec),
    )


@then(parsers.parse('the draw holds {a:d} "{kind_a}", {b:d} "{kind_b}" and {c:d} "{kind_c}" tasks'))
def draw_holds(ctx: Ctx, a: int, kind_a: str, b: int, kind_b: str, c: int, kind_c: str) -> None:
    kinds = Counter(case_type(task) for block in ctx.draws[0].blocks for task in block)
    assert kinds == {kind_a: a, kind_b: b, kind_c: c}


@then(parsers.parse("it is cut into {count:d} blocks of {size:d}"))
def cut_into_blocks(ctx: Ctx, count: int, size: int) -> None:
    assert [len(block) for block in ctx.draws[0].blocks] == [size] * count


@then("no task appears twice")
def unique(ctx: Ctx) -> None:
    tasks = [task for block in ctx.draws[0].blocks for task in block]
    assert len(set(tasks)) == len(tasks)
    assert set(tasks) <= {t.id for t in ctx.listing}


@then("both draws have the same blocks and the same digest")
def same_draws(ctx: Ctx) -> None:
    first, second = ctx.draws
    assert first.blocks == second.blocks
    assert first.listing == second.listing
    assert first.digest == second.digest
    assert first == second


@then(parsers.parse("a draw with seed {seed:d} has another digest"))
def other_seed(ctx: Ctx, seed: int) -> None:
    other = pool_draw(ctx, ctx.listing, ctx.spec.model_copy(update={"seed": seed}))
    assert other.digest != ctx.draws[0].digest
    assert other.listing == ctx.draws[0].listing


# B104.8: a result names both digests


@given("a split lock and a draw from a pool")
def lock_and_draw(ctx: Ctx) -> None:
    ctx.result = draw_splits(ctx.policy, {"telecom": department("telecom", 20, 10)})
    ctx.pool = ("telecom-full", Pool(department="telecom", task_set="full"))
    ctx.listing = listing_of({"mms_issue": 30, "service_issue": 10})
    ctx.draws = (pool_draw(ctx, ctx.listing, DrawSpec(seed=3, size=8, block=4)),)


@when("a result is stamped with them")
def stamp_result(ctx: Ctx) -> None:
    ctx.stamp = stamp(drawn(ctx), ctx.draws[0])


@then("it names the split lock's digest and the draw's digest")
def stamped(ctx: Ctx) -> None:
    assert ctx.stamp is not None
    assert ctx.stamp.split_lock == lock_digest(drawn(ctx))
    assert ctx.stamp.draw == ctx.draws[0].digest
    assert ctx.stamp.split_lock.startswith("sha256:")
    assert ctx.stamp.draw.startswith("sha256:")
