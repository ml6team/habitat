# ADR-006. Evaluation component: τ's evaluator as gate grader; self-hosted Langfuse as advisory evaluation

Status: accepted, 7 Oct 2026. Pins and judge set-up settled by spike 01 (below).

## Context

People own the definition of better (design principle 1). Programmatic checks decide; LLM judges and external platforms help explain, rank and calibrate. Users bring their own evaluation suites. Traces should flow to whichever platform a team already uses.

## Decision

- **Two kinds of evaluation:**

| | Gate graders (`apps/grader`, zone A) | Advisory evaluation (Langfuse, zone B) |
|---|---|---|
| Runs | τ's evaluator with the DB-only reward; user programmatic graders declared in the constitution | Habitat's rubric judges as LLM-as-a-judge evaluators; human labels in annotation queues; external platforms over the same traces |
| Can promote | Yes | No. A judge moves to the gate only through a human constitution change after calibration against human labels |

- **Self-hosted Langfuse** (MIT core) receives OpenTelemetry traces through the collector, runs rubric judges through `judge.*` roles on agentgateway, and holds annotation queues. `apps/evalsync` syncs rubric definitions out and scores back as events.
- **Telemetry is OpenTelemetry**, piped by the collector to Langfuse and the local trace store in v0; Cloud Trace (for the Gemini Enterprise Agent Platform evaluation service), MLflow, LangSmith and Azure Monitor pipelines are switched on per workspace in `telemetry.yaml`.
- **Habitat builds** rubrics and judge prompts as versioned artefacts, judge calibration, and `evalsync`. It does not build trace storage, judge execution, annotation UI or dataset management.

## Settled by spike 01

A spike (7 Oct 2026) ran Langfuse against the pinned gateway and collector.
- **Pins:**
  - Langfuse 4.48.0: `langfuse/langfuse:4.48.0@sha256:8c1b80ed7735be587974d603af0f6e0247b33d3b56c7d5ab9d2337aec313efa0` and `langfuse/langfuse-worker:4.48.0@sha256:9349b003a453326b3d2e2033eb94fe5ca9ee12ee237779c10984b9d3dfe0f8ed`.
  - OpenTelemetry Collector contrib 0.162.0: `@sha256:39923a8e431bd1f57be82411999d389fcfe40857492e4365456d97a4c1f74be6`.
  - ClickHouse, Postgres, Redis and MinIO are pinned by digest in `langfuse/compose.yaml`.
- **Headless:** the `LANGFUSE_INIT_*` variables create the organisation, project, keys and first user. Judges are defined through the public API alone (LLM connection, evaluator, evaluation rule), so rubrics stay workspace files that `evalsync` pushes.
- **v4 is events-only:** read `/api/public/v2/observations` and `/api/public/v3/scores`. The v1 trace and score endpoints are unavailable.
- **Judges never score judge traffic:**
  - Judge calls go through agentgateway and come back as generations; a rule on all generations scored the judge's own calls, then scored those scores' calls.
  - Every evaluation rule therefore filters on metadata `attributes.habitat.role` starting with `agent.`.
- **Licence:** evaluators, annotation queues and experiments are in Langfuse's MIT core; the `ee/` directories hold SSO, audit logs, retention, billing and the admin API.
- **Footprint:** about 2.4 GiB of memory, which confirms the separate `observability` profile.

## Consequences

- Langfuse's footprint (Postgres, ClickHouse, Redis, object storage) is the largest idle cost; it runs in an optional compose profile.
- Swapping Langfuse for Opik or MLflow costs one adapter, because traces are OTel and rubrics live in the workspace.

## Alternatives rejected

- **An LLM judge in the reward:** the experiment for design principle 1 tests exactly that, as the arm that is expected to drift.
- **Arize Phoenix:** Elastic License 2.0, not open source.

Details: design notes 007 and 009.
