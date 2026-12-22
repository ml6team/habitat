# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml"]
# ///
"""The stack's scope from a workspace (design note 159 §2a): its name, its environments and
the database of the first, as `NAME=value` words for the Makefile to put before compose."""

import sys
from pathlib import Path

import yaml


def main(workspace: str) -> int:
    root = Path(workspace)
    name = yaml.safe_load((root / "habitat.yaml").read_text(encoding="utf-8")).get("name", "")
    org = yaml.safe_load((root / "org.yaml").read_text(encoding="utf-8")) or {}
    found = [e["id"] for e in org.get("environments", ())]
    if not name or not found:
        print(f"{workspace}: a workspace needs a name and an environment", file=sys.stderr)
        return 1
    first = found[0].replace("-", "_")
    print(
        f"HABITAT_WORKSPACE_NAME={name} HABITAT_ENVIRONMENTS='{' '.join(found)}' "
        f"HABITAT_ENVIRONMENT={found[0]} HABITAT_ENVIRONMENT_DB=habitat_{first}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
