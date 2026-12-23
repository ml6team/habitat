# habitat-rollout

Rollout worker (zone C, design note 015): runs one agent's harness on an environment session. The Habitat DSPy harness has two modules, `triage` and `resolve`, each calling its own model role. Its loop is a pure state machine with a step budget, a loop guard and an unknown-tool rule. Tools are called over MCP, messages through the env runtime's session API.

**Harness profiles** (design note 041). An episode request may carry the agent's harness profile (`agent.profile`); without one the harness runs its defaults, which are its behaviour before Phase 5, exactly. A profile sets where the context's instructions sit (`instructions_at`: the system message, a last input field after the conversation and tools, or both), the step budget, the loop guard's repeat limit and the tool-result clip, a closed catalogue of pure middlewares (`argument_repair`, `retry_before_reply`, `end_checklist`, `loop_guard`; in `core/harness.py` and `core/loop.py`), notes appended to tool descriptions, hidden tools, and the `verifier` sub-agent, a second call of the resolve model that may veto a write before it runs. Settings only narrow what the session offers. `GET /harness/{name}` serves the default profile beside the default instructions: the seed for control. The episode summary counts each middleware's interventions.

**Context v2 delivery** (design note 107 §3, ADR information-rule). The opening may name the episode's `department`. After triage the rollout chooses, once per episode, what the context delivers (`core/delivery.py`): the department's policy digest, and the playbook items and exemplars whose scope fits the department, triage's process and the offered tools, at most the profile's `playbook_k` and `exemplar_k`. Resolve reads them as the inputs `policy_rules`, `playbook` and `examples`, after its own inputs and before the placed instructions; a context without these sections gives exactly the earlier prompt. The planner and the verifier run with the context's instructions for them, and the verifier also reads `policy_rules`. A context's tool guide joins its tool's description as `Guide: ...`, replacing the profile's note for that tool. `GET /harness/{name}` also lists the optional modules' default instructions (`optional`). The summary records the delivered ids (`context_items`) and each section's estimated tokens (`context_tokens`).

```
uv run uvicorn --factory habitat_rollout.api:create_app --port 8082
uv run pytest                     # offline: a scripted model, an in-memory desk and tools
```

`habitat up` starts it for you.
