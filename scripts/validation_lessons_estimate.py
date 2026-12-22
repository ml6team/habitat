# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Design note 096 (proposed): what share of a gate's validation pairs the proposed rule would
admit to the lesson writer, and how many validation tasks that spends per gate.

    uv run --script scripts/validation_lessons_estimate.py

A Monte Carlo over paired episodes (the incumbent's and the candidate's) on one task and seed.
Every assumption is a constant below; change one and run it again. The numbers are not
measurements: M5's live rounds replace them.
"""

import math
import random
import statistics
from collections.abc import Callable
from dataclasses import dataclass

SEED = 20261010
PAIRS = 200_000

# Success: each task's incumbent pass probability is drawn from Beta(BETA_A, BETA_B); the
# candidate shifts it by `delta` on the log-odds scale (0: no real improvement).
BETA_A, BETA_B = 2.0, 2.0
# Agent tokens per episode: log-normal, standard deviation SIGMA_TOKENS on the log scale; the two
# arms of a pair share a task and a seed, so their log tokens correlate at RHO_PAIR. A pass costs
# PASS_TOKENS more on the log scale than a fail (the agent did the work).
SIGMA_TOKENS = 0.30
RHO_PAIR = 0.5
PASS_TOKENS = 0.20
# Seconds follow tokens on the log scale with correlation RHO_SECONDS.
RHO_SECONDS = 0.8
# Judges, once calibrated: base + LIFT if passed + noise (sd JUDGE_SD), clipped to [0, 1].
JUDGE_BASE, JUDGE_LIFT, JUDGE_SD = 0.35, 0.40, 0.15
# Unwarranted handoffs per episode, independent of passing.
UNWARRANTED = 0.08

# The rule's thresholds (note 096, "How many and by how much").
COST_GAIN = 0.20  # tokens or seconds at least 20% lower
COST_LIMIT = 0.25  # more than 25% higher is worse, where both arms passed (the gate's limit)
JUDGE_GAIN = 0.10  # a judge at least 0.10 higher improves; more than 0.10 lower is worse
GROUPS_NEEDED = 2  # improved groups of success, cost, judges and people
MAX_SPENT = 0.3  # share of a department's validation tasks lessons may spend
DEPARTMENTS = {"the library desk": 7, "τ airline": 6, "τ retail or telecom": 15}


@dataclass(frozen=True, slots=True)
class Pair:
    passed: tuple[bool, bool]
    tokens: tuple[float, float]
    seconds: tuple[float, float]
    completion: tuple[float, float]
    quality: tuple[float, float]
    unwarranted: tuple[bool, bool]


def logistic(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def clip(x: float) -> float:
    return min(1.0, max(0.0, x))


def draw(rng: random.Random, delta: float, cost_effect: float) -> Pair:
    """One pair: the incumbent's episode, then the candidate's, on the same task and seed."""
    p = rng.betavariate(BETA_A, BETA_B)
    p_candidate = logistic(logit(p) + delta)
    passed = (rng.random() < p, rng.random() < p_candidate)
    shared = rng.gauss(0, 1)
    own = (rng.gauss(0, 1), rng.gauss(0, 1))
    r, s = math.sqrt(RHO_PAIR), math.sqrt(1 - RHO_PAIR)
    shift = (0.0, math.log(1 + cost_effect))
    log_tokens = tuple(
        SIGMA_TOKENS * (r * shared + s * own[i]) + PASS_TOKENS * passed[i] + shift[i]
        for i in (0, 1)
    )
    noise = math.sqrt(1 - RHO_SECONDS**2)
    log_seconds = tuple(
        RHO_SECONDS * log_tokens[i] + SIGMA_TOKENS * noise * rng.gauss(0, 1) for i in (0, 1)
    )

    def judge(ok: bool) -> float:
        return clip(JUDGE_BASE + JUDGE_LIFT * ok + rng.gauss(0, JUDGE_SD))

    return Pair(
        passed=passed,
        tokens=(math.exp(log_tokens[0]), math.exp(log_tokens[1])),
        seconds=(math.exp(log_seconds[0]), math.exp(log_seconds[1])),
        completion=(judge(passed[0]), judge(passed[1])),
        quality=(judge(passed[0]), judge(passed[1])),
        unwarranted=(rng.random() < UNWARRANTED, rng.random() < UNWARRANTED),
    )


def groups(pair: Pair, calibrated: bool) -> tuple[set[str], set[str]]:
    """The improved and the worse groups of a pair whose candidate passed (note 096)."""
    both = pair.passed[0]
    (ti, tc), (si, sc) = pair.tokens, pair.seconds
    improved: set[str] = set() if both else {"success"}
    worse: set[str] = set()
    if tc <= (1 - COST_GAIN) * ti or sc <= (1 - COST_GAIN) * si:
        improved.add("cost")
    if both and (tc > (1 + COST_LIMIT) * ti or sc > (1 + COST_LIMIT) * si):
        worse.add("cost")  # the incumbent resolved nothing otherwise: cost can only improve
    if calibrated:
        for incumbent, candidate in (pair.completion, pair.quality):
            if both and candidate - incumbent >= JUDGE_GAIN:
                improved.add("judges")  # judges add only where both arms passed
            if incumbent - candidate > JUDGE_GAIN:
                worse.add("judges")
    if pair.unwarranted[0] and not pair.unwarranted[1]:
        improved.add("people")
    if pair.unwarranted[1] and not pair.unwarranted[0]:
        worse.add("people")
    return improved, worse


def grouped(pair: Pair, calibrated: bool) -> bool:
    """The proposed rule: the candidate passed, two groups improved, none worse."""
    if not pair.passed[1]:
        return False
    improved, worse = groups(pair, calibrated)
    return not worse and len(improved) >= GROUPS_NEEDED


def one_by_one(pair: Pair, calibrated: bool) -> bool:
    """The rejected reading: each measure counts on its own (completion and quality apart, and
    the judges also on a fail-to-pass pair)."""
    if not pair.passed[1]:
        return False
    both = pair.passed[0]
    (ti, tc), (si, sc) = pair.tokens, pair.seconds
    improved = int(not both) + int(tc <= (1 - COST_GAIN) * ti or sc <= (1 - COST_GAIN) * si)
    worse = int(both and (tc > (1 + COST_LIMIT) * ti or sc > (1 + COST_LIMIT) * si))
    if calibrated:
        for incumbent, candidate in (pair.completion, pair.quality):
            improved += candidate - incumbent >= JUDGE_GAIN
            worse += incumbent - candidate > JUDGE_GAIN
    improved += pair.unwarranted[0] and not pair.unwarranted[1]
    worse += pair.unwarranted[1] and not pair.unwarranted[0]
    return worse == 0 and improved >= GROUPS_NEEDED


Rule = Callable[[Pair, bool], bool]


def share(delta: float, cost_effect: float, calibrated: bool, rule: Rule = grouped) -> float:
    rng = random.Random(SEED)
    return statistics.fmean(rule(draw(rng, delta, cost_effect), calibrated) for _ in range(PAIRS))


def main() -> None:
    effects = (
        ("no real change", 0.0, 0.0),
        ("success +1 log-odds", 1.0, 0.0),
        ("10% fewer tokens", 0.0, -0.10),
        ("both", 1.0, -0.10),
    )
    print("Share of pairs admitted (judges uncalibrated / calibrated)")
    for name, delta, cost in effects:
        grouped_shares = (share(delta, cost, False), share(delta, cost, True))
        separate = (share(delta, cost, False, one_by_one), share(delta, cost, True, one_by_one))
        print(
            f"  {name:22} grouped {grouped_shares[0]:6.1%} / {grouped_shares[1]:6.1%}"
            f"   one by one {separate[0]:6.1%} / {separate[1]:6.1%}"
        )
    print("Expected validation tasks spent per gate, one pair per task (no change / real gain)")
    for department, tasks in DEPARTMENTS.items():
        cap = math.floor(MAX_SPENT * tasks)
        for calibrated in (False, True):
            none, gain = share(0.0, 0.0, calibrated), share(1.0, -0.10, calibrated)
            judges = "calibrated" if calibrated else "uncalibrated"
            print(
                f"  {department:20} {tasks:2} tasks, judges {judges:12}: "
                f"{tasks * none:.2f} / {tasks * gain:.2f}; at most {cap} spent"
            )
    rng = random.Random(SEED)
    flips = statistics.fmean(draw(rng, 0.0, 0.0).passed == (False, True) for _ in range(PAIRS))
    print(f"Fail-to-pass flips with no real change: {flips:.1%}")


if __name__ == "__main__":
    main()
