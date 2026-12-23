# The diagnostic agent returns failures as queries, with a cause

Status: in force, 23 Dec 2026.

## Context

A fix for one failed case rarely helps another. What carries over is a class of failure: many cases that go wrong for one reason. A class described in prose cannot be counted, and a list of cases says nothing about cases not on it.

## Decision

- **Job:** compare failed cases with passing ones and return diagnoses. Each names a class of failure in the organisation's words, its cause, the layer to change and what would prove it wrong.
- **A class is a query.** It selects the cases the class covers. Control runs the same query on held-out work and returns only the count, so the agent learns how common a class is without seeing those cases.
- **A review is a separate run.** It reads one diagnosis with fresh eyes and answers supported, not supported or duplicate.
- **It reads** learning cases, held-out figures and the memory banks, with read-only SQL and code. It writes nothing.
- **An incomplete diagnosis is refused:** a missing field, or a query that does not run.

## Consequences

- A diagnosis works on other data with the same shape, because it holds no case numbers.
- It may name any layer. The loop acts on context and harness diagnoses; one that points at the model, the organisation, the process or the tools is recorded for a person and [not tried](performance-agent.md).

## Alternatives rejected

- **A list of failed tasks as the class:** produced patches for those tasks.
- **Trying more replays of one failed task:** measures how repeatable a failure is, not whether a fix generalises.

Code: `apps/learn/src/habitat_learn/core/diagnose.py`, `review.py`; `apps/dataset`.
