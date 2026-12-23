# Every model and tool call passes one gateway

Status: in force, 23 Dec 2026. Replaces ADR-004.

## Context

Agents, learners and customers all call models and tools. Limits inside an agent's own process do not hold when that process runs code written by a model. Provider keys must exist in one place.

## Decision

- **[agentgateway](https://agentgateway.dev), pinned by digest, is the only route** in the stack to models, to departments' tools and to the learning agents' own tools. Each has its own port.
- **Its configuration is generated** from the workspace by a pure function, and tested against the pinned version.
- **One key per model role, per agent's tools and per learning agent.** A key reaches exactly what its holder needs, expires, and is stored as a hash. Provider keys exist only in the gateway.
- **Tools are granted by name** from a lock file that people own. A tool that a department adds stays hidden until a person locks it.
- **The gateway tells the environment who is calling.** A session answers only the agent it was opened for.
- **It records every tool call,** which gives the [grader](../evidence/grading-by-replay.md) its second witness, and enforces a token budget per role.
- **A planted key** that nothing should use raises an alarm when it is used.

## Consequences

- Budgets are charged after an answer, so the last call can overshoot.
- Rendering the configuration again replaces every key.

## What goes around it

- `--direct`, for development without the stack. Those episodes are recorded as ungoverned.
- A local coding assistant used as the lab runner model. It is reached through the gateway and makes its own provider calls behind that.

## Alternatives rejected

- **A proxy library inside each app:** enforced by the process it should limit.
- **A cloud provider's managed gateway:** ties the lab to one cloud.
- **A second gateway for the learning agents:** two sets of rules to keep equal.

Code: `packages/habitat-core/src/habitat_core/gateway.py`; `gateway/`; `apps/env/src/habitat_env/core/binding.py`.
