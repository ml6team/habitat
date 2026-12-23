# Variants are training material, never the test

Status: in force, 23 Dec 2026. Replaces ADR-011.

## Context

Agents learn most from cases at the edge of what they can do. A model can write harder or stranger versions of a case. That code must not reach the state the grader reads, and a changed case must not count as evidence.

## Decision

- **A variant belongs to one learning case.** It has setup calls (data), rules that block an action or change what the agent sees (code), and settings for the customer (data). Validation, held-out and sealed cases always run on the unchanged environment.
- **Rules run only in the [sandbox](../platform/sandboxing.md),** on a copy of the state, and return a decision. A rule that changes its copy is ignored and switched off for that session.
- **The grader proves a variant solvable** by playing the correct solution through it, before any agent tries.
- **EnvHarness's designer writes variants;** it is used as a library, apart from the other apps. TreeQuest is installed as another way to search, and no current spec selects it.
- **A person adopts a set of variants.** The system may do so only inside an experiment.

## Consequences

- Variants are used by the older layer experiments. The [four agents' loop](../learning-harness/lab-moves.md) does not offer them.
- A setup can only reach states that the department's own tools allow, so every start state can be replayed.

## Alternatives rejected

- **EnvHarness's own way of running rules:** in the same process as the verifier, with the live state.
- **Protecting the state by freezing objects:** stops an assignment, not an escape.
- **Adopting whatever scores as most learnable:** learnability guides the search. It does not show that agents got better.

Code: `packages/habitat-core/src/habitat_core/environment.py`; `apps/envsearch`; `apps/env/src/habitat_env/shell/runtime.py`; `apps/grader/src/habitat_grader/shell/variants.py`.
