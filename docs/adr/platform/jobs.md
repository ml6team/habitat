# Long work runs as jobs that resume from their own log

Status: in force, 23 Dec 2026. Replaces ADR-013.

## Context

An experiment takes hours or days. Models go away, machines restart and laptops close.

## Decision

- **A run's log is its checkpoint.** A restarted job reads the log and continues after the last recorded step. A simulated day is replayed and compared event by event; if the replay disagrees, it refuses to resume and names the difference.
- **An error is not a verdict.** A failed connection is retried, and never recorded as a failed case.
- **A job can stop in three ways besides success and failure:**

| Exit code | Meaning | Next |
|---|---|---|
| 75 | Paused, or interrupted | Resumes when asked, or after a delay |
| 76 | Held for a person | A person reads the log and resumes it |
| 77 | Its models stayed away | Waits without using up an attempt. Probed after 30 seconds, then less often, up to every 10 minutes, until its deadline |

- **The queue is a hash-chained file with a lock,** folded into the jobs' state like any log. One orchestrator, inside control, starts each job as a separate process.
- **A job claims model slots,** counted per backend, and only one job may write to a run.

## Consequences

- An episode cut off halfway is played again.
- Code changed between a crash and a restart can make a simulated day impossible to resume. The replay says so.
- One queue serves one machine.

## Not built

A queue in Postgres for several machines. The interface and tables exist, unused.

## Alternatives rejected

- **Snapshots of the state:** a second truth that can disagree with the log.
- **A workflow engine:** another service and another store, for tens of jobs.
- **Waiting for models inside the job:** a stuck process looks like a busy one.

Code: `packages/habitat-core/src/habitat_core/jobs.py`; `apps/control/src/habitat_control/shell/orchestrator.py`, `jobstore.py`, `model_probe.py`.
