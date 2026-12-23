# The evidence is four records that must not be mixed

Status: in force for experiments that set `harness.evidence`, 23 Dec 2026.

## Context

An experiment replays the same failing cases many times. Counted naively, the failure being worked on becomes the most common one in the record, and a problem that was fixed two loops ago still looks alive.

## Decision

| Record | Question it answers | Rule |
|---|---|---|
| **Source snapshot** | How often does this happen in the work that arrived? | Frozen at the start. No replay adds to it |
| **Current observations** | Does it still happen with today's configuration? | Plays of an older configuration are stale |
| **Experiment history** | How reproducible is it? | Every play by the lab. Says nothing about how common |
| **Evaluation register** | How often was this held-out case used? | Kept by control. No uses means fresh |

- **A plan continues only while its symptom still reproduces** in the current observations.
- **One claim is registered per experiment run** and confirmed once, on fresh cases: the configuration in effect against the one the run started from. This needs `harness.confirm`.
- **Demand counts pieces of work; tests count independent groups.** A replay is neither.

## Consequences

- The confirmation is the only result of a learning experiment that was not also used to steer it.
- Fresh cases run out. When too few are left there is no confirmation, and the report says so.

## Alternatives rejected

- **Deleting replays from the record:** loses what they do show.
- **Confirming every loop:** the pool of fresh cases is too small.
- **A stricter threshold inside the loop:** the cases would still have been used to choose.

Code: `apps/control/src/habitat_control/shell/lab_evidence.py`, `lab_confirm.py`; `packages/habitat-core/src/habitat_core/confirmation.py`, `harness_loop.py`.
