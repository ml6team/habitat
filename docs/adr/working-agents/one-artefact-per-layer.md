# An agent runs one active artefact per layer

Status: in force, 23 Dec 2026. Replaces ADR-014.

## Context

To say what a change did, everything else must stay the same. That needs an exact answer to "what was this agent running?", for every case it ever worked.

## Decision

- **A configuration is one context and one harness profile,** each an artefact named by the hash of its content, plus the [model option](models-not-trained.md) in use. Their ids are recorded with every episode.
- **One registry per run** holds what is active, promoted, declined and rolled back. It is folded from the event log. Each layer starts from a seed: the behaviour with nothing learned.
- **A harness profile is data, not code:** where instructions go, step and repeat limits, clipping of results, a closed list of built-in checks, hidden tools, a verifier, and [plugins](plugins.md) by id. The rollout interprets it.
- **The envelope says what a candidate may change.** `constitution/envelope.yaml` lists it per layer, and people own the file.

## Consequences

- Rolling back one layer leaves the others alone.
- The [promotion gate](../evidence/promotion-gate.md) checks the whole envelope before it plays an episode. In a learning loop only the harness settings are checked against it; context changes are checked for ownership and form.

## Alternatives rejected

- **One artefact for the whole configuration:** no layer could be rolled back or traced alone.
- **A registry per layer:** two layers could change at once without anyone noticing.

Code: `packages/habitat-core/src/habitat_core/registry.py`, `harness.py`, `context.py`, `envelope.py`.
