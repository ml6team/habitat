"""The workspace's organisation map on disk (design note 110): `constitution/organisation.yaml`
when a person has written it, the seed otherwise. Reads only; writing is a person's command."""

import json
from pathlib import Path

import yaml
from habitat_core.organisation import (
    Organisation,
    invariant_problems,
    load_organisation,
    organisation_digest,
    organisation_problems,
    seed_organisation,
)
from habitat_core.problems import Problem, Problems
from habitat_core.workspace import Workspace

ORGANISATION_FILE = "organisation.yaml"
TOOLS_LOCK = "tools.lock.json"


def organisation_path(root: Path, workspace: Workspace) -> Path:
    return root / workspace.habitat.constitution / ORGANISATION_FILE


def tool_grants(root: Path, workspace: Workspace) -> dict[str, tuple[str, ...]]:
    """Each department's tool grant from the tool lock (note 076)."""
    path = root / workspace.habitat.constitution / TOOLS_LOCK
    if not path.is_file():
        return {d.id: () for d in workspace.org.departments}
    lock = json.loads(path.read_text(encoding="utf-8"))
    return {d: tuple(tools) for d, tools in lock.get("departments", {}).items()}


def badges(workspace: Workspace) -> dict[str, tuple[str, ...]]:
    return {a.id: tuple(a.badges) for a in workspace.agents}


def read_organisation(root: Path, workspace: Workspace) -> Organisation | Problems | None:
    """The written document, checked against the workspace (B110.1) and its invariants
    (B110.2); none when the workspace has not written one."""
    path = organisation_path(root, workspace)
    if not path.is_file():
        return None
    file = f"{workspace.habitat.constitution}/{ORGANISATION_FILE}"
    try:
        data: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        return (Problem(code="invalid_yaml", message=str(error)[:200], file=file),)
    found = load_organisation(data, file)
    if isinstance(found, tuple):
        return found
    problems = (
        *organisation_problems(found, tool_grants(root, workspace), badges(workspace), file),
        *invariant_problems(found, file),
    )
    return problems or found


def workspace_organisation(root: Path, workspace: Workspace) -> Organisation | Problems:
    """The organisation the workspace runs: its written document, else its seed."""
    found = read_organisation(root, workspace)
    return seed_organisation(workspace.org, workspace.agents) if found is None else found


def organisation_field(root: Path, workspace: Workspace, org_digest: str) -> str:
    """Note 119's `Configuration.organisation` (note 110 §7): the written document's digest;
    without one, `org_digest` (the organisation file's, which the seed derives from), so
    existing baselines keep their ids."""
    found = read_organisation(root, workspace)
    return organisation_digest(found) if isinstance(found, Organisation) else org_digest
