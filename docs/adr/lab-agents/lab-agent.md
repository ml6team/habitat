# The lab agent chooses the next move, and may adopt a change

Status: in force, 23 Dec 2026.

## Context

Somebody has to decide what to try next, how much to measure and when to stop. In a lab that is the researcher. A rule can do it, but only in the order someone wrote down beforehand.

## Decision

- **Job:** propose one legal move at a time, with a reason. Its tools describe the state of the experiment and check a proposal; they do not act. [Control makes the move](../learning-harness/lab-moves.md).
- **It decides adoption** in experiments that switch on both the lab agent and the screen: `adopt`, `refuse` or, later, `revert`. Control records what its own rule would have done beside every decision.
- **It never decides what is true.** Control alone says a gain is [verified](../evidence/reading-a-change.md). A change adopted against the rule stays provisional for good, and only verified gains count in the rate the agent is judged by.
- **It follows a strategy:** a text with a part for each of the four agents. It may rewrite the strategy as the first move of an experiment run. The strategy may not touch the gate, the partitions, the budgets or the log.
- **It reads** learning cases, held-out figures and its own memory. It writes nothing.
- **When it fails,** control makes the next move of the fixed order. After three failures in an experiment run it is not asked again in that run.

## Consequences

- Strategies have versions, and can be compared by the rate of verified learning they produced.
- After a check that found harm, the agent may only keep or revert; with no valid answer control reverts, newest change first.

## Alternatives rejected

- **Only control's rule may adopt:** the first design. It adopted changes that a later check found harmful, and the agent could not learn about evidence it neither sized nor weighed.
- **Letting the agent read held-out cases before it decides:** it would then be choosing on the evidence that should judge the choice.
- **Calling a gain verified on a passed check alone:** a change picked because its reading looked good overstates its gain.

Code: `apps/learn/src/habitat_learn/core/lab_agent.py`, `strategy.py`; `apps/control/src/habitat_control/shell/lab_decisions.py`; the strategy in `examples/commerce-demo/constitution/harness/strategy.md`.
