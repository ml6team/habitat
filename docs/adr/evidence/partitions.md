# Who may see a case is decided once and enforced by the database

Status: in force, 23 Dec 2026.

## Context

An agent that has read a case can no longer be tested on it. Agents that write their own queries will find whatever they are able to reach, so a rule in a prompt is not enough.

## Decision

- **Control assigns every case once,** before any agent runs, half to learning and half to held out within each department.

| Partition | What learning agents get |
|---|---|
| Learning | Every step |
| Held out | Figures through control, never for fewer than five cases |
| Sealed | Nothing |

- **Database roles enforce it.** The agents' role can read one schema of views, and those show learning cases only. A case without a partition appears in no view.
- **Sealed cases are a separate mechanism.** Their ids are stored as hashes, the environment opens one only for a caller with the sealed token, and their traces go to no outside platform.
- **Comparisons draw from a third group,** fresh cases kept out of learning, so the sealed ones stay the [gate's](promotion-gate.md).

## Consequences

- Forgetting to assign a case hides it. The failure is a missing case and not a leak.
- The small pool of held-out cases runs out: each use makes it less fresh. See [four records](four-records.md).

## Alternatives rejected

- **Row-level security in shared tables:** one wrong policy leaks silently.
- **Telling agents what not to read:** a prompt is not a boundary.

Code: `packages/habitat-core/src/habitat_core/partitions.py`, `splits.py`; `db/record/005_analysis.sql`, `006_harness_grants.sql`; `apps/dataset/src/habitat_dataset/core/measure.py`.
