# The web app shows the record, and a replay is the record played again

Status: in force, 23 Dec 2026. Replaces the second half of ADR-018.

## Context

A picture of agents at work persuades more than a table. It also misleads more easily, if it shows anything that was not recorded.

## Decision

- **Every page is a projection of recorded events, archives and traces.** What was not recorded is shown as missing and never estimated.
- **Two views:** a workbench for reading an experiment, its cases, agents, decisions and traces; and a map that shows the same record as an office. `/stage` is the map for an audience, without controls.
- **A replay is paced in the browser.** An experiment plays as one timeline, from the baseline through each loop. The same pages follow a live run by asking control again.
- **The app is a static export served by control.** It writes answers to requests and adapter decisions, and nothing else.
- **No example's names in the frontend.** Labels come from the workspace, and a test fails when an example's name appears in `web/src`.
- **The demo needs no model, keys or Docker.** `make demo` serves a recorded experiment. `make demo-live` plays one journey on scripted answers.

## Consequences

- Anything new on a page needs an event or an archive field first.
- Two readers of the log exist: control computes the workbench's figures, and the map reads events in the browser. A rule in both places has to be changed twice.

## Alternatives rejected

- **An observability tool in a frame:** a second store, and no notion of an experiment.
- **A replay clock on the server:** every viewer would share one position.
- **A map with walled rooms and queues:** the first design. It showed the building more than the work.

Code: `web/src`; `apps/control/src/habitat_control/api_workbench.py`, `core/workbench/`; `web/scripts/names.ts`.
