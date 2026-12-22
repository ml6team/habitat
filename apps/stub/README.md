# habitat-stub

The stub model: an OpenAI-compatible server that answers the workspaces' `fake` backend offline, in the shape of the hosted models. The `stub` profile uses it.

- `habitat_stub.core`: the script (personas per model name, their lines and timing), reading DSPy's, Habitat's triage and τ's user-simulator prompts, each persona's answer, seeded latency and throttling, and usage with prefix-cached input tokens. Pure, enforced by import-linter.
- `habitat_stub.api`: `POST /v1/chat/completions`, `GET /v1/models`, `GET /stats` (calls, 429s, tokens and latency per model) and `GET /healthz`, from a script file or the default script, with the seed, throttle rate, latency range and capacity as options or environment variables (`HABITAT_STUB_*`).
- `habitat_stub.core.calibration`: the calibration recorder (design note 088). It reads recorded model calls, a contract run's `calls.jsonl` (note 087) or the gateway's trace store, never a sealed span, and writes per role paired samples of latency, output and thinking tokens, and characters per token. Applied to a script, each stub model replays the samples of the roles the `stub` profile routes to it.
- `habitat_stub.shell.ledger`: the only state, the ledger per model, the calls in flight, each request's arrivals and the prefix cache; answers never depend on it. Loading a script or calibration file.

It proves plumbing (parallel episodes, slots, backoff, cost from usage), never the speed, quality or cost of real models.

```
uv run pytest                                              # offline suite
uv run habitat-stub serve --port 8000 --throttle 0.05      # 1 to 3 seconds a call, 5% 429s
make stub                                                  # the same, from the repository root
uv run habitat-stub calibrate --calls runs/contracts/<run>/calls.jsonl \
  --spans traces.jsonl --out calibration/fast.json         # after M2b: the recorded shape
uv run habitat-stub serve --calibration calibration/fast.json
```
