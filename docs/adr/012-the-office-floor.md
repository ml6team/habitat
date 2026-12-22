# ADR-012. The office floor: a pure discrete-event engine in its own runs, outcomes from three executors, one narrow write path for visitors

Status: accepted, 8 Oct 2026.

## Context

Phase 4 turns the town spike into a workplace: twelve agents on one office floor, four department rooms, cases arriving, agents walking between rooms under their badges, allocation regimes deciding who works what, and a visitor in the browser playing a customer. The floor must run headless for experiments (hundreds of simulated cases), live with real episodes, and in replay, from one source of truth: the event log (ADR-002). Learner and gate episodes already live in the workspace's run (note 020). The browser has been read-only (note 005), and visitors are untrusted input (`demo-plan.md` §15, report 13).

## Decision

- **The engine is a pure step function** in `habitat_core.floor`: `step(world, input) -> (world, emitted, requests)`. Inputs are a minute tick, an episode's outcome, an agent's plan and a visit. It emits ordinary events and asks the shell for two things only: run this case for this agent, and make this agent a plan. Clock, demand, badges, seats, walking, allocation and memory are pure functions of the world and the seed.
- **Town days run in their own runs**, never in the workspace's run. The workspace run keeps the registry, learners' jobs and the gate; training stays off the floor. A town run records, at the start of each day, the bundle each agent works with (context, harness, model route), read from the workspace run. Visitor episodes live in the town run, so they reach learners only after a person labels them.
- **One engine, three executors** for a case's outcome:
  - *synthetic*: seeded draws, for the sample run only, labelled as such;
  - *score matrix*: an attempt recorded earlier by a real episode of the same agent configuration on the same task (RouterBench's precomputed-outcome method), for allocation experiments;
  - *live*: a real episode through the env runtime, the rollout worker and the grader.
  In batch the outcome is known when the case starts and completes after its simulated duration; live, it completes when the episode does.
- **Randomness is a hash of the seed and the event's coordinates** (day, minute, department, case, agent), not a generator's position. Arrivals and task choices therefore do not depend on the regime: every arm of an allocation experiment sees the same case stream.
- **Allocation regimes compare over a score matrix**, so a regime comparison costs only the planning calls of the self-organised regime.
- **Visitors get one narrow write path:** `habitat town serve` adds a visit API to the otherwise read-only control API. A visit has its own token, sent in a header; cards come from train tasks only; message size, rate and count are bounded; one visit per department at a time. The visitor takes exactly the path a simulated customer takes: the env runtime's human seat, graded by the same grader.

## Consequences

- The office floor is one layout function of `org.yaml`, so a workspace with other departments gets its own floor. Each room gets one hot desk beyond its home agents (`seats: 4` in the reference workspace) so badge holders can help elsewhere; workstations per room are an environment parameter.
- Event types are added, none changed (note 001): `DayStarted`, `DayEnded`, `TaskWithdrawn`, `CaseHandedOff`, `PlanMade`, `MemoryRecorded`; optional `case`, `visit` and `usage` fields on the episode events. A case id lets the same τ task arrive twice in a day.
- Results from a score matrix hold for the configurations the matrix measured: agents whose context, harness and model are equal share a class (role cards excluded, an assumption the report states).
- The live floor's clock follows wall-clock time times a speed factor, and concurrency is bounded by model capacity, which shows up as queue backlog, not as invented activity.

## Alternatives rejected

- **Floor episodes in the workspace run:** learners' and the gate's episodes would appear as floor work, and the floor's projections would mix training with operations.
- **A tick-driven simulation with a stateful random generator:** a regime that asks for one more random number would shift every later arrival, so arms would see different demand.
- **Live days for every regime comparison:** on local models one simulated day is hours of episodes per arm and seed; the matrix makes the comparison repeatable and cheap, and live days remain for the recording.
- **Visitors writing through the WebSocket or the env runtime directly:** the browser would reach a trust zone it must not (`demo-architecture.md` §8), and the engine would not resolve the visit against seats and queues.

Details: design notes 030 to 035.
