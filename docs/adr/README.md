# How Habitat works, and why

The parts first, then the decisions behind them by domain. Each record describes the decision **in force today**: the problem, the choice, what follows from it, what was rejected and where the code is. A part that is not built says so.

When a decision changes, its record is rewritten in place and gets a new date. Git keeps the earlier text.

## The parts

```
            people ── own ──► constitution (grading, splits, gate, budgets)
                                   │
  web app ◄── control ◄────────────┤
             event log,            │
             jobs, gate            ▼
               │   │            grader ── replays every episode
      episodes │   │ rounds
               ▼   ▼
          rollout  learn ── four learning agents
     agents at work   │
               │      │
               ▼      ▼
             gateway (keys, grants, budgets, spans) ──► models
               │
               ▼
              env ── tools, databases, customers ──► sandbox (gVisor)
```

| Part | What it does | Trust |
|---|---|---|
| `apps/control` | Runs jobs, writes the event log, applies the gate, serves the web app | Trusted |
| `apps/rollout` | Runs the agents at work | Untrusted: no provider keys, models and tools only through the gateway |
| `apps/env` | Holds each case's session: the tools, the database and the simulated customer | Trusted |
| `apps/grader` | Replays recorded tool calls and compares the end state; holds the sealed results | Owned by people; no learner reaches it |
| `apps/learn` | Runs the learning agents and optimisers | Trusted, but reads no held-out or sealed case |
| `apps/dataset` | Serves the record to the learning agents as MCP tools, and loads exported traces | Reads only, except for memory and adapters |
| `apps/sandbox` | Runs generated code: plugins, rules, adapters, the learning agents' queries | No network, no keys |
| Gateway ([agentgateway](https://agentgateway.dev)) | The way to every model and tool | Enforces keys, grants and budgets |
| Postgres | The event log, episodes, artefacts, traces and memory | Trusted |

`packages/habitat-core` holds the rules (events, the gate, experiments) as pure functions; the apps do the input and output around it. `apps/envsearch` and the two `evalsync` apps are helpers with dependencies of their own. `apps/stub` answers in place of a model in tests and in the demo.

`compose.yaml` runs the whole stack on one machine. Models run beside it (Ollama, llama-server), on a workstation (vLLM) or in the cloud.

**One case.** Control opens a session in the environment and asks rollout to play it. The agent talks to the simulated customer and calls tools; the gateway records every call. The grader replays the calls on a fresh database and compares the result with the correct one. Control writes the verdict to the log.

**One learning loop.** The diagnostic agent finds a class of failure. The performance agent plans a fix and writes a change set for one agent. Control plays a trial, then held-out cases with and without the change. The change is adopted or refused, with the reason on record. Control says whether a gain is verified, and the tracker agent writes down what to remember.

## The learning harness

| Record | Decision |
|---|---|
| [Four agents](learning-harness/four-agents.md) | Four agents query the record; control does everything countable |
| [Lab moves](learning-harness/lab-moves.md) | The lab agent proposes a move; control checks it, makes it and records it |
| [Learners](learning-harness/learners.md) | Optimisers are tools for comparisons; improving the improvers is dormant |

## The lab agents

| Record | Decision |
|---|---|
| [Lab agent](lab-agents/lab-agent.md) | Chooses the next move, and may adopt a change |
| [Diagnostic agent](lab-agents/diagnostic-agent.md) | Returns failures as queries, with a cause |
| [Performance agent](lab-agents/performance-agent.md) | Plans first, then writes one change set |
| [Tracker agent](lab-agents/tracker-agent.md) | Writes the memory the others read |

## The agents at work

| Record | Decision |
|---|---|
| [One artefact per layer](working-agents/one-artefact-per-layer.md) | An agent runs one active artefact per layer |
| [Information rule](working-agents/information-rule.md) | Content is context, mechanism is harness, shared provision is environment |
| [Plugins](working-agents/plugins.md) | Sandboxed code that people test and approve |
| [Models](working-agents/models-not-trained.md) | Chosen, not trained |

## Evidence

| Record | Decision |
|---|---|
| [Grading by replay](evidence/grading-by-replay.md) | The grader replays the work and trusts nobody's account of it |
| [Reading a change](evidence/reading-a-change.md) | A gain is verified by a held-out test and a check of the processes |
| [Partitions](evidence/partitions.md) | Who may see a case is decided once and enforced by the database |
| [Four records](evidence/four-records.md) | Demand, current state, history and use of cases are kept apart |
| [Promotion gate](evidence/promotion-gate.md) | Experiments adopt in quarantine; a person takes a result out |
| [Claims](evidence/claims.md) | Claims need a design registered in advance; loops only decide |
| [Judges](evidence/judges.md) | Model judges and customer ratings advise; they never decide |

## The environment

| Record | Decision |
|---|---|
| [Organisation](environment/organisation.md) | The environment is a set of units that work together (partly built) |
| [Departments](environment/departments.md) | A department comes from a pack, and the pack keeps the answers apart |
| [Journeys](environment/journeys.md) | A customer's own agent visits each company in turn |
| [Variants](environment/variants.md) | Training material, never the test |

## Interactive simulation

| Record | Decision |
|---|---|
| [Office floor](simulation/office-floor.md) | A pure simulation fed by recorded inputs |
| [People](simulation/people.md) | People answer requests through one door, and the log says who was real |
| [Web app](simulation/web-app.md) | Pages show the record; a replay is the record played again |

## The platform

| Record | Decision |
|---|---|
| [Trust zones](platform/trust-zones.md) | Separate apps in trust zones around two shared packages |
| [Gateway](platform/gateway.md) | Every model and tool call passes one gateway |
| [Sandboxing](platform/sandboxing.md) | Code written by a model runs under gVisor, without network or keys |
| [Event log](platform/event-log.md) | The event log is the truth, and Postgres holds it |
| [Jobs](platform/jobs.md) | Long work runs as jobs that resume from their own log |
| [Model roles](platform/model-roles.md) | Code names a role; configuration names the model |
| [Protocols](platform/protocols.md) | One open standard per job |
| [Adapters](platform/adapters.md) | Exported traces come in through adapters that a person approves |

## The project

| Record | Decision |
|---|---|
| [Community project](project/community-project.md) | Open source, work in progress, not supported by ML6 |
| [Licence](project/licence.md) | MIT, and no code without a licence |

## Old numbers

Records had numbers until 23 Dec 2026. Older commits still use them.

| Number | Now | Number | Now |
|---|---|---|---|
| 001 | [Trust zones](platform/trust-zones.md) | 013 | [Jobs](platform/jobs.md) |
| 002 | [Event log](platform/event-log.md) | 014 | [One artefact per layer](working-agents/one-artefact-per-layer.md), [Promotion gate](evidence/promotion-gate.md) |
| 003 | [Grading by replay](evidence/grading-by-replay.md) | 015 | [Models](working-agents/models-not-trained.md) |
| 004 | [Gateway](platform/gateway.md) | 016 | [Learners](learning-harness/learners.md) |
| 005 | [Model roles](platform/model-roles.md) | 017, 021 | [Plugins](working-agents/plugins.md) |
| 006 | [Judges](evidence/judges.md), [Protocols](platform/protocols.md) | 018 | [Lab moves](learning-harness/lab-moves.md), [Web app](simulation/web-app.md) |
| 007 | [Sandboxing](platform/sandboxing.md) | 019 | [Claims](evidence/claims.md) |
| 008 | [Licence](project/licence.md) | 020 | [Information rule](working-agents/information-rule.md) |
| 009 | [Protocols](platform/protocols.md) | 022 | [Organisation](environment/organisation.md) |
| 010 | [Promotion gate](evidence/promotion-gate.md) | 023 | [Community project](project/community-project.md) |
| 011 | [Variants](environment/variants.md) | | |
| 012 | [Office floor](simulation/office-floor.md) | | |
