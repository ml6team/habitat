# Security

Habitat runs agents, model calls and untrusted code (environment rules and plugins) by design, so its trust boundaries are part of what it demonstrates: every model and tool call goes through agentgateway, untrusted code runs only in gVisor sandboxes, the grader replays every episode, and sealed test data stays inside the grader's zone. [`docs/architecture.md`](docs/architecture.md) and ADR-001, 003, 004 and 007 in [`docs/adr/`](docs/adr/README.md) describe them.

## Reporting a vulnerability

Please report a vulnerability privately, through GitHub's "Report a vulnerability" button on this repository's Security tab, rather than in a public issue. Say what you found, how to reproduce it, and what an attacker could do with it. Maintainers are volunteers: we read every report, and cannot promise a response time.

In scope: a way for an agent, a learner, an environment rule or a plugin to reach something its trust zone should not (a model or tool without the gateway, the grader's sealed data, another run's records, the host); a way to change a recorded run without the log's hash chain or the grader's replay noticing; a credential that reaches a file, a log or an image.

Out of scope: findings that need control of the machine or the Docker daemon running the stack, and the behaviour of third-party services and models themselves.

## Running it safely

- Habitat is a lab, not a hardened product, and comes without warranty. Run it on a machine and a cloud project you control.
- Keys never go in files: the stack generates its own (`make secrets`, gitignored), and Google Cloud credentials are mounted into agentgateway's container alone.
- Without gVisor, the sandboxes fall back to runc only when you ask for it (`SANDBOX_RUNTIME=runc`), and runs record which runtime they used.
