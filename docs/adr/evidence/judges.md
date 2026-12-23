# Model judges and customer ratings advise; they never decide

Status: in force, 23 Dec 2026. Replaces ADR-006.

## Context

Some things about good work cannot be replayed: tone, clarity, whether a customer would come back. A model can score them. It can also be flattered, and it drifts.

## Decision

- **A judge can hold a promotion, never make one.** Even that needs calibration first: enough agreement with people's own reviews. The thresholds are in `constitution/gate.yaml`.
- **Rubrics and judge prompts belong to people,** as versioned files in the constitution. Judges are off by default and in every learning experiment.
- **A simulated customer rates a finished visit** through a separate route of the grader. The rating is recorded and moves no verdict.
- **No evaluation platform is part of the stack.** Langfuse can be connected from outside, to run the judges or to receive traces. `apps/evalsync` is its adapter.
- **Sealed cases are never sent out.** The grader judges those itself.

## Consequences

- With judges off, quality beyond the task's own checks is not measured in current experiments.

## Alternatives rejected

- **A judge in the reward:** agents learn to please the judge.
- **Langfuse inside the stack:** the first design. It took about 3.3 GiB of memory and nothing depended on it.
- **Asking the customer during the visit:** the question would change the visit.

Code: `apps/grader/src/habitat_grader/shell/judging.py`, `survey.py`; `apps/evalsync`; `constitution/judges/`.
