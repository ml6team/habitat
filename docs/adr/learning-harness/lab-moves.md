# The lab agent proposes a move; control checks it, makes it and records it

Status: in force, 23 Dec 2026. Replaces ADR-018's autopilot.

## Context

A learning loop is a sequence of choices: diagnose again or try a fix, measure more or stop. A fixed order wastes time on steps that cannot pay off. An agent that acts on its own could skip a check or spend without limit.

## Decision

- **A loop is one attempt at one diagnosis of one agent.** Loops are chained: each starts from the configuration the last one left.
- **The lab agent proposes one move at a time;** control checks that it is legal, makes it, and records it with its reason, time and tokens. The moves are `observe`, `diagnose`, `review`, `plan`, `implement`, `screen`, `trial`, `run_loop`, `adopt`, `refuse`, `revert`, `check`, `keep`, `continue_plan`, `revise_strategy`, `end_experiment_run` and `stop`.
- **Control keeps for itself:** the draw of held-out cases, the partitions, the counts, the rule's own verdict, the check at the end, the word "verified", the ceilings and the log. Indexing and tracking are its moves alone.
- **A failure never stalls a loop.** After an illegal move or a failed answer, control makes the next move of a fixed order. Without a lab agent in the spec, control follows that order throughout.
- **A loop ends** when a change is adopted, refused or reverted, when the agent stops, or at a ceiling. A change that was measured but not decided is decided by control's rule.
- **An experiment run is several loops.** At its end control [checks the processes](../evidence/reading-a-change.md) and reports. The next run starts from what was adopted, and may begin by rewriting the lab agent's strategy.
- **A person starts every experiment.** Nothing in the system decides by itself that it is time to learn.

## Consequences

- A paused loop resumes between moves, from its log.
- The record shows who chose each step and why, so strategies can be compared.

## Alternatives rejected

- **An autopilot that starts rounds from the log:** built, then removed. Rounds outside an experiment had no budget, no baseline and no record that a comparison could use.
- **A lab agent that makes its own moves:** a crash could land inside a move, and its limits would rest on its own good behaviour.

Older specs run other loops: one step per layer for one agent, or fixed layer schedules. They stay reachable so recorded experiments can be replayed, and new experiments do not use them.

Code: `apps/control/src/habitat_control/shell/lab_moves.py`, `lab_harness.py`, `lab_decisions.py`; `packages/habitat-core/src/habitat_core/harness_loop.py`.
