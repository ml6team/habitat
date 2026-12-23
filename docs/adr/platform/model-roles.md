# Code names a role; configuration names the model

Status: in force, 23 Dec 2026. Replaces ADR-005.

## Context

An agent, a simulated customer, a judge and a learner each need a model. The right one differs between a laptop, a workstation and the cloud.

## Decision

- **Every model call names a role,** such as `agent.<agent>.<module>`, `customer.<department>`, `judge.<rubric>`, `reflect.<learner>` or `read.<agent>`. Code never names a model or a provider, and no app imports a provider's library.
- **`models.yaml` maps roles to backends** per profile. A role without a route is an error; there is no default.
- **Backends:** Ollama, llama-server, vLLM, Google Cloud, Anthropic, and a local coding assistant for the lab runner.
- **The model that runs the lab is chosen per experiment,** apart from the models under test.
- **Spending is counted from the gateway's usage records** and not from what an app reports.

## Consequences

- Costs can be read per agent and per role.
- Changing the customer's or a judge's model changes the scores. It makes a new [baseline](../evidence/claims.md), and people decide it.

## Alternatives rejected

- **A default model for unknown roles:** quiet costs and quiet changes in behaviour.
- **A profile for every lab runner model:** multiplies the profiles by a choice that has nothing to do with them.

Code: `packages/habitat-core/src/habitat_core/roles.py`, `workspace.py`; `examples/commerce-demo/models.yaml`.
