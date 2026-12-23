# The grader replays the work and trusts nobody's account of it

Status: in force, 23 Dec 2026. Replaces ADR-003.

## Context

The environment runs next to code written by models, and agents describe their own work generously. If a verdict rests on either account, a bug or a clever change can turn a failure into a pass.

## Decision

- **The grader computes every verdict itself.** It replays the recorded tool calls on a fresh database, replays the correct solution on another, and compares the end states.
- **Two witnesses must agree:** the environment's own log of calls, and the tool calls the [gateway](../platform/gateway.md) recorded. The environment's final state must match the replayed one.
- **A disagreement is a tamper alarm, not a verdict.** Causes: a different starting state, a broken hash chain, gateway spans that differ or are missing, a replayed call that answers differently, a different end state.
- **More than the database counts.** Each task sets its own checks, as in τ-bench: actions, state, and whether the customer was told what they had to be told. Habitat adds two: ending too early, and handing a case to a person when the task needed no such handover.
- **No model judges success.** Checks that need a model's opinion are recorded and never decide.
- **A journey across departments is several graded episodes.** It passes when every visit passes.

## Consequences

- The grader needs its own copy of the environment's code and data.
- Learners get the failed checks and, on cases they may learn from, the difference from the correct end state. They see expected values there; on held-out and sealed cases they do not.
- A tamper alarm is left out of the [promotion gate's](promotion-gate.md) evidence and counts as a failure in experiments, so tampering never pays.
- Episodes played without the gateway have one witness for their calls, and the verdict says so.

## Alternatives rejected

- **Trusting the environment's verdict:** it is the component under attack.
- **Grading the transcript:** what an agent says it did is not evidence.
- **Comparing the database alone:** cannot grade tasks whose point is what the customer was told, or which tool was used.

Code: `apps/grader/src/habitat_grader/core/grading.py`, `verdict.py`, `shell/replay.py`, `traces.py`; settings in `constitution/grading.yaml`.
