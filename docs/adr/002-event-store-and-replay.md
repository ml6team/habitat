# ADR-002. Event store and job queue on Postgres; artefact store behind a port; JSONL for replay

Status: accepted, 7 Oct 2026.

## Context

Replay, the dashboard, the gate and the audit trail need one account of what happened (design principle 3). Workers on several machines claim jobs and append events. Replay must work from a clean clone with no database.

## Decision

- **The event log is the source of truth.** State is a pure fold over it. Envelopes are hash-chained (SHA-256 over canonical JSON), append-only, with a closed union of event types.
- **Control is the single writer.** Other apps append events, claim jobs and upload artefacts through control's REST API.
- **Postgres everywhere** (local compose, workstation, Cloud SQL): JSONB envelopes, `SELECT ... FOR UPDATE SKIP LOCKED` for the job queue, `LISTEN/NOTIFY` for live updates. Postgres sits behind `EventStore` and `JobQueue` ports.
- **Artefacts are content-addressed** (`sha256:` of kind, level and content) behind an `ArtefactStore` port: filesystem locally, MinIO or filesystem on a workstation, Cloud Storage in the cloud.
- **JSONL is the portable format** for exported logs, sample runs and golden datasets. `habitat replay` folds a JSONL file with the same pure functions and needs no database.

## Consequences

- A database container even in development; Langfuse needs Postgres anyway, but control gets its own instance and role.
- An edited log is detectable, and replay is deterministic by construction.
- The frontend folds the same envelopes in TypeScript; a golden test keeps both folds equal.

## Alternatives rejected

- **SQLite locally, Postgres in the cloud:** two dialects for the queue and notifications, and tests that pass locally but not in the cloud.
- **A message broker for jobs:** another service to run; Postgres's `SKIP LOCKED` is enough at this scale.

Details: design notes 001 and 005.
