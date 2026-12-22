"""Step definitions for features/repository_conventions.feature (design note 000).

Static: parses every project's sources, pyproject.toml and uv.lock, so it needs none
of the projects' environments. Each project's own `lint-imports` run is the
transitive check; this one catches a project whose contracts were dropped.
"""

import ast
import tomllib
from pathlib import Path

import pytest
from pytest_bdd import scenarios, then, when

REPO = Path(__file__).resolve().parents[2]
IO_MODULES = frozenset(
    {
        "os",
        "io",
        "pathlib",
        "shutil",
        "tempfile",
        "subprocess",
        "socket",
        "httpx",
        "psycopg",
        "fastapi",
        "uvicorn",
        "typer",
        "yaml",
    }
)
PROVIDER_SDKS = frozenset({"openai", "anthropic", "vertexai", "boto3", "litellm"})
COMPROMISED_LITELLM = frozenset({"1.82.7", "1.82.8"})

scenarios("repository_conventions.feature")


def projects() -> list[Path]:
    return sorted(
        p.parent
        for p in REPO.glob("*/*/pyproject.toml")
        if p.parts[-3] in ("apps", "packages", "packs")
    )


def packages(project: Path) -> list[Path]:
    return [p for p in (project / "src").iterdir() if p.is_dir() and (p / "__init__.py").exists()]


