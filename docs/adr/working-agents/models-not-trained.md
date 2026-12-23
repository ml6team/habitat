# Models are chosen, not trained

Status: in force, 23 Dec 2026. Replaces ADR-015.

## Context

Habitat first trained a small model of its own to take over one routine decision. It worked mechanically, but nothing could test whether it helped, and the training code looked supported when it was not.

## Decision

- **Nothing is trained.** The trainer, its server and the gate for trained models are removed.
- **A change of model is a choice between declared options.** `models.yaml` lists the options per profile. An experiment that includes a model step can move an agent from one to another; so can the configuration frontier.
- **Results compare only within one profile.** The same model served in two ways counts as two models.
- **Triage stays a classification:** a department declares its processes, and an agent's first step is to name the one a case belongs to.

## Consequences

- All open-weight models are used as published.
- The four agents' loop records a diagnosis that points at the model and does not act on it.

## Alternatives rejected

- **Keeping the training code unused:** dormant code reads as a promise.
- **Free-text triage scored by a judge:** a judge's opinion would decide a change.

Bringing training back needs a way to measure its effect first.

Code: `packages/habitat-core/src/habitat_core/workspace.py`; `apps/control/src/habitat_control/shell/model_probe.py`, `frontier.py`; `examples/commerce-demo/models.yaml`.
