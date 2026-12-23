# A gain is verified by a held-out test and a check of the processes

Status: in force, 23 Dec 2026.

## Context

Agents pass a case one day and fail it the next. A change that "won more than it lost" on a few cases is often no change at all, and a real gain in one department can break a process that crosses three.

## Decision

A change in a [learning loop](../learning-harness/lab-moves.md) is read in steps, cheapest first:

1. **Screen** (optional): the changed agent answers at recorded decision points, without playing a case. It shows what the change fixes and breaks.
2. **Trial:** a few whole cases it may learn from. No improvement there, no held-out reading.
3. **Held-out reading:** cases no learner has read, with and without the change, in pairs. Three tests: an exact sign test on the wins, a limit on extra time over the cases both arms passed, and a limit on losses in a pinned set of cases the agent reliably passed before.
4. **Check of the processes:** the whole organisation's processes, once at the end of an experiment run. It comes earlier when a loop's own readings show a warning sign.

**Verified** means both hold: control's test passes on the held-out reading, and a check covered the change without finding a broken visit. Control computes it and no agent can say it. Any other adopted gain is **provisional**.

- **Each task counts once** in the test when the lab agent may decide, however often it was replayed.
- **A visit that is too unreliable to read** is reported as such, and never as "unchanged".
- **Thresholds belong to the experiment's spec,** fixed before it starts.

## Consequences

- The rate of verified learning, verified gains per hour of work, is the figure the lab is judged by.
- With the case counts used so far, a held-out reading misses most moderate gains. A refusal means "not shown", not "no effect".

## Alternatives rejected

- **More wins than losses:** adopts changes without effect too often.
- **A check after every adoption:** took close to half of a loop's time.
- **Replays counted as separate cases:** six tasks played three times are six observations.

Code: `packages/habitat-core/src/habitat_core/scenarios.py`, `classes.py`, `harness_loop.py`; `apps/control/src/habitat_control/shell/lab_checks.py`, `lab_change_screen.py`.
