# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["habitat-core", "pyyaml>=6.0.2,<7"]
#
# [tool.uv.sources]
# habitat-core = { path = "../packages/habitat-core", editable = true }
# ///
"""Calibrate the layer comparison's graduation threshold in simulation (design note 105 §4) and
write it, with the simulation's settings and digest, to a constitution's `comparison.yaml`.

    uv run --script scripts/calibrate_comparison.py \\
        examples/commerce-demo/constitution/comparison.yaml \\
        --block 10 --cap 200 --futility 0.1 --candidates 4 --discordance 0.28 \\
        --worlds 20000 --seed 1

The threshold is the smallest whose false graduation per candidate in null worlds, plus two
standard errors of the simulation, is at most the target (`habitat_core.comparison.calibrate`).
The script then checks it on fresh worlds (seed + 1) and computes the rule's rate exactly over
its states, and writes all three into the file's header. The file is human-owned: a person
reviews it and commits it. A run refuses a threshold calibrated for another block size, cap,
futility bound or number of candidates (B105.3), and a file edited by hand no longer matches
its digest.
"""

import argparse
import json
import textwrap
import time
from decimal import Decimal
from pathlib import Path

import yaml
from habitat_core.comparison import (
    CALIBRATION_TARGET,
    Calibration,
    Exact,
    Simulated,
    calibrate,
    calibrated_rule,
    exact_design,
    load_calibration,
    simulate_design,
)

CONVENTIONAL = 0.975
SUMMARY = "Calibrate the layer comparison's graduation threshold (design note 105 §4)."


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=SUMMARY)
    parser.add_argument("path", type=Path, help="the comparison.yaml to write")
    parser.add_argument("--block", type=int, default=10)
    parser.add_argument("--cap", type=int, default=200)
    parser.add_argument("--futility", type=float, default=0.1)
    parser.add_argument("--candidates", type=int, default=4)
    parser.add_argument("--discordance", type=float, default=0.28)
    parser.add_argument("--worlds", type=int, default=20_000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--target", type=float, default=CALIBRATION_TARGET)
    parser.add_argument(
        "--proposal",
        default="",
        help="a sentence the header starts with, for a file written as a proposal for review",
    )
    return parser.parse_args()


def scalar(value: object) -> str:
    """A YAML scalar that reads back as the same value: floats in plain decimals (PyYAML reads
    `1e-05` as a string), strings as JSON."""
    if isinstance(value, bool) or value is None:
        return json.dumps(value)
    if isinstance(value, float):
        return format(Decimal(repr(value)), "f")
    if isinstance(value, int):
        return str(value)
    return json.dumps(value)


def percent(rate: float) -> str:
    return f"{100 * rate:.2f}%"


def comment(*paragraphs: str) -> str:
    """Paragraphs as a YAML comment, wrapped at 100 columns; a paragraph of lines starting with
    "- " stays a list."""
    blocks: list[str] = []
    for paragraph in paragraphs:
        items = paragraph.split("\n- ")
        lines = [
            textwrap.fill(
                item if i == 0 else f"- {item}",
                width=98,
                initial_indent="# ",
                subsequent_indent="#   " if i else "# ",
            )
            for i, item in enumerate(items)
        ]
        blocks.append("\n".join(lines))
    return "\n#\n".join(blocks) + "\n"


def header(
    found: Calibration,
    fresh: Simulated,
    conventional: Simulated,
    exact: Exact,
    seconds: float,
    proposal: str = "",
) -> str:
    paths = found.null_worlds * found.candidates
    return comment(
        (f"{proposal} " if proposal else "")
        + "Human-owned. The layer comparison's graduation threshold (design note 105 §4), "
        "calibrated in simulation by scripts/calibrate_comparison.py; a person reviews it and "
        "commits it. A run refuses a threshold calibrated for another block size, cap, futility "
        "bound or number of candidates (B105.3), and a file edited by hand no longer matches "
        "its digest: run the script again to change it.",
        f"The rule: after each block of {found.block} held-out tasks a candidate graduates "
        "when P(it wins a discordant pair with probability above 1/2), under a uniform prior, "
        "reaches the threshold. It stops for futility when the predictive probability of "
        f"graduating by the cap of {found.cap} tasks is below {found.futility}, and ends "
        f"inconclusive at the cap. The futility estimate takes {found.samples} draws seeded by "
        "`seed`, and a run reuses them.",
        f"Null worlds: {found.null_worlds} worlds of {found.candidates} candidates, {paths} "
        f"candidate paths, seed {found.seed}. A task is discordant with probability "
        f"{found.discordance}, the disagreement of identical arms, and each arm "
        "wins a discordant pair with probability 1/2, whatever the tasks' difficulties. The "
        "threshold is the smallest value at which the rule changes whose false graduation per "
        f"candidate, plus two standard errors, is at most {percent(found.target)}.",
        "Results, false graduation per candidate:"
        f"\n- calibration worlds: {percent(found.false_graduation)} (standard error "
        f"{percent(found.error)});"
        f"\n- {fresh.worlds} fresh worlds (seed {fresh.seed}): {percent(fresh.graduated)} "
        f"(standard error {percent(fresh.error)}), {fresh.mean_tasks:.1f} tasks per candidate "
        "on average;"
        f"\n- exactly, over the rule's states: {percent(exact.graduated)} (probability below "
        f"the floor {exact.pruned:.1e});"
        f"\n- the conventional {CONVENTIONAL} on the fresh worlds: "
        f"{percent(conventional.graduated)}.",
        "For comparison.3 reports about 0.992 per candidate (research 03: looks every "
        "10 tasks from 30, a cap of 150 or 200, 300 futility draws) and 0.996 for a family-wise "
        "5% over four. Here looks start at the first block, which adds looks and so raises the "
        "threshold. The target is per candidate: the family is Holm's at the claim (note 105 "
        f"§5). Calibration and checks took {seconds:.0f} s.",
    )


def main() -> None:
    args = arguments()
    started = time.monotonic()
    design = {
        "block": args.block,
        "cap": args.cap,
        "futility": args.futility,
        "discordance": args.discordance,
    }
    found = calibrate(
        **design,
        candidates=args.candidates,
        worlds=args.worlds,
        seed=args.seed,
        target=args.target,
    )
    fresh_worlds = {
        "worlds": args.worlds,
        "candidates": args.candidates,
        "seed": args.seed + 1,
        "futility_seed": found.seed,
    }
    fresh = simulate_design(found.threshold, **design, **fresh_worlds)
    conventional = simulate_design(CONVENTIONAL, **design, **fresh_worlds)
    exact = exact_design(calibrated_rule(found), discordance=args.discordance)
    seconds = time.monotonic() - started
    body = "".join(f"{key}: {scalar(value)}\n" for key, value in found.model_dump().items())
    args.path.write_text(
        header(found, fresh, conventional, exact, seconds, args.proposal) + body,
        encoding="utf-8",
    )
    reloaded = load_calibration(yaml.safe_load(args.path.read_text()), args.path.name)
    if not isinstance(reloaded, Calibration) or reloaded != found:
        raise SystemExit(f"{args.path} does not read back as the calibration: {reloaded}")
    print(
        f"{args.path}: threshold {found.threshold} "
        f"(calibration {percent(found.false_graduation)}, fresh {percent(fresh.graduated)}, "
        f"exact {percent(exact.graduated)}, 0.975 gives {percent(conventional.graduated)}) "
        f"in {seconds:.0f} s"
    )


if __name__ == "__main__":
    main()
