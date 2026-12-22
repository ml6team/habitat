# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["habitat-core"]
#
# [tool.uv]
# exclude-newer = "2026-09-30T00:00:00Z"
#
# [tool.uv.sources]
# habitat-core = { path = "../packages/habitat-core", editable = true }
# ///
"""Join a comparison's log and its gate's log into one replay file for the stage (design note
145 §2e; the join is `habitat_core.stage_join.join_logs`).

    uv run --script scripts/stage_join.py <comparison events.jsonl> <gate events.jsonl> <out>
    make stage-join COMPARISON=... GATE=... OUT=...
"""

import sys
from pathlib import Path

from habitat_core.events import Log
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.stage_join import join_logs


def read(path: Path) -> Log:
    loaded = load(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, Loaded):
        raise SystemExit(f"{path}: {loaded}")
    return loaded.log


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(
            "usage: stage_join.py <comparison events.jsonl> <gate events.jsonl> <out>",
            file=sys.stderr,
        )
        return 2
    comparison, gate, out = (Path(a) for a in argv)
    joined = join_logs(read(comparison), read(gate))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(export_jsonl(joined), encoding="utf-8")
    print(f"wrote {out}: {len(joined)} events")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
