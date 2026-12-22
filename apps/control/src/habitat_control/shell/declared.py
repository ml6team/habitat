"""The organisation a replay serves (design note 145 §2d): a recorded run replays on the same town
the live page draws, so `habitat replay --workspace <path>` reads the organisation from the
workspace, or, for a directory that declares only an organisation (`org.yaml`, `agents/`,
optionally `processes.yaml`, as the back-office fixture does), from those files alone."""

from pathlib import Path

import yaml
from habitat_core.problems import Problem, Problems
from habitat_core.workspace import AgentManifest, OrgManifest
from habitat_sdk.workspace import load_workspace
from pydantic import BaseModel, ConfigDict, ValidationError

from habitat_control.api import (
    OrganisationView,
    ProcessView,
    declared_organisation,
    organisation_view,
)
from habitat_control.shell.memory import memory_stores
from habitat_control.shell.runs import RunCards
from habitat_control.shell.scenarios_view import layout_scenarios

PROCESSES_FILE = "processes.yaml"


class _Processes(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int = 0
    processes: tuple[ProcessView, ...] = ()


def _yaml(path: Path) -> object:
    data: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def _problem(file: Path, error: Exception) -> Problems:
    return (Problem(code="invalid_declaration", message=str(error)[:200], file=file.name),)


def declared_processes(root: Path) -> tuple[tuple[ProcessView, ...], Problems]:
    """The processes `processes.yaml` declares beside the organisation (none without the file),
    and the problems when it does not load."""
    path = root / PROCESSES_FILE
    if not path.is_file():
        return (), ()
    try:
        return _Processes.model_validate(_yaml(path)).processes, ()
    except (ValidationError, yaml.YAMLError) as error:
        return (), _problem(path, error)


def replay_organisation(root: Path) -> OrganisationView | Problems:
    """The organisation of a workspace (`habitat.yaml`) or of an organisation's declarations
    alone (`org.yaml` and `agents/`), with its processes; the problems when it does not load."""
    found, problems = declared_processes(root)
    if problems:
        return problems
    if (root / "habitat.yaml").is_file():
        workspace = load_workspace(root)
        if isinstance(workspace, tuple):
            return workspace
        # No run is on record in a replay: the scenarios carry no latest journey, and no
        # store is asked for one.
        cards = RunCards(root / ".no-runs", memory_stores())
        return organisation_view(workspace, layout_scenarios(root, workspace, cards), found)
    org_file = root / "org.yaml"
    try:
        org = OrgManifest.model_validate(_yaml(org_file))
        agents = tuple(
            AgentManifest.model_validate(_yaml(path))
            for path in sorted((root / "agents").glob("*.yaml"))
        )
    except (ValidationError, yaml.YAMLError, OSError) as error:
        return _problem(org_file, error)
    return declared_organisation(org, agents, (), found)
