# The performance agent plans first, then writes one change set

Status: in force, 23 Dec 2026.

## Context

A model asked to fix a failure will write a fix, whether or not the diagnosis holds. It also tends to copy the failing case into the instructions, which passes that case and teaches nothing.

## Decision

- **Job, in two steps.** First a plan for one diagnosis: what to change, what it predicts and what it puts at risk, or a rejection of the diagnosis when the data does not support it. Then the change set that carries out the plan.
- **What it can change today,** for one agent and at most once each:

| Surface | Layer |
|---|---|
| Instructions for resolving a case | Context |
| Instructions for triage | Context |
| Playbook items | Context |
| Harness settings inside the envelope | Harness |

- **It has a workshop:** tools that show the agent's configuration, call a [learner](../learning-harness/learners.md) for a draft, and check a change set before it is handed in.
- **Control registers the change,** not the agent. A change is refused if it holds specifics of a case, goes outside the envelope or touches an unknown surface. The agent gets one more try; then the plan is a dead end.

## Consequences

- One change set may touch both context and harness. It is recorded under the diagnosis's layer, and its change lines name both, so its gain says nothing about either layer alone. See the [information rule](../working-agents/information-rule.md).

## Not built

Plugins, models, exemplars, tool guides, the policy digest and the organisation cannot be changed from a loop. The workshop answers "not offered" to a request for a plugin or an environment search.

## Alternatives rejected

- **A model that judges whether a change leaks case details:** a string check is cheaper and cannot be persuaded.
- **Diagnosis and fix by one agent:** see [four agents](../learning-harness/four-agents.md).

Code: `apps/learn/src/habitat_learn/core/performance.py`, `shell/benches.py`, `shell/workshop_server.py`.
