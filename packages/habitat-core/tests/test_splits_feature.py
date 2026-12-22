"""Step definitions for features/splits.feature (design note 011)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import TaskInfo
from habitat_core.problems import Problems
from habitat_core.splits import (
    SplitLock,
    SplitPolicy,
    check_lock,
    draw,
    sealed_digest,
    split_of,
)

scenarios("splits.feature")

Catalogues = dict[str, tuple[TaskInfo, ...]]


def shop() -> tuple[TaskInfo, ...]:
    return tuple(
        TaskInfo(id=f"s{i}", native_split="test" if i % 4 == 0 else "train") for i in range(20)
    )


def bank() -> tuple[TaskInfo, ...]:
    return tuple(TaskInfo(id=f"b{i:02d}") for i in range(30))


POLICY = SplitPolicy(version=0, seed=11, validation_fraction=0.2, test_counts={"bank": 10})


class Ctx:
    def __init__(self) -> None:
        self.policy = POLICY
        self.catalogues: Catalogues = {}
        self.lock: SplitLock | None = None
        self.result: SplitLock | Problems | None = None
        self.problems: Problems = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def drawn(ctx: Ctx) -> SplitLock:
    assert isinstance(ctx.lock, SplitLock)
    return ctx.lock


@given(parsers.parse('a department "{name}" whose tasks have no native split'))
def unsplit_department(ctx: Ctx, name: str) -> None:
    ctx.catalogues[name] = bank()


@given(parsers.parse('a split policy without a test count for "{name}"'))
def policy_without_count(ctx: Ctx, name: str) -> None:
    ctx.policy = SplitPolicy(version=0, seed=11, validation_fraction=0.2)


@given(parsers.parse('a department "{name}" where some tasks have a native split and some do not'))
def mixed_department(ctx: Ctx, name: str) -> None:
    ctx.catalogues[name] = (*shop(), TaskInfo(id="extra"))


@given(parsers.parse('a drawn lock for departments "{first}" and "{second}"'))
def drawn_lock(ctx: Ctx, first: str, second: str) -> None:
    ctx.catalogues = {"shop": shop(), "bank": bank()}
    result = draw(ctx.policy, ctx.catalogues)
    assert isinstance(result, SplitLock)
    ctx.lock = result


@when("the lock is drawn")
def draw_lock(ctx: Ctx) -> None:
    ctx.result = draw(ctx.policy, ctx.catalogues)


@when(parsers.parse('a task is added to the catalogue of "{name}"'))
def add_task(ctx: Ctx, name: str) -> None:
    ctx.catalogues[name] = (*ctx.catalogues[name], TaskInfo(id="new", native_split="train"))


@when(parsers.parse('a sealed task of "{name}" is moved into train by hand'))
def move_sealed(ctx: Ctx, name: str) -> None:
    lock = drawn(ctx)
    entry = lock.departments[name]
    moved = entry.model_copy(update={"test": entry.test[1:], "train": (*entry.train, "s0")})
    ctx.lock = lock.model_copy(update={"departments": {**lock.departments, name: moved}})


@when("the lock is checked")
def check(ctx: Ctx) -> None:
    ctx.problems = check_lock(drawn(ctx), ctx.policy, ctx.catalogues)


@when("the lock is drawn again from the same policy and catalogues")
def redraw(ctx: Ctx) -> None:
    ctx.result = draw(ctx.policy, ctx.catalogues)


@then(parsers.parse('the draw is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.result, tuple)
    assert any(name in p.message for p in ctx.result)


@then(parsers.parse('a problem names "{name}"'))
def names(ctx: Ctx, name: str) -> None:
    assert any(name in p.message for p in ctx.problems), ctx.problems


@then("no sealed task id appears in the lock's JSON")
def no_plain_sealed(ctx: Ctx) -> None:
    text = drawn(ctx).model_dump_json()
    sealed = [t.id for t in shop() if t.native_split == "test"]
    assert all(f'"{task}"' not in text for task in sealed)
    assert all(sealed_digest("shop", task) in text for task in sealed)


@then("the two locks are equal")
def equal(ctx: Ctx) -> None:
    assert ctx.result == ctx.lock


@then(parsers.parse('every sealed task of "{name}" answers "{split}"'))
def sealed_answer(ctx: Ctx, name: str, split: str) -> None:
    for task in (t for t in shop() if t.native_split == "test"):
        assert split_of(drawn(ctx), name, task.id) == split


@then("a task that is not in the catalogue answers nothing")
def unknown_task(ctx: Ctx) -> None:
    assert split_of(drawn(ctx), "shop", "missing") is None
