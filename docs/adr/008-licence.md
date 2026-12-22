# ADR-008. Licence: MIT; third-party notices

Status: accepted, 7 Oct 2026. Its description of Habitat is superseded by [ADR-023](023-a-community-project.md).

## Context

Habitat is an open-source environment engineering framework. It builds on MIT projects (tau2-bench, DSPy, GEPA) and learns from Apache-2.0 projects (Generative Agents, EnvHarness, TreeQuest, Concordia), and from papers whose code has no licence.

## Decision

- **Licence: MIT.**
- **No copied Apache-2.0 code** without its licence header and an entry in `THIRD_PARTY_NOTICES`. Habitat reimplements from papers and documented designs.
- **No code from repositories without a licence** (Self-Harness, EnvFactory, EntCollabBench, the RLI evaluation platform): patterns only.
- **Dependencies keep their licences.** `THIRD_PARTY_NOTICES` lists every dependency shipped in an image, with its licence; tau2-bench's MIT notice ships in every image that contains its code or data.
- **Art is CC0 only** (Kenney), or bought packs kept out of git. Never Smallville's art.
- **Names:** τ-bench, Sierra, agentgateway and other projects are named factually, without implying endorsement.

## Consequences

- A licence check per new dependency, recorded in `THIRD_PARTY_NOTICES`.
- The repository is treated as public from the first commit.

## Alternatives rejected

- **Apache-2.0:** a reasonable choice with an explicit patent grant; MIT was chosen for the lowest barrier to reuse in demos and teaching material.
