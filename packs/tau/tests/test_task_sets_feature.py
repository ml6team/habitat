"""Step definitions for features/task_sets.feature (design note 104). Needs the τ clone."""

from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

pytestmark = pytest.mark.tau

scenarios("task_sets.feature")


@pytest.fixture(scope="module")
def telecom(tau_data_dir: Path) -> Any:
    from habitat_pack_tau import environment

    return environment("telecom", {})


class Ctx:
    def __init__(self) -> None:
        self.pack: Any = None
        self.listed: tuple[tuple[str, str], ...] = ()
        self.task_id = ""
        self.found: Any = None
        self.error: Exception | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("τ's telecom domain")
def telecom_domain(ctx: Ctx, telecom: Any) -> None:
    ctx.pack = telecom


@when(parsers.parse('the pack lists the "{name}" task set outside the catalogue'))
def lists_outside(ctx: Ctx, name: str) -> None:
    ctx.listed = ctx.pack.pool(name)


@then(parsers.parse("it lists {count:d} tasks"))
def lists_count(ctx: Ctx, count: int) -> None:
    assert len(ctx.listed) == count
    assert len({task_id for task_id, _ in ctx.listed}) == count


@then(
    parsers.parse(
        'their case types are "{first}" {first_count:d}, "{second}" {second_count:d} '
        'and "{third}" {third_count:d}'
    )
)
def case_types(
    ctx: Ctx,
    first: str,
    first_count: int,
    second: str,
    second_count: int,
    third: str,
    third_count: int,
) -> None:
    counts = Counter(case for _, case in ctx.listed)
    assert counts == {first: first_count, second: second_count, third: third_count}


@then("none of them is a catalogue task")
def none_in_catalogue(ctx: Ctx) -> None:
    catalogue = {t.id for t in ctx.pack.catalogue()}
    assert len(catalogue) == 114
    assert not catalogue & {task_id for task_id, _ in ctx.listed}


@given(parsers.parse('a task of the "{name}" set outside the catalogue'))
def pool_task(ctx: Ctx, name: str) -> None:
    ctx.task_id = ctx.pack.pool(name)[0][0]


@when("the pack looks the task up by its id")
def look_up(ctx: Ctx) -> None:
    ctx.found = ctx.pack.task(ctx.task_id)


@then("it finds the task and builds its environment")
def builds(ctx: Ctx) -> None:
    from habitat_pack_tau import evaluation, load

    assert ctx.found.id == ctx.task_id
    assert ctx.pack.serves(ctx.task_id)
    # The start state is τ's own, built from the task as a catalogue task's is.
    state = ctx.pack.reset(ctx.task_id, 0)
    fresh = load.fresh_environment("telecom", ctx.found)
    assert state.digest == load.state_digest(fresh)
    assert {t.side for t in ctx.pack.tools(ctx.task_id)} == {"agent", "customer"}
    # Its gold calls, stepped through the pack, reach what τ's live path reaches.
    gold = evaluation(ctx.pack).gold(ctx.task_id)
    assert gold
    for call in gold:
        state = ctx.pack.step(state, call).state
    load.execute_live(fresh, load.gold_calls(ctx.found))
    assert state.digest == load.state_digest(fresh)


@when(parsers.parse('the pack lists the "{name}" task set'))
def lists_set(ctx: Ctx, name: str) -> None:
    try:
        ctx.pack.pool(name)
    except ValueError as error:
        ctx.error = error


@then(parsers.parse('it is refused naming the set "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert ctx.error is not None
    assert repr(name) in str(ctx.error)


def test_every_task_set_a_domain_names_loads(tau_data_dir: Path) -> None:
    """The sets are τ's split names; each loads, and banking, without a split file, has its
    base set only (design note 104)."""
    from habitat_pack_tau import load

    assert set(load.task_sets("telecom")) == {"base", "small", "train", "test", "full"}
    assert load.task_sets("banking_knowledge") == ("base",)
    for domain in load.DOMAINS:
        assert load.task_sets(domain)[0] == "base"
        for name in load.task_sets(domain):
            assert load.task_set(domain, name)
