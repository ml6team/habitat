# Architecture

How Habitat's parts fit together. The lasting choices, with the alternatives rejected, are in the [decision records](adr/README.md).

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
| `apps/rollout` | Runs the agents at work | Untrusted: reaches models and tools only through the gateway |
| `apps/env` | Holds each case's session: the tools, the database and the simulated customer | Trusted |
| `apps/grader` | Replays recorded tool calls and compares the end state; holds the sealed cases | Owned by people; no learner reaches it |
| `apps/learn` | Runs the learning agents and optimisers | Trusted, but reads no held-out or sealed case |
| `apps/dataset` | Serves the record to the learning agents as MCP tools | Read-only; memory is written by the tracker agent alone |
| `apps/sandbox` | Runs generated code: plugins, rules, adapters | No network, no keys |
| Gateway ([agentgateway](https://agentgateway.dev)) | The only way to a model or a tool | Enforces keys, grants and budgets |
| Postgres | The event log, the record and the job queue | Trusted |

`packages/habitat-core` holds the rules (events, the gate, experiments) as pure functions. The apps do the input and output around it.

## One case

1. Control opens a session in the env runtime and asks rollout to play it.
2. The agent talks to the simulated customer and calls tools. Every call passes the gateway, which records it.
3. The grader replays the recorded calls on a fresh database and compares the result with the correct one.
4. Control appends the verdict to the log. The web app reads the log and nothing else.

## One learning loop

1. The diagnostic agent queries the record and returns a class of failure, with its cause.
2. The performance agent writes a plan and a change set for one agent.
3. Control plays the trial, then the held-out pairs, with and without the change.
4. The change is adopted or refused, with the reason on record. Control says whether a gain is verified.
5. The tracker agent writes down what is worth remembering for the next loop.

## Who may see what

Control assigns every case once, before any agent runs:

| Partition | Learning agents see |
|---|---|
| Learning | Everything |
| Held out | Counts, through control |
| Sealed | Nothing |

## Where it runs

`compose.yaml` runs the whole stack on one machine. Models run beside it (Ollama), on a workstation (vLLM over an SSH tunnel) or on Google Cloud. Results compare only within one profile: the same model name served in two ways is two different models. `infra/` holds Terraform for the Google Cloud project.
