# The proof spec's dry run

`events.jsonl` is the synthetic dry run of `proof-telco-context` (design note 145, B145.6), copied as it came, for the stage's scenarios (B145.8 between blocks, B145.23's lead-in). Regenerate it from the repository root:

    UV_PYTHON=3.12 uv run --frozen --project apps/control habitat experiment proof-telco-context \
        --simulate --workspace examples/commerce-demo --profile workstation_fast
    cp runs/sim-proof-telco-context-comparison-s0/events.jsonl web/tests/fixtures/stage-run/proof-dry-run/

It replays with the commerce demo's declaration: `habitat replay <this log> --workspace examples/commerce-demo`, then `/stage`.
