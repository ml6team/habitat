# ADR-014. An agent's configuration is one active artefact per layer; one gate and one machine-checked envelope serve every layer

Status: accepted, 8 Oct 2026. Amended by [ADR-020](020-the-information-rule.md) (16 Oct 2026): tool notes leave the harness profile for the context.

## Context

Phases 2 to 4 made the context an artefact with a registry, a gate and rollback (ADR-010, notes 020 to 024), and every piece around it named the context layer. Plan §5 gives each agent three improvable layers (context, harness, model) and each department an environment, and the first plan sketched the envelope as a file. Phase 5 adds the harness layer, Phase 6 the model layer, Phase 7 improver configurations; each would otherwise grow its own seed, gate, job API and rollback, and nothing would guarantee that a comparison of two harnesses holds the context fixed.

## Decision

- **Configuration.** An agent runs one active artefact per layer: a context, a harness profile, and (owned agents only, Phase 6) a model route. Control resolves them from the run's registry before every episode and records their ids on `EpisodeStarted`. The first time, each layer's seed (the harness's defaults; the rented route) is registered and promoted by the system with the reason "seed"; that is the only promotion without a gate on any layer.
- **One gate.** `habitat gate --layer L` compares a candidate of layer L with the active artefact of L; every other layer stays at the agent's active artefact in both arms. Validation runs in control, sealed evidence in the grader, which receives one configuration per arm. Decisions, promotions, declines and rollbacks carry the layer. The sealed-evaluation limit is per agent across layers.
- **The envelope is a constitution file,** `constitution/envelope.yaml`, typed and validated: per layer, what a candidate may change, the invariants its type cannot break, limits on changes, and whether its gate is `standard` or `strict`. The gate checks it before any episode; `habitat validate` checks the file. A `strict` layer never promotes without a person, even in autonomous mode.
- **The harness layer** is a typed profile (instruction placement, step and repeat limits, result clip, a closed catalogue of pure middlewares, tool notes, hidden tools, a verifier sub-agent, banking's retrieval variant), interpreted by the rollout. Its default is the rollout's behaviour before Phase 5, exactly. Its learner is GEPA's `optimize_anything` over the profile's JSON, evaluated through control's job API like the context learner.

## Consequences

- An agent's first episode in a run records two seed promotions (context and harness); an owned agent's rented route is seeded by the first model-layer operation (Phase 6), and every later episode records it.
- Every learner, every gate and every view reads one registry with one rule set; adding a layer means a new artefact type, its seed, its envelope section and its interpreter, not new machinery.
- The grader's sealed request grows a configuration per arm; the old two-context request keeps working.
- The envelope's step cap bounds changes, not the seed: an agent can keep the seed's 40 steps, but a learned profile cannot set more than 30.

## Alternatives rejected

- **A gate and registry per layer:** duplicated checks, and comparisons that change two layers at once by accident.
- **One configuration artefact bundling every layer:** rollback and lineage could no longer move or read one layer alone.
- **The envelope as code in the gate:** invisible to the person who owns it, and not checkable by `habitat validate`.

Details: design notes 040 to 043.
