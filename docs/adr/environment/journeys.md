# A customer's own agent visits each company in turn

Status: in force, 23 Dec 2026.

## Context

A customer who cancels a trip may need the airline, a shop and the bank. An earlier design gave the customer a workspace agent of their own, with a signed mandate, tools to contact companies and three rules for consent. It modelled a world that does not exist yet and buried the companies' work, which is the part Habitat is meant to improve.

## Decision

- **A journey is an ordered list of visits,** each an ordinary episode at one company, with its own grade.
- **The customer's side is a black box.** A company sees messages, as it would from a person. The pack's simulator plays it.
- **Memory between visits is a short note** in plain text that the customer's side writes when a visit ends.
- **Every visit is played,** whatever happened before. The journey passes when every visit passes.

## Consequences

- A company's failure is visible even when an earlier visit already failed.
- A bad note can cause a later visit to fail. That is part of what is being simulated.

## Alternatives rejected

- **The three-party protocol, kept behind a switch:** two worlds to maintain, one of them unrealistic.
- **A structured record passed between visits:** assumes that companies share a format.
- **A separate model to summarise each visit:** one more model whose mistakes would be blamed on an agent.

Code: `packages/habitat-core/src/habitat_core/journeys.py`; `apps/control/src/habitat_control/shell/journeys.py`.
