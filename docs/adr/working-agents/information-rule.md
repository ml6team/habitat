# The information rule: content is context, mechanism is harness, shared provision is environment

Status: in force, 23 Dec 2026. Replaces ADR-020.

## Context

Habitat attributes a gain to the layer that changed, so every change must belong to one layer. "Fetch the right information before the step" can be built as an instruction, as code or as a service, and all three layers would claim it.

## Decision

| Layer | What it is | Examples |
|---|---|---|
| **Context** | Content the agent carries | Instructions, policy digest, playbook items, exemplars, tool guides |
| **Harness** | The mechanism inside one agent's loop that selects, compresses, retrieves, checks or calls | How many playbook items an episode gets, built-in checks, the verifier, plugins |
| **Environment** | What the organisation provides to every role that needs it | Case record, handover notes, knowledge sources |

- **Text about a tool is context.** Old harness profiles that hold tool notes still load, so recorded runs keep their ids. No harness candidate may change them.
- **Anything delivered to more than one role is environment,** even when it reaches the agent as text.
- **A change to two layers is a combined change** and is credited to neither alone.

## Consequences

- A context change and a harness change can be combined without overwriting each other.
- Learning loops keep the boundary in their types but not yet in their labels: a change set that touches both layers is recorded under its diagnosis's layer.

## Alternatives rejected

- **Classifying by where the code runs:** the rollout runs context and harness alike.
- **Tool text in both layers:** two optimisers would write to the same place.

Code: `packages/habitat-core/src/habitat_core/envelope.py`, `context.py`, `harness.py`.
