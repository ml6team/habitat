# Plugins are sandboxed code that people test and approve

Status: in force, 23 Dec 2026. Replaces ADR-017 and ADR-021.

## Context

Some behaviour cannot be a setting: a guard that remembers what the agent looked up, a tool composed of several others, a check on a reply. That takes code, and code written by a model is the most dangerous artefact the system produces.

## Decision

- **A plugin cannot change a verdict.** It returns decisions as data. The rollout validates them and makes any tool call itself, the environment records what reached the tools, and the [grader replays](../evidence/grading-by-replay.md) that record.
- **A closed set of kinds** (protocol 2): each has a typed manifest and the hooks it may use, around tool calls, before a model call and on a reply. State is explicit, passed in and out and recorded. Composite tools go through a broker that checks each call against an allow-list, schemas, policy and budgets.
- **It runs only in a [sandbox](../platform/sandboxing.md),** one worker per episode, never in the rollout, which holds keys. A full pool fails the episode as infrastructure.
- **Static checks run first:** allowed imports only, no `open`, `exec`, `eval` or private attributes. The same rules apply again inside the sandbox.
- **People write its tests.** Each plugin has a Gherkin suite in the constitution. The suite and the plugin run in separate processes, so a plugin cannot forge its own pass. No suite, no run.
- **Two clearances.** A passed suite allows a plugin into quarantined experiments. Outside them it needs the approval of a real person.
- **A coding agent can write plugins** in the older layer loops, from training evidence, without a shell. Its candidates climb a ladder: static checks, suite, sealed properties, replay against the parent, canaries, quarantined episodes.

## Consequences

- An episode with a plugin holds a sandbox worker for its whole length, which limits how many run at once.
- Protocol 1 plugins (two stateless hooks) keep their ids and still run.

## Not built

Plugins that call a model of their own. Plugins written from a [learning loop](../lab-agents/performance-agent.md) of the four agents.

## Alternatives rejected

- **Plugins inside the rollout with frozen inputs:** freezing stops an assignment, not an escape.
- **Approval by a passed suite:** a suite holds what people foresaw.
- **An external coding agent:** its own sandbox, network policy and record outside Habitat's.

Code: `packages/habitat-core/src/habitat_core/plugin_rules.py`, `plugin_kinds.py`, `broker.py`; `apps/rollout/src/habitat_rollout/shell/plugin_session.py`; `apps/sandbox`; `apps/control/src/habitat_control/shell/ladder.py`.
