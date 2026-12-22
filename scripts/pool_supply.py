# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["habitat-core"]
#
# [tool.uv.sources]
# habitat-core = { path = "../packages/habitat-core", editable = true }
# ///
"""Count a τ pool's groups by fault cap and kind (design note 176, part 1b).

    uv run --script scripts/pool_supply.py
    uv run --script scripts/pool_supply.py --tau <a tau2-bench clone> --caps 1 2 3 4 5 9

Reads the domain's `tasks_full.json` and `split_tasks.json` from the clone `make tau` makes
(`.vendor/tau2-bench`, at the pinned tag). The catalogue is the `base` split; the pool is the
`full` split's other tasks. A fault's kind comes from the fixes τ requires of the tasks that
hold it alone. Reads task descriptions only: no record, no play.
"""

import argparse
import json
from pathlib import Path

from habitat_core.pool_supply import PoolTask, supply, supply_lines

REPO = Path(__file__).resolve().parents[1]


def _tasks(found: list[dict[str, object]]) -> tuple[PoolTask, ...]:
    tasks: list[PoolTask] = []
    for task in found:
        criteria = task.get("evaluation_criteria")
        actions = criteria.get("actions") if isinstance(criteria, dict) else None
        fixes = tuple(
            (str(a.get("requestor")), str(a.get("name")))
            for a in (actions if isinstance(actions, list) else [])
            if isinstance(a, dict)
        )
        tasks.append(PoolTask(id=str(task["id"]), fixes=fixes))
    return tuple(tasks)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--tau", type=Path, default=REPO / ".vendor" / "tau2-bench")
    parser.add_argument("--domain", default="telecom")
    parser.add_argument("--caps", type=int, nargs="+", default=[1, 2, 3, 4, 5, 9])
    args = parser.parse_args()
    folder = args.tau / "data" / "tau2" / "domains" / args.domain
    found = json.loads((folder / "tasks_full.json").read_text())
    splits = json.loads((folder / "split_tasks.json").read_text())
    full = set(splits["full"])
    tasks = tuple(t for t in _tasks(found) if t.id in full)
    pool = [t for t in tasks if t.id not in set(splits["base"])]
    print(f"{args.domain}: {len(pool)} tasks outside the catalogue of {len(splits['base'])}")
    for line in supply_lines(supply(tasks, splits["base"], args.caps)):
        print(line)


if __name__ == "__main__":
    main()
