# ADR-001. Apps, packages and trust zones

Status: accepted, 7 Oct 2026.

## Context

Habitat runs untrusted code (model-written environment components, bring-your-own harnesses, code candidates), a grader that must stay out of the agent's reach, and dependencies that cannot share one environment: tau2 pins LiteLLM below 1.82.7, while GEPA's `full` extra and the Google Cloud evaluation SDK need 1.83 or later. Rollouts must scale out; optimisation runs headless; the frontend is optional.

## Decision

A monorepo of independent apps around two pure shared packages.

- **Packages:** `habitat-core` (domain values, event schemas, folds, gate and statistics, town rules, gateway configuration generation; pydantic only) and `habitat-sdk` (extension protocols, manifest loading and schemas, typed clients).
- **Apps:** `control`, `env`, `sandbox`, `rollout`, `grader`, `learn`; later `envsearch`, `trainer`, `evalsync`; and `web`. Each is its own uv project, lockfile and image. No uv workspace.
- **Trust zones:**

| Zone | Apps | Rule |
|---|---|---|
| A, constitution | grader | Only reader of sealed ids and gold actions; computes verdicts itself |
| B, trusted orchestration | control, env, learn, envsearch, trainer, evalsync, Langfuse, collector | Trusted code only; generated code goes to zone C |
| C, untrusted execution | sandbox, rollout | gVisor; no keys; egress only to the gateway and their env session |
| D, edge | web | Public read models; visitor commands to control |

- Every app has a functional core and an imperative shell; import-linter keeps each `core` free of IO and apps free of each other's internals.
- Every project pins exactly with hashes and applies a seven-day upload cooldown (`exclude-newer`).

## Consequences

- More processes and lockfiles; mitigated by one `habitat up`, one CI matrix and tiny shared packages.
- The grader and the sandbox can be given separate identities, images and networks, which is what makes design principle 2 enforceable.
- Dependency conflicts are contained per app.

## Alternatives rejected

- **One Python project:** the LiteLLM conflict cannot resolve, and untrusted code would share a process with the grader.
- **A uv workspace:** forces one resolution.

Details: design note 000.
