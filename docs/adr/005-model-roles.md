# ADR-005. Model roles; backends as configuration

Status: accepted, 7 Oct 2026.

## Context

Agents, customer simulators, judges, reflection, environment designers and embeddings each need a model, and the right model differs by profile (a laptop, a workstation, the cloud) and changes as learners route work to owned models. If code names providers or models, every change is a code change and a contract no test can hold.

## Decision

- **Every model call names a role**, never a provider or a model: `agent.<agent>.<module>`, `customer.<department>`, `judge.<rubric>`, `reflect.<learner>`, `design.<learner>`, `embed.<use>`, `plan.<agent>`.
- **`models.yaml` maps roles to backends per profile**, most specific pattern first, with no fallback route. Roles become agentgateway virtual models.
- **Backends in v0 and v1:** Ollama (Local) and the Gemini Enterprise Agent Platform (Fast, Cloud). vLLM (Workstation), Foundry, Bedrock and others are added later as configuration only.
- **Who may change a role's route:** customer and judge roles only through the constitution (they change scores); agent, plan and embed routes by the harness learner within the envelope; reflect and design routes at the meta level.
- **No app imports a provider SDK.** tau2, DSPy and LiteLLM are clients pointed at the gateway. A contract test fails on any provider SDK import, and the offline suite runs against a fake OpenAI-compatible backend.

## Consequences

- Model choices and prices are verified at build time and live in configuration, not code.
- Cost per layer and per agent falls out of the per-role keys.

## Alternatives rejected

- **Model names in code with environment overrides:** routes would be scattered and untestable.
- **A default model for undeclared roles:** silent cost and silent behaviour changes.

Details: design note 003.
