# Separate apps in trust zones around two shared packages

Status: in force, 23 Dec 2026. Replaces ADR-001.

## Context

Habitat runs code written by models beside a grader that must stay out of reach. Its dependencies also conflict: τ-bench and the evaluation tools need different versions of the same library.

## Decision

- **Each app is its own project** with its own lockfile. Two shared packages hold what they have in common: `habitat-core` (rules as pure functions) and `habitat-sdk` (what a department or adapter must provide).
- **Networks enforce the zones:**

| Zone | Who | Rule |
|---|---|---|
| A, constitution | Grader | The only app that holds correct answers and sealed results |
| B, orchestration | Control, environment, learn, the dataset servers, Postgres, the trace collector | Trusted code only. Learn cannot reach the database |
| C, untrusted | Rollout, sandbox workers | No provider keys. The workers have no network; rollout reaches only the services it needs |
| Enforcement | Gateway | Holds the provider keys, and is the way out |

- **A pure core and a thin shell in every app.** Import rules keep each core free of input and output, and each app out of the others.
- **Dependencies are pinned with hashes** and at least seven days old when adopted. Exceptions are dated, one package at a time. Python is 3.12 only.

## Consequences

- Many processes and lockfiles, behind one `make up` and one check command.
- `envsearch` and `evalsync` have projects of their own and run inside control's image as separate programs.
- The web app has no zone: control serves it as static files.

## Alternatives rejected

- **One Python project or a uv workspace:** a single set of versions cannot satisfy everyone, and untrusted code would share a process with the grader.

Code: `compose.yaml`; import rules in each `pyproject.toml`; `scripts/check.py`.
