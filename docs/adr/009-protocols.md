# ADR-009. Protocols: OpenAPI between apps, MCP for tools, A2A between agents, OpenTelemetry for telemetry

Status: accepted, 7 Oct 2026.

## Context

Habitat must integrate users' systems, agents and evaluation platforms, and keep frameworks, languages, gateways and tools replaceable. The agentic stack has converged on four open standards; using each for one job keeps the durable assets portable.

## Decision

| Standard | Job in Habitat | Note |
|---|---|---|
| **OpenAPI/REST** | Between apps: control's API (jobs, events, artefacts), the env runtime's session API, the frontend. Every app publishes `/openapi.json`; TypeScript types are generated from it | Enterprise APIs enter as OpenAPI specs turned into MCP tools |
| **MCP** | Every tool call, through agentgateway, with CEL authorization per badge | Revision 2026-07-28 has a stateless core, so environment sessions are explicit ids, not MCP sessions |
| **A2A** | Handoffs, help requests and lesson exchange between agents with different badges, and remote bring-your-own agents. Each agent publishes an Agent Card | Sub-agents inside one harness stay in process; "agent as a tool" may use MCP |
| **OpenTelemetry** | Evaluation, monitoring and logging only | Never for communication between apps. GenAI conventions are in Development status: pin a version |

**Durable assets,** kept in portable formats: OpenAPI specs, MCP tool definitions, Agent Cards, OTel instrumentation, generated gateway policies, golden datasets in JSONL with JSON Schema, rubrics and judge definitions. Everything else is replaceable behind a port or a protocol.

## Consequences

- Contract tests per protocol: OpenAPI documents, MCP tool definitions, Agent Cards and the pinned OTel conventions.
- Some calls take a hop through the gateway that an in-process call would not; milliseconds against episodes of tens of seconds.

## Alternatives rejected

- **gRPC between apps:** better performance, but the frontend and users' tools speak HTTP and OpenAPI, and the volume does not need it.
- **Traces as an integration bus:** telemetry pipelines drop and sample by design.

Details: design notes 003, 005 and 009.
