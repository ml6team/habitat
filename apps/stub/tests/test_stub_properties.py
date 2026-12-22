"""Laws of the stub's usage and draws (design note 068): B068.4 to B068.6 as properties."""

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_stub.core.draws import latency, uniform
from habitat_stub.core.script import Timing, default_script
from habitat_stub.core.usage import cached_tokens, prefix_blocks, usage

SCRIPT = default_script()
texts = st.text(alphabet="abcdefgh ", min_size=0, max_size=40_000)


@settings(max_examples=60)
@given(texts, texts, st.booleans())
def test_b068_5_cached_tokens_are_whole_blocks_never_above_input(
    first: str, second: str, share: bool
) -> None:
    prompt = (first + second) if share else second
    seen = set(prefix_blocks(first, SCRIPT))
    cached = cached_tokens(prefix_blocks(prompt, SCRIPT), seen, SCRIPT)
    used = usage(prompt, "ok", cached, 0, SCRIPT)
    assert used.cached_input_tokens <= used.input_tokens
    assert cached % SCRIPT.cache_block_tokens == 0
    assert cached == 0 or cached >= SCRIPT.cache_min_tokens


@settings(max_examples=60)
@given(texts)
def test_b068_5_a_prompt_below_the_minimum_is_never_cached(prompt: str) -> None:
    blocks = prefix_blocks(prompt, SCRIPT)
    short = len(prompt) < SCRIPT.cache_min_tokens * SCRIPT.chars_per_token
    if short:
        assert cached_tokens(blocks, set(blocks), SCRIPT) == 0


@given(st.integers(), st.text(min_size=1), st.integers(0, 50), st.sampled_from(["a", "b"]))
def test_b068_4_draws_are_functions_of_their_inputs(
    seed: int, digest: str, occurrence: int, purpose: str
) -> None:
    draw = uniform(seed, digest, occurrence, purpose)
    assert 0 <= draw < 1
    assert draw == uniform(seed, digest, occurrence, purpose)


@given(st.floats(0, 5), st.floats(0, 5), st.floats(0, 1, exclude_max=True))
def test_b068_7_latency_stays_in_its_range(a: float, b: float, draw: float) -> None:
    timing = Timing(low=min(a, b), high=max(a, b))
    assert timing.low <= latency(timing, draw) <= timing.high
