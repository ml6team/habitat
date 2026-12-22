# ADR-010. The gate: paired evidence, sealed runs in the grader, a person promotes by default

Status: accepted, 8 Oct 2026.

## Context

Phase 2 lets learners propose new contexts for every agent. A candidate that scores better on the sets an optimiser searched is not yet better (design principle 5). The sealed set exists to decide, and must stay out of every optimiser's reach (design principle 2), including through what the gate says about it. People own what counts as better (design principle 1).

## Decision

- **The gate is a pure function in `habitat-core`**, `decide(policy, evidence, envelope)`, with its policy in the constitution (`gate.yaml`). The same function serves the CLI, experiments and tests.
- **Evidence is paired per task and repeated:** candidate and incumbent on the same tasks and seeds; a Student-t interval on the mean paired difference. Non-inferiority on the sealed set (lower bound above −margin) and a minimum gain on fresh validation runs; cost and behavioural guards beside them.
- **Sealed episodes run in the grader** (zone A), which alone holds the sealed token with the env runtime. The grader reads its run settings from its own constitution, keeps sealed archives in its own directory, and answers with aggregates only.
- **Supervised by default:** the gate recommends and a person promotes. The event log refuses a promotion that skips the gate, uses stale evidence, or is made by the system where a person was required.
- **A limit on sealed looks per agent and run,** because every aggregate answer leaks a little.

## Consequences

- The grader now calls the env runtime and the rollout worker: zone A gains network access to them (architecture §8). It still receives no agent code and runs no model itself.
- A gate decision costs `2 × repeats × sealed tasks` episodes plus validation; on local models that is hours per department. The `sample` setting makes development affordable and is always reported, and turns a would-be promotion into a hold.
- Sealed evaluation runs inside one HTTP request until the job queue exists (ADR-002).

## Alternatives rejected

- **The learner's validation scores as gate evidence:** the winner's curse.
- **Control running sealed episodes:** it would hold the sealed token and see sealed transcripts.
- **Autonomous promotion by default:** the demo's point is that people own the definition of better; autonomous mode exists for quarantined experiments.

Details: design note 021.
