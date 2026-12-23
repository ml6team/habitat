# Optimisers are tools for comparisons; improving the improvers is dormant

Status: in force, 23 Dec 2026. Replaces ADR-016.

## Context

Habitat began with one optimiser per layer, built on GEPA, and a level above that optimised the optimisers. The [four agents](four-agents.md) now do the learning in a loop. The optimisers are still the fairest way to give each layer the same budget in a comparison.

## Decision

- **GEPA searches instructions and harness settings** in the [layer comparison](../evidence/claims.md) and the configuration frontier, each under a fixed budget.
- **In a learning loop** the performance agent may call a faster learner that proposes one change from the failures it is given. It is not a GEPA search.
- **An optimiser's settings are an artefact** on the registry's `improver` layer, promoted through a gate on fresh seeds and capped by the constitution's `budgets.yaml`. An optimiser cannot raise its own budget.
- **The meta-improver is kept and not used.** No command starts it: it runs only when a person proposes a new configuration for it and gates that.

## Consequences

- Learning steps and comparisons run on fixed optimiser settings, so a promoted improver configuration changes little today.
- Whether improving the improvers pays is an open question that nothing in the current experiments tests.

## Alternatives rejected

- **A separate subsystem for recursion:** two sets of promotion rules, where the upper level could promote what the lower would refuse.
- **Scoring an optimiser by its own best candidate:** the winner of a search looks better than it is.

Code: `apps/learn/src/habitat_learn/shell/gepa_round.py`, `harness_round.py`, `benches.py`; `apps/control/src/habitat_control/shell/meta_gate.py`, `cfrontier.py`.
