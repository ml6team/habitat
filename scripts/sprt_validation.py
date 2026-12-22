# /// script
# requires-python = ">=3.13"
# ///
"""Design note 154 §4: validate the sequential screen's test on the record's screens before
using it. Reads `ScreenRan` payloads (one JSON object a line, or `run<TAB>json` lines as
`psql -At` writes them), and for every screened candidate with ten asks a point:

- what the fixed ten-ask screen decided on the quality route (one-sided exact binomial on the
  discordant pairs, p < 0.05) against what the sequential test decides on the same asks in
  two rounds of five, and the asks it would have used;
- the sequential test's false-positive rate under no difference, by flipping each recorded
  discordant pair's sign at random (the record's own numbers of discordant pairs a round).

    uv run --project packages/habitat-core python scripts/sprt_validation.py screens.tsv

Nothing is written; the counts are printed.
"""

import json
import random
import sys
from math import comb

from habitat_core.lab_types import ScreenPoint
from habitat_core.screen import right
from habitat_core.sequential_screen import ROUND, decision, llr

ALPHA = 0.05
FLIPS = 2000


def upper_tail(wins: int, n: int) -> float:
    return sum(comb(n, k) for k in range(wins, n + 1)) / 2**n if n else 1.0


def rounds_of(points: list[ScreenPoint], answers: list[dict[str, object]]) -> list[list[int]]:
    """Each round's discordant pairs, +1 a win and -1 a loss, in ask order."""
    found: list[list[int]] = [[], []]
    for answer in answers:
        kind = points[int(answer["point"])].turn.kind  # type: ignore[arg-type]
        start = list(answer.get("start_classes") or [])  # type: ignore[arg-type]
        mine = list(answer.get("candidate_classes") or [])  # type: ignore[arg-type]
        for n, (theirs, ours) in enumerate(zip(start, mine, strict=False)):
            a, b = right(kind, ours), right(kind, theirs)
            if a != b:
                found[min(n // ROUND, 1)].append(1 if a else -1)
    return found


def replay(rounds: list[list[int]]) -> tuple[str, int]:
    wins = losses = 0
    for asked, pairs in enumerate(rounds, start=1):
        wins += sum(1 for p in pairs if p > 0)
        losses += sum(1 for p in pairs if p < 0)
        found = decision(wins, losses)
        if found != "continue":
            return found, asked * ROUND
    return "continue", len(rounds) * ROUND


def main(path: str) -> None:
    rng = random.Random(154)
    agree = disagree = 0
    fixed_positive = sequential_better = asks_saved = screens = 0
    flipped_better = flipped = 0
    promising = 0
    endings: dict[str, int] = {}
    with open(path, encoding="utf-8") as lines:
        found = list(lines)
    for line in found:
        text = line.split("\t", 1)[-1].split("|", 1)[-1].strip()
        if not text.startswith("{"):
            continue
        payload = json.loads(text)
        points = [ScreenPoint.model_validate(p) for p in payload.get("points", [])]
        answers = payload.get("answers", [])
        if not points or not answers or any(int(a["asks"]) != 10 for a in answers):
            continue
        screens += 1
        rounds = rounds_of(points, answers)
        wins = sum(1 for r in rounds for p in r if p > 0)
        losses = sum(1 for r in rounds for p in r if p < 0)
        fixed = bool(wins + losses) and upper_tail(wins, wins + losses) < ALPHA
        ended, asked = replay(rounds)
        endings[ended] = endings.get(ended, 0) + 1
        promising += ended == "continue" and llr(wins, losses) > 0
        fixed_positive += fixed
        sequential_better += ended == "better"
        asks_saved += 10 - asked
        if fixed == (ended == "better"):
            agree += 1
        else:
            disagree += 1
        for _ in range(FLIPS // 10):
            shuffled = [[rng.choice((1, -1)) for _ in r] for r in rounds]
            flipped += 1
            flipped_better += replay(shuffled)[0] == "better"
    print(f"screens with ten asks a point: {screens}")
    print(f"fixed ten asks positive (quality): {fixed_positive}")
    print(f"sequential better: {sequential_better}")
    print(f"agree: {agree}; disagree: {disagree}; endings after two rounds: {endings}")
    print(f"undecided after ten asks and promising (more asks to come): {promising}")
    print(f"asks a point saved by stopping after the first round: {asks_saved}")
    print(
        f"false positives under no difference (signs flipped at random): {flipped_better} of "
        f"{flipped} ({flipped_better / max(flipped, 1):.3f})"
    )


if __name__ == "__main__":
    main(sys.argv[1])
