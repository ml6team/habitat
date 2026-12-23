# People answer requests through one door, and the log says who was real

Status: in force, 23 Dec 2026.

## Context

Agents hand cases over, changes wait for approval, and some work should be sampled and reviewed. In a lab there is rarely somebody at the desk, so a model often plays that person. Its answers must never pass for a real person's.

## Decision

- **Requests to people are read from the log:** handed-over cases, sampled reviews, gate decisions, plugin and adapter approvals, alarms. Nothing raises them separately.
- **Every answer goes through one function,** from the command line, the page or a job, and is checked in one place.
- **The log records the kind of actor.** Some decisions accept only a real person: plugins, adapters, changes to the constitution and a new baseline. `constitution/people.yaml` says where a simulated person may answer.
- **A simulated person is a job,** following a script or a model with a persona. An answer that cannot be read is refused, never replaced by a default.
- **Anyone can take a seat:** `habitat play` lets a person be the customer or the agent in a terminal. `habitat town serve` offers the customer's seat over an API, for learning cases only, one visitor per department, with limits on length and pace.

## Consequences

- The share of work that needed a person can be measured with simulated people, and is reported as simulated.
- The page can answer requests only when control starts with a decisions token. The Compose stack does not pass one, so people there use the command line.
- No page offers the customer's seat today.

## Alternatives rejected

- **Requests raised by the simulation engine:** runs without a floor would have none.
- **Waiting for a person inside the job that asks:** holds a model slot while nobody is there.

Code: `packages/habitat-core/src/habitat_core/people.py`; `apps/control/src/habitat_control/shell/people.py`, `persons.py`, `live.py`; `core/seat.py`, `visits.py`.
