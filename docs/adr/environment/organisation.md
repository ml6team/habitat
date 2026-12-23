# The environment is an organisation: units that work together

Status: partly built, 23 Dec 2026. Replaces ADR-022.

## Context

Agents rarely fail alone. They fail at a handover, under a policy or inside a process that crosses departments. Treating each department as its own world hides those failures.

## Decision

- **An environment is a set of units that work together,** plus the processes that cross them. `org.yaml` declares it. A unit can be a company, a department or a team.
- **Processes belong to the environment.** They are its tasks: a [journey](journeys.md) visits the units in order.
- **General words in code and pages:** department, process, case, source. An example's own names stay in its workspace.
- **A typed organisation document** describes objectives, roles, steps, controls, capacity and invariants. People own all of it except roles and steps, which an optimiser may one day propose. It can be exported to and imported from BPMN.

## Built and not built

| Part | State |
|---|---|
| Environments, units and processes in `org.yaml` | Built |
| Organisation document, its checks, BPMN, its place in the baseline's identity | Built. No example ships one; the default is derived from `org.yaml` |
| Changing the organisation from an experiment, a gate for it, a designer agent | Not built. The library code exists without a caller |
| Steps and controls that change how cases run | Not built |

In experiment specs, the layer called `environment` still means [training variants](variants.md), and not the organisation. A diagnosis that points at the organisation or a process is recorded for a person.

## Alternatives rejected

- **Grouping departments only on the page:** learning could not reach the process.
- **One environment per department:** the first design. Failures between departments belonged to nobody.

Code: `packages/habitat-core/src/habitat_core/workspace.py`, `organisation.py`; `apps/control/src/habitat_control/shell/organisation.py`; `examples/commerce-demo/org.yaml`.
