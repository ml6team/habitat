# Claims need a design registered in advance; loops only decide

Status: in force, 23 Dec 2026. Replaces ADR-019.

## Context

A lab has two jobs that pull apart. Deciding what to try next works best when each step reacts to the last. Saying what something is worth needs a design fixed beforehand, because results picked along the way are biased.

## Decision

- **Learning loops, searches and gates make decisions.** Their numbers are reported as exploratory, or as verified in the [narrow sense](reading-a-change.md), never as what a layer or model is worth.
- **A claim comes from a registered design,** recorded before any case is played:

| Design | What it can claim |
|---|---|
| Layer comparison | What improving one layer is worth: each layer gets the same budget from the same start, frozen, then measured on fresh cases |
| Proof run | The same comparison with one agent and one layer |
| Configuration frontier | Whether one configuration can replace another at lower cost |
| Registered confirmation | Whether a learning run's end configuration beats its start. See [four records](four-records.md) |

- **Everything is compared with a baseline condition:** the reference configuration, measured once per version and shared by experiments. A small replay before use shows whether it has drifted. If it has, no claim is made until a person measures again or waives it.

## Consequences

- Most experiments end without a claim, by design.
- Changing a model's version makes a new baseline. That cannot be waived.

## Not done yet

No layer comparison has produced a claim. The proof run's settings are still a proposal, and its spec cannot register as committed because its baseline is not declared.

## Alternatives rejected

- **Correcting the loop's numbers afterwards:** valid in principle, but needs far more observations than a run makes.
- **A fresh baseline measured inside every experiment:** pays for the same measurement again and leaves less for the change.

Code: `packages/habitat-core/src/habitat_core/comparison.py`, `baseline.py`, `cfrontier_report.py`; `apps/control/src/habitat_control/shell/comparison.py`, `baselines.py`.
