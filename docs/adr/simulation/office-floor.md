# The office floor is a pure simulation fed by recorded inputs

Status: in force, 23 Dec 2026. Replaces ADR-012.

## Context

A day in the simulated office has cases arriving, agents walking between rooms and people dropping in. It must run without a screen for experiments, live with real models, and again as an exact replay.

## Decision

- **The engine is a pure step function:** the current world and one input give the next world, the events to log and the work to request. It never calls a model or reads a clock.
- **Every answer from outside is recorded before its effect:** an agent's result, a plan, a visitor's message. Replaying those inputs rebuilds the day.
- **Chance is a hash** of the seed and the event's place in the day, not a running generator. Asking for one more random number does not shift later arrivals, so two set-ups meet the same customers.
- **A case's outcome comes from one of three sources:** a live episode, a result recorded earlier for the same agent and task, or seeded draws for sample data, labelled as such.
- **A day on the floor is its own run,** apart from learning and the gate.

## Consequences

- The floor is no longer the centre of the project. Journeys and learning experiments run without it, and neither demo plays a day on it.
- Comparing ways to assign work needs only recorded results. The runner for it exists; no example ships a spec.
- The [map](web-app.md) draws its own floor plan and does not follow the engine's positions.

## Alternatives rejected

- **A stateful random generator:** one extra draw changes everything after it.
- **Playing floor cases in the workspace's run:** training and daily work would mix.
- **Live days for every comparison:** hours of model time for each.

Code: `packages/habitat-core/src/habitat_core/floor.py`, `draws.py`, `allocation.py`; `apps/control/src/habitat_control/shell/town.py`; `habitat town`.
