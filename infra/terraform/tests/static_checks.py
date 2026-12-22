# /// script
# requires-python = ">=3.12"
# ///
"""Checks that `terraform test` cannot express (design note 010).

B010.2: no module creates a service-account key. Terraform tests cannot enumerate
resource types, so this scans the configuration instead.
B010.8: `terraform fmt -check` passes, and `terraform validate` passes in every root.

Run from the repository root: `uv run infra/terraform/tests/static_checks.py`.
"""

import re
import subprocess
import sys
from pathlib import Path

TERRAFORM_DIR = Path(__file__).resolve().parents[1]
ROOTS = ("bootstrap", "envs/experiments", ".")
FORBIDDEN = re.compile(r'(resource|data)\s+"google_service_account_key"')


def tf_files() -> list[Path]:
    return [p for p in TERRAFORM_DIR.rglob("*.tf") if ".terraform" not in p.parts]


def no_service_account_keys() -> list[str]:
    return [
        f"B010.2: {path.relative_to(TERRAFORM_DIR)} declares google_service_account_key"
        for path in tf_files()
        if FORBIDDEN.search(path.read_text(encoding="utf-8"))
    ]


def run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)


def fmt_and_validate() -> list[str]:
    failures: list[str] = []
    fmt = run(["terraform", "fmt", "-check", "-recursive"], TERRAFORM_DIR)
    if fmt.returncode != 0:
        failures.append(f"B010.8: terraform fmt -check failed:\n{fmt.stdout}{fmt.stderr}")
    for root in ROOTS:
        cwd = TERRAFORM_DIR / root
        init = run(["terraform", "init", "-backend=false", "-input=false", "-no-color"], cwd)
        if init.returncode != 0:
            failures.append(f"B010.8: terraform init failed in {root}:\n{init.stderr}")
            continue
        validate = run(["terraform", "validate", "-no-color"], cwd)
        if validate.returncode != 0:
            failures.append(
                f"B010.8: terraform validate failed in {root}:\n{validate.stdout}{validate.stderr}"
            )
    return failures


def main() -> int:
    failures = no_service_account_keys() + fmt_and_validate()
    for failure in failures:
        print(failure, file=sys.stderr)
    if not failures:
        print("B010.2 and B010.8: passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
