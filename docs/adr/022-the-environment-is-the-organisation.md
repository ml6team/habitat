# ADR-022: The environment layer is the organisation; variants are the curriculum

Status: proposed, 21 Oct 2026 (design note 110; research 04 §9 and §12, priority 1).

## Context

Habitat's fourth layer was called the environment. What it changed were training situations: setup calls, sandboxed rules, customer patience, later a customer's style. A round searched for such variants and then trained instructions on them. The resulting gain was an agent improvement learnt on a curriculum; the operating design under evaluation never changed. Research 04 separates the two: the operating environment (information services and the process: roles, dependencies, resources, responsibilities) and the training environment (situations used to teach or test behaviour). Its first priority is to keep both, with distinct artefacts, objectives and reports.

## Decision

- **The environment layer is the organisation:** one typed document (note 110) of objectives, roles, steps, controls, capacity and invariants. A promoted organisation changes how evaluation runs. People own its objectives, invariants, controls and capacity; the optimiser may propose roles and steps, through a strict gate.
- **Variants are the curriculum:** a training aid any learner may use on request, with its exposure reported (note 102). It is never a layer and never claims an environment effect.
- **Claims about the organisation** come from the comparison (ADR-019) with two estimands per change: the direct effect with agents unchanged, and the adapted effect after each arm gets the same adaptation budget.

## Consequences

- The lab's `environment` arm is curriculum-assisted context tuning; it is renamed when the organisation arm exists (note 113), so registered experiments keep their names until then.
- The baseline's configuration digests the organisation document (note 119), so a new organisation is a new baseline version a person adopts.
- Notes 111 (several roles and units on one journey), 112 (process simulation) and 113 (diagnosis and the designer) build on the document.
