# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["habitat-core"]
#
# [tool.uv.sources]
# habitat-core = { path = "../packages/habitat-core", editable = true }
# ///
"""Run the registered confirmation's calibration suite (design note 170, part 5) and print
every world's rates for note 166's line and the registered confirmation side by side.

    uv run --script scripts/claim_suite.py --fresh 12 --blocks 4 --runs 500 --seed 170

The suite replays the whole adaptive policy (the lab agent's trials, its looks at held-out
work, the adoption, then the confirmation on fresh groups) in nine synthetic worlds, on
independent seeds per block. Each rate is given with its Monte Carlo standard error and its
exact 95% bounds; the targets (false claims within 5% by the upper bound, detection of 80% by
the lower bound) are judged by bounds, and a target not met is reported with the pool that
would meet it, never relaxed. It replays synthetic worlds only: no record, no stack, no
model.
"""

import argparse
import json
import time

from habitat_core.claim_suite import SuiteSpec, judged, suite, suite_lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--fresh", type=int, default=12, help="fresh groups a confirmation draws")
    parser.add_argument("--blocks", type=int, default=4, help="independent blocks of runs")
    parser.add_argument("--runs", type=int, default=500, help="experiment runs a block")
    parser.add_argument("--seed", type=int, default=170, help="the suite's seed")
    parser.add_argument("--json", action="store_true", help="print the results as JSON")
    args = parser.parse_args()
    spec = SuiteSpec(fresh=args.fresh, blocks=args.blocks, runs=args.runs, seed=args.seed)
    began = time.monotonic()
    results = suite(spec)
    took = time.monotonic() - began
    if args.json:
        print(
            json.dumps(
                {
                    "spec": spec.model_dump(mode="json"),
                    "seconds": round(took, 2),
                    "worlds": [r.model_dump(mode="json") for r in results],
                    "judged": [j.model_dump(mode="json") for r in results for j in judged(r)],
                },
                indent=2,
            )
        )
        return
    for line in suite_lines(spec, results):
        print(line)
    print(f"{len(results)} worlds, {spec.blocks} blocks of {spec.runs} runs each, {took:.1f} s")


if __name__ == "__main__":
    main()
