"""Step definitions for features/exporters.feature (design note 163 §7a): the exporters are
helpers beside Habitat. Static: reads the sources, Dockerfiles, compose files and every
project's import contracts, so a broken or missing exporter can break nothing here."""

import ast
import re
import tomllib
from pathlib import Path

from pytest_bdd import given, scenarios, then

from .conftest import REPO

scenarios("exporters.feature")

EXPORTERS = "exporters"


def projects() -> list[Path]:
    return sorted(
        p.parent
        for p in REPO.glob("*/*/pyproject.toml")
        if p.parts[-3] in ("apps", "packages", "packs")
    )


def sources(folder: str) -> list[Path]:
    return [p for project in projects() for p in (project / folder).rglob("*.py")]


def imported(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


@given("the repository")
def _() -> None:
    assert (REPO / "apps").is_dir()


@then("no app or package imports anything under exporters/")
def _() -> None:
    found = [
        str(path.relative_to(REPO))
        for path in sources("src") + sources("tests")
        if any(n == EXPORTERS or n.startswith(f"{EXPORTERS}.") for n in imported(path))
    ]
    assert found == []


@then("no Dockerfile copies exporters/ and no compose service names it")
def _() -> None:
    named = re.compile(rf"(^|[\s/\"'.]){EXPORTERS}(/|\b)")
    files = [*REPO.glob("apps/*/Dockerfile*"), *REPO.glob("packs/*/Dockerfile*"),
             *REPO.glob("compose*.yaml")]  # fmt: skip
    found = [
        f"{path.relative_to(REPO)}:{n}"
        for path in files
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if named.search(line.split("#", 1)[0])
    ]
    assert found == []


@then("every Python project's import contracts forbid the exporters")
def _() -> None:
    missing: list[str] = []
    for project in projects():
        settings = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
        linter = settings.get("tool", {}).get("importlinter", {})
        root = linter.get("root_package")
        held = any(
            c.get("type") == "forbidden"
            and root in c.get("source_modules", [])
            and EXPORTERS in c.get("forbidden_modules", [])
            for c in linter.get("contracts", [])
        )
        if not held:
            missing.append(project.name)
    assert missing == []


@then("no test of an app or package reads a file under exporters/")
def _() -> None:
    found = [
        str(path.relative_to(REPO))
        for path in sources("tests")
        if re.search(rf"[\"'/]{EXPORTERS}/", path.read_text(encoding="utf-8"))
    ]
    assert found == []
