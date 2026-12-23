# A department comes from a pack, and the pack keeps the answers apart

Status: in force, 23 Dec 2026.

## Context

Departments come from different places: a public benchmark, someone's own tools over a database. Each has a policy, tools, data, customers and correct answers. The agent must be able to reach the first three and never the last.

## Decision

- **A pack supplies a department:** its environment, its simulated customer and its evaluation, each made by a separate factory. `org.yaml` places the department in the organisation.
- **Correct answers exist only in the evaluation part,** which the [grader](../evidence/grading-by-replay.md) loads. The environment runtime and the grader are the only apps that load packs.
- **The customer lives in the environment runtime,** because the customer's instructions hold things the agent must find out by asking.
- **Agents reach tools over MCP,** through the gateway. A session has an explicit id, and serves only the agent it was opened for.
- **The customer's seat** can be taken by a simulator, a person, a recording or nobody.
- **τ-bench is downloaded, not copied** into the repository. `packs/mcp_sqlite_example` with `fixtures/library-desk` shows a department built from scratch.

## Consequences

- A new department needs no change to any app.
- A company can be one agent or a team that hands a case over inside one episode. The example has both.

## Alternatives rejected

- **Tools over a REST API:** users' tools already speak MCP, and the gateway checks each tool by name.
- **An MCP session as the environment's session:** ties a case to one connection.
- **One agent with every company's tools:** hides handovers, which are what fails.

Code: `packages/habitat-sdk/src/habitat_sdk/protocols.py`; `apps/env/src/habitat_env/shell/runtime.py`; `packs/`.
