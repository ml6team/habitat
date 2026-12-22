# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["habitat-core"]
#
# [tool.uv.sources]
# habitat-core = { path = "../packages/habitat-core", editable = true }
# ///
"""Run experiments A and B offline (design note 173) and print their tables.

    uv run --script scripts/strategy_suite.py --runs 500 --seed 173

Experiment A (and E, simulated): the existing strategy, a deterministic baseline, the new
strategy and the new strategy without its memory, at one cost schedule and candidate menu, on
six synthetic worlds with known effects, paired seeds. Experiment B: the crossing of discovered
and supplied diagnoses with generated and supplied remedies, beside a bad remedy and an
unchanged agent, for several learner rates and group counts. Seeded emulations of the rules:
no record, no stack, no model.
"""

import argparse
import json

from habitat_core.bottleneck_suite import Learners, bottleneck, crossing
from habitat_core.strategy_suite import suite, suite_lines

LEARNERS = (
    Learners(),
    Learners(diagnosis=0.2, remedy=0.9),
    Learners(diagnosis=0.9, remedy=0.2),
    Learners(groups=24),
    Learners(diagnosis=0.9, remedy=0.9),
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--runs", type=int, default=500)
    parser.add_argument("--seed", type=int, default=173)
    parser.add_argument("--json", action="store_true", help="print the results as JSON")
    args = parser.parse_args()
    a = suite(args.runs, args.seed)
    b = [(learners, crossing(learners, args.runs * 2, args.seed)) for learners in LEARNERS]
    if args.json:
        print(
            json.dumps(
                {
                    "a": [r.model_dump(mode="json") for r in a],
                    "b": [
                        {
                            "learners": learners.model_dump(mode="json"),
                            "cells": [c.model_dump(mode="json") for c in cells],
                            "reading": bottleneck(cells),
                        }
                        for learners, cells in b
                    ],
                },
                indent=2,
            )
        )
        return
    print("Experiment A (and E, simulated):")
    for line in suite_lines(a):
        print(f"  {line}")
    print("Experiment B:")
    for learners, cells in b:
        said = ", ".join(f"{c.cell} {c.verified:.1%}" for c in cells)
        print(
            f"  diagnosis right {learners.diagnosis:.0%}, remedy valid {learners.remedy:.0%}, "
            f"{learners.groups} groups: {said}; {bottleneck(cells)}"
        )


if __name__ == "__main__":
    main()
