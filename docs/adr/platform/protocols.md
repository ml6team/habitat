# One open standard per job

Status: in force, 23 Dec 2026. Replaces ADR-009.

## Context

Users bring their own tools, models and monitoring. A private protocol for any of these would have to be rebuilt for each user.

## Decision

| Standard | Job |
|---|---|
| **OpenAPI** | Between apps, and to the web app. The page's types are generated from control's document |
| **MCP** | Every tool: departments' tools, and the learning agents' access to the record |
| **OpenTelemetry** | Traces of model and tool calls |

- **Traces are for reading, not for control.** The one place where telemetry reaches an app is the collector delivering spans to control for the record. No app waits for it.
- **No monitoring platform is part of the stack.** Configurations to send traces to Langfuse, MLflow, LangSmith, Cloud Trace or Azure Monitor sit in `collector/pipelines/`, switched off. Sealed traces are filtered out first.
- **Agents hand cases over with a tool of Habitat's own.** The agent-to-agent protocol (A2A) was planned and never needed.

## Alternatives rejected

- **gRPC between apps:** faster, and no help to users' tools or a browser.
- **Traces as the channel between apps:** tracing pipelines drop data by design.

Code: `apps/control/src/habitat_control/api.py`; `web/scripts/gen-api.ts`; `collector/`.
