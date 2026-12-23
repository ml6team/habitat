# Security

Habitat runs agents, model calls and untrusted code (environment rules, plugins, adapters and the learning agents' own queries) by design, so its trust boundaries are part of what it demonstrates. In the stack every model and tool call goes through agentgateway, untrusted code runs in gVisor sandboxes, the grader replays every episode, and sealed results stay inside the grader's zone. The records on [trust zones](docs/adr/platform/trust-zones.md), the [gateway](docs/adr/platform/gateway.md), [sandboxing](docs/adr/platform/sandboxing.md) and [grading by replay](docs/adr/evidence/grading-by-replay.md) describe them, with what goes around them.

## Reporting a vulnerability

Please report a vulnerability privately, through GitHub's "Report a vulnerability" button on this repository's Security tab, rather than in a public issue. Say what you found, how to reproduce it, and what an attacker could do with it. Maintainers are volunteers: we read every report, and cannot promise a response time.

In scope: a way for an agent, a learner, an environment rule or a plugin to reach something its trust zone should not (a model or tool without the gateway, the grader's sealed data, another run's records, the host); a way to change a recorded run without the log's hash chain or the grader's replay noticing; a credential that reaches a file, a log or an image.

Out of scope: findings that need control of the machine or the Docker daemon running the stack, and the behaviour of third-party services and models themselves.

## Running it safely

- Habitat is a lab, not a hardened product, and comes without warranty. Run it on a machine and a cloud project you control.
- Put provider keys in `gateway/.env` and nowhere else; it is gitignored. The stack generates its own keys into `runs/secrets/` (`make secrets`, also gitignored), and Google Cloud credentials are mounted into agentgateway's container alone.
- `--direct` calls models without the gateway, for development only. Those episodes are recorded as ungoverned.
- Without gVisor, the sandboxes fall back to runc only when you ask for it (`SANDBOX_RUNTIME=runc`), and runs record which runtime they used.
