# ADR-023. A community project, not a product

Status: accepted, 22 Dec 2026. Supersedes ADR-008's description of Habitat; its licence rules stand.

## Context

Habitat was started inside ML6 and is published for anyone to use. Readers need to know what they can expect from it, and from whom.

## Decision

- **Habitat is open source and community driven.** It is not an official ML6 product or service. ML6 does not support, maintain or warrant it.
- **The licence stays MIT**, with ML6's copyright line.
- **Anyone can clone, fork and open issues; only maintainers commit.** Pull requests are limited to collaborators.
- **It is presented as work in progress:** a learning lab and its harness.
- **The design notes are not part of the repository.** They are working documents. Decisions that last are recorded here.

## Consequences

- The README says all of this before anything else.
- Code and tests keep the numbers of design notes and behaviours (`note 159`, `B159.42`) as identifiers. `CONTRIBUTING.md` explains them.

## Alternatives rejected

- **A supported ML6 tool:** it would promise maintenance nobody has committed to.
