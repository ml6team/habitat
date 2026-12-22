# Architecture decision records

Short records of lasting choices. Each states the context, the decision, its consequences and the alternatives rejected. A record is never edited to reverse a decision: a new record supersedes it.

| ADR | Decision | Status |
|---|---|---|
| [001](001-apps-packages-trust-zones.md) | Apps, packages and trust zones | Accepted |
| [002](002-event-store-and-replay.md) | Event store and job queue on Postgres; artefact store behind a port; JSONL for replay | Accepted |
| [003](003-grading-by-replay.md) | Grading by replay from gateway-recorded calls; the tamper alarm | Accepted; gate basis adopted 8 Oct 2026 (per task, without the judge) |
| [004](004-agentgateway.md) | agentgateway as the single gateway; configuration and virtual keys generated per workspace | Accepted |
| [005](005-model-roles.md) | Model roles; backends as configuration | Accepted |
| [006](006-evaluation-component.md) | Evaluation component: τ evaluator as gate grader, self-hosted Langfuse as advisory | Accepted |
| [007](007-sandboxing.md) | Sandboxing per tier, gVisor everywhere | Accepted |
| [008](008-licence.md) | MIT licence; third-party notices | Accepted |
| [009](009-protocols.md) | OpenAPI between apps, MCP for tools, A2A between agents, OpenTelemetry for telemetry | Accepted |
| [010](010-the-gate.md) | The gate: paired evidence, sealed runs in the grader, a person promotes by default | Accepted |
| [011](011-environment-variants.md) | Environment variants: EnvHarness components behind the sandbox, verdicts on the unwrapped environment, adopted by a person | Accepted |
| [012](012-the-office-floor.md) | The office floor: a pure discrete-event engine in its own runs, outcomes from three executors, one narrow write path for visitors | Accepted |
| [013](013-resumable-runs-and-the-scheduler.md) | Runs resume from their own log; the scheduler is an event-sourced job queue | Accepted |
| [014](014-configuration-per-layer-and-one-gate.md) | An agent's configuration is one active artefact per layer; one gate and one machine-checked envelope serve every layer | Accepted |
| [015](015-the-model-layer.md) | The model layer: triage as a verified classification, an owned LoRA specialist served natively, a strict gate | Accepted |
| [017](017-code-level-self-modification.md) | Code-level self-modification: plugins as sandboxed pure hooks, judged by the constitution's suite in another process, approved by a person | Accepted; protocol and proposer superseded by ADR-021 |
| [016](016-improvers-on-the-registry-and-the-meta-level.md) | Improvers are configured by artefacts on the registry's improver layer; a meta-improver searches them in quarantined runs, a gate on fresh seeds promotes them | Accepted |
| [018](018-the-autopilot-and-the-record.md) | The autopilot decides when to improve from the log; the record is the log | Accepted; the autopilot removed by note 121 |
| [019](019-claims-come-only-from-the-comparison.md) | Claims come only from the layer comparison; decisions come from the loop | Accepted, 15 Oct 2026 |
| [020](020-the-information-rule.md) | The information rule: content is context, the mechanism inside one agent's loop is harness, what the organisation provides to every role is environment; tool notes move to the context | Accepted, 16 Oct 2026 |
| [021](021-plugin-protocol-v2-and-the-workshop.md) | Plugin protocol v2 and the workshop: kinds with manifests, explicit state, composite tools through a broker, one warm sandbox per episode, a coding agent behind GEPA's seam; supersedes ADR-017's protocol and proposer | Accepted, 16 Oct 2026 |
| [022](022-the-environment-is-the-organisation.md) | The environment layer is the organisation (one typed document with owners per section and a strict gate); variants are the curriculum, a training aid | Proposed, 21 Oct 2026 |
| [023](023-a-community-project.md) | A community project, not a product: open source, work in progress, not supported by ML6 | Accepted, 22 Dec 2026 |

Records and code cite design notes by number (`note 159`). The notes are working documents and are not published; [`CONTRIBUTING.md`](../../CONTRIBUTING.md) explains the numbers.
