# Experiments adopt in quarantine; a person takes a result out

Status: in force, 23 Dec 2026. Replaces ADR-010.

## Context

A learning loop must be free to adopt a change, try the next one on top of it and undo both. The configuration everybody else relies on must not move because a loop had a good night.

## Decision

There are two paths, and a loop never uses the second.

| | Inside an experiment | Into the workspace |
|---|---|---|
| Decided by | The lab agent or control's rule | A person |
| Evidence | The [loop's own readings](reading-a-change.md) | The gate's, or a completed experiment |
| In effect | For the rest of that experiment | For everything after it |
| How | A result in the experiment's log | `habitat gate`, or `habitat baseline adopt --reason incorporate` |

**The gate** compares a candidate context or harness profile with the active one:

- It is a pure function of policy, evidence and envelope. The policy is `constitution/gate.yaml`.
- Evidence is paired by task and repeated: no worse on sealed cases, better on fresh validation runs, with guards on tokens, time and unwarranted handovers per resolved case.
- **Sealed episodes run in the grader's zone,** which returns totals only. Each agent gets a limited number of looks per run, because every answer leaks a little.
- **The gate recommends and a person promotes.** The log refuses a promotion that skips the gate, rests on old evidence or was made by the system where a person was required.

**Incorporating an experiment** makes its end configuration a new version of the baseline. Only a real person can do that. A simulated person may answer the gate where `constitution/people.yaml` allows it, and the log marks who it was.

## Consequences

- Nothing an experiment does changes what the next, unrelated experiment starts from.
- A gate decision is expensive: every sealed case, several times, with and without the change.

## Alternatives rejected

- **Automatic incorporation:** a new baseline changes what every later experiment is compared with.
- **The learner's own scores as evidence:** the winner of a search looks better than it is.
- **Sealed episodes run by control:** it would hold the sealed cases.

Code: `packages/habitat-core/src/habitat_core/gate.py`, `state.py`; `apps/control/src/habitat_control/shell/gate.py`, `adoptions.py`, `baseline_cli.py`; `apps/grader/src/habitat_grader/shell/sealed.py`.
