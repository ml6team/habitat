# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Run every Python project's checks: format, lint, types, import contracts, offline tests.

    uv run --script scripts/check.py            # every project
    uv run --script scripts/check.py FILE ...   # only projects containing FILEs (pre-commit)

A change to a shared package or a pack also checks every project that may depend on it.
"""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STEPS = (
    ("format", ["ruff", "format", "--check", "."]),
    ("lint", ["ruff", "check", "."]),
    ("types", ["pyright"]),
    ("contracts", ["lint-imports"]),
    ("tests", ["pytest", "-q", "-p", "no:cacheprovider"]),
)


def projects() -> list[Path]:
    found = sorted(
        p.parent
        for p in REPO.glob("*/*/pyproject.toml")
        if p.parts[-3] in ("apps", "packages", "packs")
    )
    return [*found, REPO / "checks"]


def affected(files: list[str]) -> list[Path]:
    paths = [(REPO / f).resolve() for f in files]
    own = [p for p in projects() if any(p in f.parents for f in paths)]
    if any("packages" in p.parts or "packs" in p.parts for p in paths):
        return projects()
    return own


def run(project: Path) -> bool:
    ok = True
    has_contracts = "importlinter" in (project / "pyproject.toml").read_text()
    for name, command in STEPS:
        if name == "contracts" and not has_contracts:
            continue
        if name == "types" and project.name == "checks":
            continue
        result = subprocess.run(
            ["uv", "run", "--frozen", "--project", str(project), *command],
            cwd=project,
            capture_output=True,
            text=True,
            check=False,
        )
        status = "ok" if result.returncode == 0 else "FAIL"
        print(f"  {status:4}  {name}")
        if result.returncode != 0:
            ok = False
            print((result.stdout + result.stderr)[-3000:])
    return ok


def main() -> int:
    selected = affected(sys.argv[1:]) if len(sys.argv) > 1 else projects()
    failures = []
    for project in selected:
        print(project.relative_to(REPO))
        if not run(project):
            failures.append(project.relative_to(REPO))
    if failures:
        print(f"failed: {', '.join(map(str, failures))}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
