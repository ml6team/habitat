"""Laws of the pacing core (design note 069): B069.3 and B069.6 as properties."""

from hypothesis import given
from hypothesis import strategies as st

from habitat_core.pacing import Backoff, Pacing, admit, finish, opened, ramped_waves, wait

pacings = st.builds(
    Pacing,
    slots=st.integers(1, 64),
    ramp_from=st.none() | st.integers(1, 64),
    throttle_ceiling=st.floats(0, 1),
    window=st.integers(1, 16),
)
# A step: admit an episode (None) or finish one with (calls, throttled).
steps = st.lists(
    st.none() | st.tuples(st.integers(0, 40), st.integers(0, 40)), min_size=0, max_size=120
)


@given(pacings, steps)
def test_b069_3_the_limit_stays_within_one_and_the_slots(
    pacing: Pacing, moves: list[tuple[int, int] | None]
) -> None:
    slots = opened(pacing)
    for move in moves:
        if move is None:
            admitted = admit(slots)
            if admitted is not None:
                assert admitted.in_flight <= slots.limit
                slots = admitted
        elif slots.in_flight > 0:
            calls, throttled = move
            slots = finish(slots, pacing, calls, throttled)
        assert 1 <= slots.limit <= pacing.slots
        assert slots.in_flight >= 0
        assert len(slots.window) <= pacing.window


@given(pacings, st.integers(0, 2000))
def test_ramped_waves_never_beat_the_plain_arithmetic(pacing: Pacing, episodes: int) -> None:
    plain = -(-episodes // pacing.slots)
    assert ramped_waves(episodes, pacing) >= plain


backoffs = st.builds(
    Backoff,
    attempts=st.integers(1, 20),
    base=st.floats(0, 60),
    factor=st.floats(1, 10),
    cap=st.floats(0, 600),
    jitter=st.floats(0, 60),
)


@given(backoffs, st.integers(1, 40), st.floats(0, 1, exclude_max=True))
def test_b069_6_a_wait_is_truncated_and_never_below_the_exponential(
    backoff: Backoff, retry: int, draw: float
) -> None:
    seconds = wait(backoff, retry, draw)
    assert 0 <= seconds <= backoff.cap
    try:
        exponential = backoff.base * backoff.factor ** (retry - 1)
    except OverflowError:
        return
    if exponential < backoff.cap:
        assert seconds >= exponential


@given(backoffs, st.integers(1, 39), st.floats(0, 1, exclude_max=True))
def test_b069_6_without_jitter_waits_never_shrink(
    backoff: Backoff, retry: int, draw: float
) -> None:
    flat = backoff.model_copy(update={"jitter": 0.0})
    assert wait(flat, retry + 1, draw) >= wait(flat, retry, draw)


@given(backoffs, st.floats(0, 1), st.floats(0, 1))
def test_b069_6_expected_waits_grow_with_the_throttle_rate(
    backoff: Backoff, low: float, high: float
) -> None:
    from habitat_core.pacing import expected_wait

    low, high = min(low, high), max(low, high)
    assert expected_wait(backoff, 0) == 0
    assert 0 <= expected_wait(backoff, low) <= expected_wait(backoff, high) + 1e-9
    assert expected_wait(backoff, high) <= backoff.cap * (backoff.attempts - 1) + 1e-9
