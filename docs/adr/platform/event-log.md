# The event log is the truth, and Postgres holds it

Status: in force, 23 Dec 2026. Replaces ADR-002.

## Context

Replays, the pages, the gate and the learning agents all need one account of what happened. Learning agents also need to query it, which files do not allow.

## Decision

- **State is computed from the log and never stored beside it.** Events are append-only and hash-chained, from a closed list of types. A new version may add types and optional fields, never change old ones.
- **Control alone writes events.** Other apps send it results.
- **In the stack Postgres is the only store** for logs, episode archives, artefacts, reports and traces. There is no second copy on disk and no fallback.
- **One database per environment,** and one role per kind of reader or writer. The learning agents' role reads [views of learning cases](../evidence/partitions.md); the tracker may add memory; nobody may change an event.
- **Only `db-init` changes the schema.** Control refuses to start on a version it does not know.
- **An episode is one trace,** stored in the record beside the events. Traces are never the source of an event.
- **JSONL is the format for sharing.** An exported run replays without a database.

## Still files

The [job queue](jobs.md), job output, spending records, the collector's trace file and the grader's sealed results. Native commands and the demos keep runs in files too.

## Consequences

- An edited log is detected.
- A change to the schema needs a migration and a backup first.

## Alternatives rejected

- **Files with a database copy:** two sources of truth, and they drift.
- **A schema per environment, or row-level security:** one mistake shows the wrong rows.
- **Each app migrating the schema when it starts:** gives every app the right to alter tables.

Code: `packages/habitat-core/src/habitat_core/events.py`, `state.py`; `apps/control/src/habitat_control/shell/pg/`; `db/`.
