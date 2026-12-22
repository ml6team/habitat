# habitat-env

Environment runtime (zone B, design note 013): one session per episode over a workspace's packs, each department's tools served over MCP at `/mcp/<department>`, and the customer side of the conversation (a pack's simulator or replay, or a human seat). Every tool call is logged with the states before and after, hash-chained, and the record checks itself at close. Sealed tasks open only with the gate's token. Runs only trusted code; generated components go to `apps/sandbox`.

A session on a train task may run on a variant (design note 026): setup calls replayed after reset, EnvHarness rules posted one hook at a time to the sandbox runner (`HABITAT_SANDBOX_URL`) with a copy of the state, and a customer who walks away. A hook that writes to its copy is refused, switched off and logged as a verifier touch. `HABITAT_ENV_ALLOW_EXPOSED=1` (`habitat up --exposed-components`) lets such writes land instead, for principle 2's exposed arm only.

```
HABITAT_WORKSPACE=../../examples/commerce-demo TAU2_DATA_DIR=../../.vendor/tau2-bench/data \
  uv run uvicorn --factory habitat_env.api:create_app_from_environ --port 8081
uv run pytest                     # offline: an in-memory pack
uv run pytest -m tau              # all 375 τ gold trajectories through the runtime
```

`habitat up` starts it for you.
