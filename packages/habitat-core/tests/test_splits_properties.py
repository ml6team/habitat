"""Properties of every drawn lock (design note 011, B011.7)."""

from hypothesis import given
from hypothesis import strategies as st

from habitat_core.domain import TaskInfo
from habitat_core.splits import SplitLock, SplitPolicy, draw, sealed_digest


@st.composite
def native_catalogue(draw_: st.DrawFn) -> tuple[TaskInfo, ...]:
    size = draw_(st.integers(min_value=2, max_value=60))
    tests = draw_(
        st.sets(st.integers(min_value=0, max_value=size - 1), min_size=1, max_size=size - 1)
    )
    return tuple(
        TaskInfo(id=f"t{i}", native_split="test" if i in tests else "train") for i in range(size)
    )


@given(
    catalogue=native_catalogue(),
    seed=st.integers(min_value=0, max_value=2**31),
    fraction=st.floats(min_value=0.05, max_value=0.5),
)
def test_b011_7_every_task_lands_in_exactly_one_split(
    catalogue: tuple[TaskInfo, ...], seed: int, fraction: float
) -> None:
    lock = draw(SplitPolicy(version=0, seed=seed, validation_fraction=fraction), {"d": catalogue})
    assert isinstance(lock, SplitLock)
    entry = lock.departments["d"]
    native_train = {t.id for t in catalogue if t.native_split == "train"}
    native_test = {sealed_digest("d", t.id) for t in catalogue if t.native_split == "test"}
    assert set(entry.validation) <= native_train
    assert set(entry.train) | set(entry.validation) == native_train
    assert not set(entry.train) & set(entry.validation)
    assert set(entry.test) == native_test


@given(size=st.integers(min_value=3, max_value=80), seed=st.integers(min_value=0, max_value=2**31))
def test_b011_7_unsplit_catalogue_draws_the_declared_test_count(size: int, seed: int) -> None:
    catalogue = tuple(TaskInfo(id=f"t{i}") for i in range(size))
    count = max(1, size // 3)
    policy = SplitPolicy(version=0, seed=seed, validation_fraction=0.2, test_counts={"d": count})
    lock = draw(policy, {"d": catalogue})
    assert isinstance(lock, SplitLock)
    entry = lock.departments["d"]
    assert len(entry.test) == count
    assert len(entry.train) + len(entry.validation) + len(entry.test) == size