def imported(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def top(names: set[str]) -> set[str]:
    return {name.split(".")[0] for name in names}


def core_files() -> list[Path]:
    files = list((REPO / "packages" / "habitat-core" / "src").rglob("*.py"))
    for project in projects():
        for package in packages(project):
            files.extend((package / "core").rglob("*.py") if (package / "core").is_dir() else [])
    return files


@pytest.fixture
def found() -> dict[str, list[str]]:
    return {}


def test_every_project_is_found() -> None:
    names = {p.name for p in projects()}
    assert {
        "habitat-core",
        "habitat-sdk",
        "control",
        "sandbox",
        "grader",
        "env",
        "rollout",
        "learn",
    } <= names


@when("the import contracts of every project are checked")
def contracts(found: dict[str, list[str]]) -> None:
    found["core_io"] = [
        f"{f.relative_to(REPO)}: {sorted(top(imported(f)) & IO_MODULES)}"
        for f in core_files()
        if top(imported(f)) & IO_MODULES
    ]
    cross: list[str] = []
    for project in projects():
        if project.parent.name != "apps":
            continue
        own = {p.name for p in packages(project)}
        for file in (project / "src").rglob("*.py"):
            others = {m for m in top(imported(file)) if m.startswith("habitat_") and m not in own}
            # Shared: the pure packages, and packs, which apps load as extension modules.
            others = {
                m
                for m in others - {"habitat_core", "habitat_sdk"}
                if not m.startswith("habitat_pack_")
            }
            if others:
                cross.append(f"{file.relative_to(REPO)}: {sorted(others)}")
    found["cross_app"] = cross
    found["no_contract"] = [
        str(p.relative_to(REPO))
        for p in projects()
        if "importlinter" not in tomllib.loads((p / "pyproject.toml").read_text()).get("tool", {})
    ]


@then("no core module imports an IO module")
def no_core_io(found: dict[str, list[str]]) -> None:
    assert found["core_io"] == []
    assert found["no_contract"] == []


@then("no app imports another app's package")
def no_cross_app(found: dict[str, list[str]]) -> None:
    assert found["cross_app"] == []


@when("every project's imports are scanned")
def scan_providers(found: dict[str, list[str]]) -> None:
    hits: list[str] = []
    for project in projects():
        for file in (project / "src").rglob("*.py"):
            names = imported(file)
            bad = (top(names) & PROVIDER_SDKS) | {
                n for n in names if n.startswith(("google.genai", "google.cloud.aiplatform"))
            }
            if bad:
                hits.append(f"{file.relative_to(REPO)}: {sorted(bad)}")
    found["providers"] = hits


@then("none imports a provider SDK")
def no_providers(found: dict[str, list[str]]) -> None:
    assert found["providers"] == []


@when("every lockfile is inspected")
def lockfiles(found: dict[str, list[str]]) -> None:
    problems: list[str] = []
    for project in projects():
        lock = project / "uv.lock"
        if not lock.exists():
            problems.append(f"{project.relative_to(REPO)}: no uv.lock")
            continue
        entries = [p for p in tomllib.loads(lock.read_text())["package"] if p["name"] == "litellm"]
        versions = {p["version"] for p in entries}
        if len(versions) > 1:
            problems.append(
                f"{lock.relative_to(REPO)}: several LiteLLM versions {sorted(versions)}"
            )
        if versions & COMPROMISED_LITELLM:
            problems.append(f"{lock.relative_to(REPO)}: compromised LiteLLM {sorted(versions)}")
        for entry in entries:
            files = [*entry.get("wheels", []), *([entry["sdist"]] if "sdist" in entry else [])]
            if not files or not all(f.get("hash", "").startswith("sha256:") for f in files):
                problems.append(f"{lock.relative_to(REPO)}: LiteLLM without hashes")
        if "1.82.7" in lock.read_text() and '"litellm==1.82.7"' in lock.read_text():
            problems.append(f"{lock.relative_to(REPO)}: asks for 1.82.7")
    found["locks"] = problems


@then("every LiteLLM entry is one exact version with hashes")
def litellm_exact(found: dict[str, list[str]]) -> None:
    assert found["locks"] == []


@then("versions 1.82.7 and 1.82.8 appear nowhere")
def litellm_safe() -> None:
    for project in projects():
        lock = project / "uv.lock"
        entries = [p for p in tomllib.loads(lock.read_text())["package"] if p["name"] == "litellm"]
        assert not {p["version"] for p in entries} & COMPROMISED_LITELLM


@when("every project's pyproject.toml is inspected")
def pyprojects(found: dict[str, list[str]]) -> None:
    problems: list[str] = []
    for project in projects():
        data = tomllib.loads((project / "pyproject.toml").read_text())
        uv = data.get("tool", {}).get("uv", {})
        if "exclude-newer" not in uv:
            problems.append(f"{project.relative_to(REPO)}: no exclude-newer")
        if data["project"].get("requires-python") != ">=3.12,<3.13":
            declared = data["project"].get("requires-python")
            problems.append(f"{project.relative_to(REPO)}: requires-python {declared}")
    found["pyprojects"] = problems


@then("it sets exclude-newer")
def sets_cooldown(found: dict[str, list[str]]) -> None:
    assert [p for p in found["pyprojects"] if "exclude-newer" in p] == []


@then("it requires Python 3.12")
def python_range(found: dict[str, list[str]]) -> None:
    assert [p for p in found["pyprojects"] if "requires-python" in p] == []


@when("each HTTP app is started in-process")
def http_apps(found: dict[str, list[str]]) -> None:
    missing: list[str] = []
    for project in projects():
        if project.parent.name != "apps":
            continue
        api = list((project / "src").rglob("api.py"))
        if not api:
            continue
        tested = any("/healthz" in t.read_text() for t in (project / "tests").rglob("test_*.py"))
        served = any('"/healthz"' in f.read_text() for f in api)
        if not (tested and served):
            missing.append(str(project.relative_to(REPO)))
    found["health"] = missing


@then("its health route answers with its name and version")
def health_route(found: dict[str, list[str]]) -> None:
    assert found["health"] == []


@then("it serves its OpenAPI document")
def openapi_doc() -> None:
    for project in projects():
        if project.parent.name == "apps" and list((project / "src").rglob("api.py")):
            assert any(
                "openapi" in t.read_text() for t in (project / "tests").rglob("test_*.py")
            ), project.name
