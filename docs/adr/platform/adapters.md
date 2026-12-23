# Exported traces come in through adapters that a person approves

Status: in force, 23 Dec 2026.

## Context

To learn from a real deployment, its traces have to fit the record. Every platform exports a different shape, and a wrong mapping gives confident nonsense.

## Decision

- **An adapter turns one source's export files into one common form:** spans, evaluations and a list of what it skipped. It is a small, versioned Python module.
- **An agent may write one.** It works on files that a person has staged, in its own [sandbox](sandboxing.md), with tools to profile the files, try a version and propose it.
- **Checks run before a person sees it:** what blocks, which fields were not read, what was skipped.
- **A person approves each version, for one environment.** Nothing loads through an unapproved adapter. Adapters shipped in `adapters/` are reviewed as code in the repository.
- **A load is a declared run.** Loading again replaces the earlier load, and the log shows both.
- **Files only.** Habitat never fetches from a vendor's service.

## Consequences

- Staged files hold cases that nobody may learn from yet, so the learning agents cannot reach them.
- The experiments so far have used the simulation only. Learning from an export, end to end, is not done.

## Alternatives rejected

- **An importer per platform, maintained here:** always behind on somebody's format.
- **A mapping language:** real exports need code sooner or later.
- **Fetching from vendors:** would put customers' credentials in the stack.

Code: `adapters/`; `apps/dataset/src/habitat_dataset/core/adapters.py`, `shell/adapters_server.py`; `apps/control/src/habitat_control/shell/adapter_desk.py`.
