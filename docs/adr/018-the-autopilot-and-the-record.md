# ADR-018. The autopilot decides when to improve from the log; the record is the log

Status: accepted, 8 Oct 2026 (Phase 9). Design notes 054 (cadences), 039 and 055 to 058 (what the record shows). Builds on ADR-010 (the gate), ADR-013 (resumable runs, the scheduler).

**Superseded in part by note 121 (15 Oct 2026):** the autopilot is removed (plan decision 20). The record half of this ADR stands: the log is the record.

## Context

Phases 2 to 8 built learners for every layer, a gate, and a scheduler that runs jobs. What is left is who decides when a layer improves, and how a run is shown and recorded afterwards. Both choices last: the first sets how much autonomy the system has, the second what a viewer may trust on screen.

## Decision

1. **When to improve is a pure function of the run's log,** `due(log, cadence, budgets)`. The cadence is a configuration value (an improver configuration of kind `scheduler` once recursion holds one), so the meta level may change it and the gate decides whether it may; the budgets come from the constitution and are never exceeded.
2. **Improvement runs as ordinary jobs.** The orchestrator submits what is due with its trigger; jobs pause, resume and survive restarts like every other job. Nothing promotes outside the gate: in supervised mode a gate job stops at the recommendation and waits for a person; strict gates always do.
3. **The record is the log.** Every view, still and video is a projection of the event log and the run's archives, served read-only; observability adds no write path. What the log does not hold (per-call latency, the gateway's per-call decisions, advisory judge scores) is named as absent and linked to where it lives (Langfuse), never estimated on screen.

## Consequences

- An autonomous town is reproducible: the same log and cadence give the same jobs, and a replay shows why each round started.
- Turning the autopilot off leaves every layer improvable by hand, through the same jobs.
- The record cannot show more than was recorded: deep links into traces need the episode id on the gateway's spans, which is the next change to the gateway's configuration.

## Alternatives rejected

- **A workflow engine with schedules:** a second source of truth for what ran and why (ADR-013).
- **Letting learners trigger themselves:** an improver would choose its own budget.
- **Copying traces into the run for the UI:** two stores for the same spans; Langfuse stays advisory (ADR-006).
