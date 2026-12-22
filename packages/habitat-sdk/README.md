# habitat-sdk

What a user implements or loads to bring their own systems into Habitat:

- **Extension protocols** (`habitat_sdk.protocols`): `EnvironmentPack` (one domain), `Counterpart`, `Harness`, `Grader`, `EvaluationSuite`, and `PackModule`, the three factories a pack's module provides. Objects conform structurally; `missing_members` names what a non-conforming object lacks.
- **Pack loading** (`habitat_sdk.packs`): reads each pack's `habitat-pack.yaml`, checks every department's domain, imports the module and checks what it builds (design note 012).
- **Workspace loading** (`habitat_sdk.workspace.load_workspace`): reads `habitat.yaml` and the files it points to, and returns a validated `Workspace` or every problem with its file and field.
- **JSON Schemas** for every manifest, in `schemas/`, for editor validation. `uv run python -m habitat_sdk.schemas schemas` regenerates them; a test fails on drift.

`packs/mcp_sqlite_example` is a small pack built with it.
