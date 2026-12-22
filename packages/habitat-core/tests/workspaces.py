"""Loads the reference workspace for core tests (core itself never reads files)."""

from pathlib import Path

import yaml

from habitat_core.tool_grants import TOOL_LOCK_FILE, ToolLock
from habitat_core.workspace import RawFile, RawWorkspace, Workspace, validate_workspace

REPO = Path(__file__).resolve().parents[3]
REFERENCE = REPO / "examples" / "commerce-demo"
# Every workspace in the repository by name: the environment, the test fixture and the
# template `habitat init` copies.
WORKSPACES = {
    "commerce-demo": REFERENCE,
    "library-desk": REPO / "fixtures" / "library-desk",
    "scaffold": REPO / "templates" / "scaffold",
}
# The experiment specs only tests read, laid out like the reference workspace.
TEST_SPECS = REPO / "fixtures" / "commerce-demo-tests"


def raw_reference(root: Path = REFERENCE) -> RawWorkspace:
    def read(name: str) -> RawFile:
        return RawFile(name=name, data=yaml.safe_load((root / name).read_text()))

    return RawWorkspace(
        habitat=read("habitat.yaml"),
        org=read("org.yaml"),
        agents=tuple(read(f"agents/{p.name}") for p in sorted((root / "agents").glob("*.yaml"))),
        models=read("models.yaml"),
        telemetry=read("telemetry.yaml"),
        budgets=read("constitution/budgets.yaml"),
        constitution_dir="constitution",
        constitution_present=True,
    )


def reference_workspace() -> Workspace:
    workspace = validate_workspace(raw_reference())
    assert isinstance(workspace, Workspace), workspace
    return workspace


def reference_tool_lock() -> ToolLock:
    """The reference workspace's tool lock (design note 076), as committed."""
    return ToolLock.model_validate_json(
        (REFERENCE / "constitution" / TOOL_LOCK_FILE).read_text(encoding="utf-8")
    )


def example_tool_lock(name: str) -> ToolLock:
    """An example workspace's tool lock (design note 076), as committed."""
    path = WORKSPACES[name] / "constitution" / TOOL_LOCK_FILE
    return ToolLock.model_validate_json(path.read_text(encoding="utf-8"))


def example_workspace(name: str) -> Workspace:
    """Any workspace in the repository, its price table included (note 071)."""
    root = WORKSPACES[name]
    raw = raw_reference(root).model_copy(
        update={
            "prices": RawFile(
                name="prices.yaml", data=yaml.safe_load((root / "prices.yaml").read_text())
            )
        }
    )
    workspace = validate_workspace(raw)
    assert isinstance(workspace, Workspace), workspace
    return workspace
