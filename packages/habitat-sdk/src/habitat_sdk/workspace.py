"""Loads a workspace directory into plain data and validates it with habitat-core."""

from pathlib import Path

import yaml
from habitat_core.problems import Problem, Problems
from habitat_core.workspace import (
    HabitatManifest,
    RawFile,
    RawWorkspace,
    Workspace,
    validate_workspace,
)


def _read(root: Path, name: str) -> RawFile | Problem | None:
    path = root / name
    if not path.is_file():
        return None
    try:
        return RawFile(name=name, data=yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        line = mark.line + 1 if mark is not None else None
        return Problem(code="yaml_error", message="not valid YAML", file=name, line=line)


def _paths(habitat: RawFile | None) -> HabitatManifest | None:
    if habitat is None:
        return None
    try:
        return HabitatManifest.model_validate(habitat.data)
    except ValueError:
        return None


def load_workspace(root: Path) -> Workspace | Problems:
    """Read every manifest a workspace declares and validate them together."""
    read_problems: list[Problem] = []

    def read(name: str) -> RawFile | None:
        result = _read(root, name)
        if isinstance(result, Problem):
            read_problems.append(result)
            return None
        return result

    habitat = read("habitat.yaml")
    paths = _paths(habitat) or HabitatManifest(version=0, name="unknown", packs={})
    agents_dir = root / paths.agents
    agent_files = sorted(agents_dir.glob("*.yaml")) if agents_dir.is_dir() else []
    agents = tuple(
        file
        for file in (read(f"{paths.agents}/{path.name}") for path in agent_files)
        if file is not None
    )
    raw = RawWorkspace(
        habitat=habitat,
        org=read(paths.org),
        agents=agents,
        models=read(paths.models),
        telemetry=read(paths.telemetry),
        budgets=read(f"{paths.constitution}/budgets.yaml"),
        constitution_dir=paths.constitution,
        constitution_present=(root / paths.constitution).is_dir(),
        floor=read(paths.floor) if paths.floor else None,
        prices=read(paths.prices) if paths.prices else None,
    )
    result = validate_workspace(raw)
    if read_problems:
        return (*read_problems, *(result if isinstance(result, tuple) else ()))
    return result
