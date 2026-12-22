"""Pack manifests and pack modules (design note 012).

`check_manifests` reads only the manifests, so the control plane can validate a
workspace without the packs installed. `load_environments` imports the modules,
which only the environment runtime and the grader do.
"""

import importlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import cast

import yaml
from habitat_core.problems import Problem, Problems
from habitat_core.workspace import PackDecl, PackManifest, Workspace
from pydantic import JsonValue, ValidationError

from habitat_sdk.protocols import EnvironmentPack, PackModule, missing_members

MANIFEST = "habitat-pack.yaml"
FACTORIES = ("environment", "counterpart", "evaluation")

Importer = Callable[[str], ModuleType]


@dataclass(frozen=True, slots=True)
class Department:
    """One department's environment, with the pack module it came from."""

    id: str
    domain: str
    pack: str
    options: Mapping[str, JsonValue]
    environment: EnvironmentPack
    module: PackModule


def pack_root(workspace_root: Path, decl: PackDecl) -> Path:
    return (workspace_root / decl.source).resolve()


def read_manifest(root: Path) -> PackManifest | Problems:
    path = root / MANIFEST
    if not path.is_file():
        return (Problem(code="missing_pack_manifest", message=f"no {MANIFEST}", file=str(path)),)
    try:
        return PackManifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (yaml.YAMLError, ValidationError) as error:
        return (Problem(code="invalid_pack_manifest", message=str(error)[:300], file=MANIFEST),)


def check_manifests(workspace_root: Path, workspace: Workspace) -> Problems:
    """Every pack has a manifest, and every department's domain is one its pack declares."""
    problems: list[Problem] = []
    manifests: dict[str, PackManifest] = {}
    for name, decl in workspace.habitat.packs.items():
        manifest = read_manifest(pack_root(workspace_root, decl))
        if isinstance(manifest, tuple):
            problems.extend(manifest)
        else:
            manifests[name] = manifest
    for index, department in enumerate(workspace.org.departments):
        manifest = manifests.get(department.pack)
        if manifest is not None and department.domain not in manifest.domains:
            problems.append(
                Problem(
                    code="unknown_domain",
                    message=(
                        f"department {department.id!r} uses domain {department.domain!r}, "
                        f"which pack {department.pack!r} does not declare"
                    ),
                    file="org.yaml",
                    path=f"departments.{index}.domain",
                )
            )
    return tuple(problems)


def load_module(
    manifest: PackManifest, importer: Importer = importlib.import_module
) -> PackModule | Problems:
    try:
        module = importer(manifest.module)
    except ImportError as error:
        return (
            Problem(
                code="pack_not_installed", message=f"{manifest.module}: {error}", file=MANIFEST
            ),
        )
    missing = [name for name in FACTORIES if not callable(getattr(module, name, None))]
    if missing:
        return (
            Problem(
                code="pack_incomplete",
                message=f"{manifest.module} lacks {', '.join(missing)}",
                file=MANIFEST,
            ),
        )
    return cast(PackModule, module)


def load_environments(
    workspace_root: Path, workspace: Workspace, importer: Importer = importlib.import_module
) -> dict[str, Department] | Problems:
    """Build every department's environment, refusing packs that do not conform."""
    problems = list(check_manifests(workspace_root, workspace))
    if problems:
        return tuple(problems)
    modules: dict[str, PackModule] = {}
    for name, decl in workspace.habitat.packs.items():
        manifest = read_manifest(pack_root(workspace_root, decl))
        assert not isinstance(manifest, tuple)
        loaded = load_module(manifest, importer)
        if isinstance(loaded, tuple):
            problems.extend(loaded)
        else:
            modules[name] = loaded
    departments: dict[str, Department] = {}
    for department in workspace.org.departments:
        module = modules.get(department.pack)
        if module is None:
            continue
        options = workspace.habitat.packs[department.pack].options
        try:
            environment = module.environment(department.domain, options)
        except ValueError as error:
            problems.append(
                Problem(code="pack_refused", message=f"{department.id}: {error}", file=MANIFEST)
            )
            continue
        missing = missing_members(environment, EnvironmentPack)
        if missing:
            problems.append(
                Problem(
                    code="pack_incomplete",
                    message=f"{department.id}: environment lacks {', '.join(missing)}",
                    file=MANIFEST,
                )
            )
            continue
        departments[department.id] = Department(
            id=department.id,
            domain=department.domain,
            pack=department.pack,
            options=options,
            environment=environment,
            module=module,
        )
    if problems:
        return tuple(problems)
    return departments
