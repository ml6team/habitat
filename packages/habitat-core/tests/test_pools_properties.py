"""Properties of every draw from a pool (design note 104, B104.6)."""

from collections import Counter
from fractions import Fraction

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.pools import DrawSpec, PoolDraw, PoolTask, case_type, draw

Drawn = tuple[tuple[PoolTask, ...], DrawSpec]


@st.composite
def listing_and_spec(draw_: st.DrawFn) -> Drawn:
    """A listing of up to four case types, one of them possibly without a bracket ("all"), and
    a spec whose size is a whole number of blocks no larger than the listing."""
    counts = draw_(st.lists(st.integers(min_value=1, max_value=60), min_size=1, max_size=4))
    ids = [
        f"[kind_{k}]task_{i}" if k else f"task_{i}"
        for k, count in enumerate(counts)
        for i in range(count)
    ]
    listing = tuple(PoolTask(id=i, case_type=case_type(i)) for i in ids)
    block = draw_(st.integers(min_value=1, max_value=min(12, len(listing))))
    blocks = draw_(st.integers(min_value=1, max_value=len(listing) // block))
    seed = draw_(st.integers(min_value=0, max_value=2**31))
    return listing, DrawSpec(seed=seed, size=block * blocks, block=block)


def drawn(listing: tuple[PoolTask, ...], spec: DrawSpec) -> PoolDraw:
    result = draw("pool", listing, spec)
    assert isinstance(result, PoolDraw), result
    return result


@settings(max_examples=150, deadline=None)
@given(case=listing_and_spec(), data=st.data())
def test_b104_6_any_order_of_the_listing_gives_the_same_draw(
    case: Drawn, data: st.DataObject
) -> None:
    listing, spec = case
    shuffled = data.draw(st.permutations(listing))
    assert drawn(tuple(shuffled), spec) == drawn(listing, spec)


@settings(max_examples=150, deadline=None)
@given(case=listing_and_spec())
def test_b104_6_every_drawn_task_is_from_the_listing_once(case: Drawn) -> None:
    listing, spec = case
    tasks = [task for block in drawn(listing, spec).blocks for task in block]
    assert len(tasks) == spec.size
    assert len(set(tasks)) == len(tasks)
    assert set(tasks) <= {t.id for t in listing}


@settings(max_examples=150, deadline=None)
@given(case=listing_and_spec())
def test_b104_6_case_types_are_in_proportion(case: Drawn) -> None:
    listing, spec = case
    pool = Counter(t.case_type for t in listing)
    held = Counter(case_type(task) for block in drawn(listing, spec).blocks for task in block)
    for kind, count in pool.items():
        assert abs(held[kind] - Fraction(spec.size * count, len(listing))) < 1


@settings(max_examples=150, deadline=None)
@given(case=listing_and_spec())
def test_b104_6_every_block_is_as_stratified_as_its_size_allows(case: Drawn) -> None:
    listing, spec = case
    blocks = drawn(listing, spec).blocks
    assert [len(block) for block in blocks] == [spec.block] * (spec.size // spec.block)
    held = Counter(case_type(task) for block in blocks for task in block)
    for block in blocks:
        in_block = Counter(case_type(task) for task in block)
        for kind, total in held.items():
            assert abs(in_block[kind] - Fraction(total, len(blocks))) < 1
