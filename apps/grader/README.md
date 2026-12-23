# habitat-grader

The gate grader, in trust zone A (design notes 007 and 014, ADR grading-by-replay). It grades episode records from any pack, scores the baselines, and runs the grader tests. It computes every verdict itself: it replays the recorded tool calls and the gold actions on fresh environments, compares state digests, and raises a tamper alarm when the runtime reported a state the recorded calls do not produce. τ-bench's evaluator is pinned at tag v2.0.0 and wrapped, not rewritten; upstream grader bugs #554 and #555 are patched from here.

```
uv sync
uv run python -m habitat_grader validate --workspace ../../examples/commerce-demo   # the grader tests
uv run pytest                                   # offline suite
TAU2_DATA_DIR=../../.vendor/tau2-bench/data uv run pytest -m tau   # needs the pinned τ clone
uv run ruff format --check . && uv run ruff check . && uv run pyright && uv run lint-imports
```

The τ data is not part of the package or the image: point `TAU2_DATA_DIR` at a clone of tau2-bench at tag v2.0.0. Run with `PYTHON_DOTENV_DISABLED=1` and `LITELLM_LOCAL_MODEL_COST_MAP=True` (spike 04): tau2 otherwise loads a `.env` from a parent directory at import, and LiteLLM fetches a price map from the network.
