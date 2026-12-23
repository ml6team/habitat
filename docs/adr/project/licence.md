# MIT, and no code without a licence

Status: in force, 23 Dec 2026. Replaces ADR-008.

## Context

Habitat builds on MIT projects (τ-bench, DSPy, GEPA) and Apache-2.0 projects (EnvHarness, TreeQuest, agentgateway, Oddboro), and on papers whose code has no licence at all.

## Decision

- **Habitat is MIT licensed,** with ML6's copyright line.
- **Copied code keeps its licence** and gets an entry in `THIRD_PARTY_NOTICES`. Ideas from papers are written anew.
- **Nothing is copied from a repository without a licence.**
- **Only permissive licences for dependencies.** Each new one is checked and listed.
- **Art follows the same rule.** The map's furniture and figures are Oddboro's (Apache-2.0), copied unchanged with their notice.
- **Other projects are named as facts,** without implying that they endorse Habitat.

## Consequences

- Publishing the source is covered. Publishing container images first needs the notices of the system libraries inside them.

## Alternatives rejected

- **Apache-2.0:** a good choice with an explicit patent grant. MIT has the lowest barrier for demos and teaching.
