# Code written by a model runs under gVisor, without network or keys

Status: in force, 23 Dec 2026. Replaces ADR-007.

## Context

Models write environment rules, plugins, adapters and the learning agents' own queries. A container alone shares the machine's kernel with that code.

## Decision

- **Such code runs only in gVisor workers:** no network, no keys, a read-only system, no privileges, and limits on memory, processes and time.
- **It receives copies and returns data.** The database, the real tools and the grader stay in trusted processes.
- **Workers are started ahead of time and used once,** for one call or one session, and then restarted. They are reached over a local socket through a small dispatcher that runs no untrusted code itself.
- **Adapters have their own worker,** apart from the others, because they read files from outside.
- **The rollout runs under gVisor too.** It plays the agents and may run a harness that somebody else brought.
- **No container can control Docker.**
- **Plain containers (`runc`) only when asked for** with `SANDBOX_RUNTIME=runc`. Every call records which one it used.

## Consequences

- When all workers are busy, a session waits and then fails as infrastructure, never as the agent's failure.
- On a Mac, gVisor runs inside the Linux virtual machine that Docker uses.

## Not built

Kubernetes, cloud sandboxes and virtual machines per call. The Terraform in `infra/` sets up a project, storage, a budget and an optional gateway, and deploys no sandbox.

## Alternatives rejected

- **Limits on an ordinary process:** not a security boundary.
- **Workers that stay alive between calls:** one call could leave something behind for the next.
- **Giving a service the Docker socket** so it can start fresh containers: that is control of the machine.

Code: `apps/sandbox`; `compose.yaml`; `scripts/colima-gvisor.sh`.
