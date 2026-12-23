# The tracker agent writes the memory the others read

Status: in force, 23 Dec 2026.

## Context

Without memory each loop repeats the last one's mistakes. If every agent writes its own notes, wrong conclusions pile up beside right ones and nobody can tell which came first.

## Decision

- **Job:** after a result, a revert or the end of an experiment run, write down what was tried and how it ended.
- **One writer among the agents.** Of the four, only the tracker writes to the memory banks. Control adds its own entries: results, the strategy and the end of an experiment run.
- **Three banks per environment:** one about the agents under test, one of precedents, one for the lab agent.
- **Entries are never changed.** An edit is a new version, and the database roles allow no update.
- **Figures come from control.** The tracker cites them; it does not measure.
- **At most four entries at a time,** and an entry counts only when the memory server confirms it.

## Consequences

- Every line of memory has an author, a time and the record it came from.
- A failed tracker costs a lesson and not a result: control's own entry still holds the outcome.

## Alternatives rejected

- **A tracker that works out results by reading transcripts:** a second and weaker source for numbers control already has.
- **A run after every move:** most moves teach nothing new.

Code: `apps/learn/src/habitat_learn/core/tracker.py`; `apps/dataset/src/habitat_dataset/shell/memory.py`; `db/record/004_harness.sql`.
