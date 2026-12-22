"""Design note 170, part 5: the replay-only calibration suite over the whole adaptive policy.

The policy is simulated whole, not the last test alone. An experiment run tries a few
candidates in turn: a trial on the class's learning groups, then held-out looks at 4, 8 and
12 used groups, and a lab agent that adopts at the first look that reads favourably. Note
166's line then claims on those looks at 0.10; the registered confirmation registers the
finalist and reads it once on fresh groups with the real reading (`confirmation`) and the real
slices (`protection`). Nine worlds, each run in blocks on independent simulation seeds. Each
rate is given with its Monte Carlo standard error and its 95% Clopper-Pearson bounds, and the
targets are judged by the bounds (B170.17, B170.18). Pure: the seeds are given.

A play passes when a shared draw (the customer's seed, the same in both arms) falls below the
pass chance of the group's logit plus the arm's effect plus independent serving noise, so two
identical arms still disagree sometimes, as served models do.
"""

import hashlib
import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal, get_args

from pydantic import Field

from .claim_calibration import DETECTION_TARGET, FALSE_CLAIM_LIMIT, sign_p
from .confirmation import (
    ConfirmationRegistration,
    GroupOutcome,
    group_outcome,
    read_confirmation,
    register_confirmation,
)
from .domain import Value
from .evidence import EvaluationRegister
from .membership import default_predicate
from .protection import Slice, paired

World = Literal[
    "A/A",
    "no-effect",
    "planted-gain",
    "harm-outside-the-class",
    "gain-on-repeated-traces",
    "rare-severe-regression",
    "refusal",
    "missing-evidence",
    "stopped",
]
WORLDS: Final[tuple[World, ...]] = get_args(World)
Line = Literal["note 166's line", "registered confirmation"]
LINES: Final[tuple[Line, ...]] = get_args(Line)
# What the worlds' truth counts: a claim is false when the finalist's gain on independent
# work is at most this, and a detection when it is a claim of the planted gain.
NO_GAIN: Final = 0.0
# Note 166's line.
NOTE_166_ALPHA: Final = 0.10
# The lab runner's provider refusals that end an experiment run (B169.12).
REFUSALS_END: Final = 3
HARD_GROUPS: Final = 2


class SuiteSpec(Value):
    """The suite's design, every number a proposal: pools, candidates, looks, the worlds'
    effects on the logit scale, serving noise, and the blocks."""

    fresh: int = Field(default=12, ge=1, le=64)
    learning: int = Field(default=12, ge=2)
    used: int = Field(default=12, ge=4)
    candidates: int = Field(default=3, ge=1)
    looks: tuple[int, ...] = (4, 8, 12)
    class_share: float = 0.5
    spread: float = 2.0
    serving_noise: float = 2.0
    planted: float = 3.0
    harm_in: float = 1.5
    harm_out: float = -2.5
    missing: float = 0.4
    refusal: float = 0.2
    effect_win: float = 0.8
    blocks: int = Field(default=4, ge=1)
    runs: int = Field(default=500, ge=1)
    seed: int = 170


@dataclass(frozen=True, slots=True)
class _Candidate:
    in_class: float = 0.0
    out_class: float = 0.0
    learning_only: bool = False
    breaks_hard: bool = False
    planted: bool = False


@dataclass(frozen=True, slots=True)
class _Group:
    name: str
    logit: float
    in_class: bool
    hard: bool = False


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _candidates(world: World, spec: SuiteSpec, rng: random.Random) -> list[_Candidate]:
    null = [_Candidate() for _ in range(spec.candidates - 1)]
    match world:
        case "A/A":
            found = [_Candidate()]
        case "no-effect" | "refusal" | "missing-evidence":
            found = [_Candidate() for _ in range(spec.candidates)]
        case "planted-gain" | "stopped":
            found = [_Candidate(in_class=spec.planted, planted=True), *null]
        case "harm-outside-the-class":
            found = [_Candidate(in_class=spec.harm_in, out_class=spec.harm_out), *null]
        case "gain-on-repeated-traces":
            found = [_Candidate(in_class=spec.planted, learning_only=True), *null]
        case "rare-severe-regression":
            found = [_Candidate(in_class=spec.planted, breaks_hard=True, planted=True), *null]
    rng.shuffle(found)
    return found


def _pool(
    prefix: str, n: int, spec: SuiteSpec, rng: random.Random, *, in_class: bool, hard: int = 0
) -> list[_Group]:
    return [
        _Group(name=f"{prefix}{i}", logit=rng.gauss(0.0, spec.spread), in_class=in_class,
               hard=i < hard)
        for i in range(n)
    ]  # fmt: skip


def _effect(c: _Candidate, g: _Group, learning: bool) -> float | None:
    """The candidate's shift of the group's logit; none when it fails the group for sure."""
    if c.breaks_hard and g.hard:
        return None
    if c.learning_only and not learning:
        return 0.0
    return c.in_class if g.in_class else c.out_class


def _play(
    g: _Group, c: _Candidate, learning: bool, spec: SuiteSpec, rng: random.Random, missing: float
) -> tuple[str, str]:
    """One paired play of a group: the change's outcome and the start's, the customer's draw
    shared, the serving noise each arm's own."""
    shared = rng.random()
    effect = _effect(c, g, learning)
    change = (
        False if effect is None
        else shared < _sigmoid(g.logit + effect + rng.gauss(0.0, spec.serving_noise))
    )  # fmt: skip
    start = shared < _sigmoid(g.logit + rng.gauss(0.0, spec.serving_noise))
    said = ("pass" if change else "fail", "pass" if start else "fail")
    return (
        "ungradable" if rng.random() < missing else said[0],
        "ungradable" if rng.random() < missing else said[1],
    )


def _paired(
    g: _Group, c: _Candidate, learning: bool, spec: SuiteSpec, rng: random.Random, missing: float
) -> GroupOutcome:
    change, start = _play(g, c, learning, spec, rng, missing)
    return group_outcome(g.name, (change,), (start,))


def _truth(c: _Candidate, groups: Sequence[_Group]) -> float:
    """The finalist's expected gain in success on independent work (no learning group)."""
    if not groups:
        return 0.0
    total = 0.0
    for g in groups:
        effect = _effect(c, g, learning=False)
        total += (0.0 if effect is None else _sigmoid(g.logit + effect)) - _sigmoid(g.logit)
    return total / len(groups)


class RunOutcome(Value):
    """One simulated experiment run under one world: what each line claimed, what was true
    of the finalist in the class and outside it, and what protection read."""

    adopted: bool
    planted: bool = False
    truth: float = 0.0
    outside: float = 0.0
    breaks_hard: bool = False
    old_claim: bool = False
    new_claim: str = "nothing adopted"
    refusals: int = 0
    harm_read: bool = False
    harm_reading: str = ""
    hard_reading: str = ""
    won: int = 0
    untied: int = 0


def _registration(spec: SuiteSpec) -> ConfirmationRegistration:
    groups = [f"f{i}" for i in range(spec.fresh)]
    return register_confirmation(
        experiment="suite", experiment_run=1, parent="sha256:start", candidate="sha256:finalist",
        agents=("agent",), predicate=default_predicate(("agent",)),
        features={g: {"agent": "agent"} for g in groups}, register=EvaluationRegister(),
        cap=spec.fresh, effect_win=spec.effect_win,
    )  # fmt: skip


def _count(found: Sequence[GroupOutcome]) -> tuple[int, int, int]:
    return (
        sum(o.state == "won" for o in found), sum(o.state == "lost" for o in found),
        sum(o.state == "tied" for o in found),
    )  # fmt: skip


def run_once(
    world: World, spec: SuiteSpec, rng: random.Random, registration: ConfirmationRegistration
) -> RunOutcome:
    """One experiment run of the whole policy in `world`. The class's work: its learning
    groups (trials), its used held-out groups (the looks) and its fresh groups (the
    confirmation, selected by the class's typed predicate). The agent's other fresh work
    holds the slices: work outside the class, and the hard invariant's groups."""
    missing = spec.missing if world == "missing-evidence" else 0.0
    refusing = spec.refusal if world == "refusal" else 0.0
    candidates = _candidates(world, spec, rng)
    learning = _pool("l", spec.learning, spec, rng, in_class=True)
    used = _pool("u", spec.used, spec, rng, in_class=True)
    fresh = _pool("f", spec.fresh, spec, rng, in_class=True)
    outside = _pool("o", spec.fresh, spec, rng, in_class=False, hard=HARD_GROUPS)
    refusals = 0
    finalist: _Candidate | None = None
    old_p = 1.0
    for c in candidates:
        if refusals >= REFUSALS_END:
            break
        if rng.random() < refusing:
            refusals += 1
            continue
        trial = [_paired(g, c, True, spec, rng, missing) for g in learning[: spec.learning // 2]]
        if sum(o.state == "won" for o in trial) < sum(o.state == "lost" for o in trial):
            continue
        read: list[GroupOutcome] = []
        adopted = False
        for number, look in enumerate(spec.looks, start=1):
            if rng.random() < refusing:
                refusals += 1
                break
            for g in used[len(read) : look]:
                read.append(_paired(g, c, False, spec, rng, missing))
            won = sum(o.state == "won" for o in read)
            lost = sum(o.state == "lost" for o in read)
            last = number == len(spec.looks) or len(read) >= len(used)
            # The lab agent adopts when the rule's line would, and on its last look on any
            # lead: thin evidence is allowed, and the claim has to survive it.
            if sign_p(won, lost) <= NOTE_166_ALPHA or (last and won > lost):
                adopted, old_p = True, sign_p(won, lost)
                break
            if last:
                break
        if adopted:
            finalist = c
            break
    if finalist is None:
        return RunOutcome(adopted=False, refusals=refusals)
    truth = _truth(finalist, [*used, *fresh])
    beyond = _truth(finalist, [g for g in outside if not g.hard])
    stopped = world == "stopped"
    # Note 166's line needs a check, played at the experiment run's end: a stopped run has none.
    old_claim = not stopped and old_p <= NOTE_166_ALPHA
    known = RunOutcome(
        adopted=True, planted=finalist.planted, truth=truth, outside=beyond,
        breaks_hard=finalist.breaks_hard, old_claim=old_claim, refusals=refusals,
    )  # fmt: skip
    if stopped:
        return known.model_copy(update={"new_claim": "stopped before its look"})
    outcomes = [_paired(g, finalist, False, spec, rng, missing) for g in fresh]
    beside = [(g, _paired(g, finalist, False, spec, rng, missing)) for g in outside]
    slices = (
        paired(
            Slice(name="work outside the class", source="plan risk"),
            *_count([o for g, o in beside if not g.hard]),
        ),
        paired(
            Slice(name="a required handoff", source="plan risk", tolerance=0.0, hard=True),
            *_count([o for g, o in beside if g.hard]),
        ),
    )  # fmt: skip
    reading = read_confirmation(registration, outcomes, slices=slices)
    return known.model_copy(
        update={
            "new_claim": reading.claim, "harm_read": slices[0].reading == "harm",
            "harm_reading": slices[0].reading,
            "hard_reading": slices[1].reading, "won": reading.won,
            "untied": reading.won + reading.lost,
        }
    )  # fmt: skip


# --- The estimates -------------------------------------------------------------------------------


def _binomial_cdf(k: int, n: int, p: float) -> float:
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 0.0
    log_p, log_q = math.log(p), math.log1p(-p)
    total = 0.0
    for i in range(k + 1):
        total += math.exp(
            math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
            + i * log_p + (n - i) * log_q
        )  # fmt: skip
    return min(total, 1.0)


def clopper_pearson(k: int, n: int, level: float = 0.95) -> tuple[float, float]:
    """The exact two-sided `level` interval of a binomial rate, by bisection on its CDF."""
    if n == 0:
        return 0.0, 1.0
    tail = (1 - level) / 2

    def solve(target: float, x: int) -> float:
        low, high = 0.0, 1.0
        for _ in range(60):
            middle = (low + high) / 2
            if _binomial_cdf(x, n, middle) > target:
                low = middle
            else:
                high = middle
        return (low + high) / 2

    lower = 0.0 if k == 0 else _lower(k, n, tail)
    upper = 1.0 if k == n else solve(tail, k)
    return lower, upper


def _lower(k: int, n: int, tail: float) -> float:
    """The lower bound: the p at which P(X >= k) = tail."""
    low, high = 0.0, 1.0
    for _ in range(60):
        middle = (low + high) / 2
        if 1 - _binomial_cdf(k - 1, n, middle) < tail:
            low = middle
        else:
            high = middle
    return (low + high) / 2


class Rate(Value):
    """A rate over the suite's runs: its count, its standard error and its 95% bounds."""

    count: int = Field(ge=0)
    runs: int = Field(ge=0)
    value: float
    error: float
    lower: float
    upper: float

    @property
    def text(self) -> str:
        return (
            f"{self.value:.2%} ({self.count} of {self.runs}, standard error {self.error:.2%}, "
            f"95% bounds {self.lower:.2%} to {self.upper:.2%})"
        )


def rate(count: int, runs: int) -> Rate:
    value = count / runs if runs else 0.0
    lower, upper = clopper_pearson(count, runs)
    return Rate(
        count=count, runs=runs, value=value,
        error=math.sqrt(value * (1 - value) / runs) if runs else 0.0, lower=lower, upper=upper,
    )  # fmt: skip


class LineResult(Value):
    """One line's rates in one world: claims; false claims (no gain in the class); detections
    (a claim of the planted gain); claims that left a harm outside the class unreported; and
    claims that left a broken hard invariant unreported."""

    line: Line
    claims: Rate
    false_claims: Rate
    detections: Rate
    harm_missed: Rate
    hard_missed: Rate


class Block(Value):
    seed: int
    runs: int
    fingerprint: str


class WorldResult(Value):
    """B170.17: a world's runs, its blocks, both lines, and what else the world counts."""

    world: World
    runs: int
    blocks: tuple[Block, ...]
    lines: tuple[LineResult, ...]
    insufficient: int = 0
    stopped: int = 0
    refusals: int = 0
    harm_read: int = 0
    hard_preserved: int = 0
    hard_failures: int = 0
    adopted: int = 0
    # The registered confirmation's untied fresh groups and those won, over its readings: the
    # world's realised effect, beside the material effect the design states.
    won: int = 0
    untied: int = 0

    def line(self, name: Line) -> LineResult:
        return next(r for r in self.lines if r.line == name)


def _block_seed(spec: SuiteSpec, world: World, block: int) -> int:
    digest = hashlib.sha256(f"suite|{spec.seed}|{world}|{block}".encode()).hexdigest()
    return int(digest[:12], 16)


def run_world(world: World, spec: SuiteSpec) -> WorldResult:
    """B170.17: `spec.blocks` blocks of `spec.runs` experiment runs, each block on its own
    seed."""
    registration = _registration(spec)
    outcomes: list[RunOutcome] = []
    blocks: list[Block] = []
    for b in range(spec.blocks):
        seed = _block_seed(spec, world, b)
        rng = random.Random(seed)
        first = random.Random(seed).random()
        blocks.append(Block(seed=seed, runs=spec.runs, fingerprint=f"{first:.12f}"))
        outcomes += [run_once(world, spec, rng, registration) for _ in range(spec.runs)]
    n = len(outcomes)

    def line(name: Line) -> LineResult:
        old = name == "note 166's line"
        claimed = [o for o in outcomes if (o.old_claim if old else o.new_claim == "confirmed")]
        return LineResult(
            line=name, claims=rate(len(claimed), n),
            false_claims=rate(sum(1 for o in claimed if o.truth <= NO_GAIN), n),
            detections=rate(sum(1 for o in claimed if o.planted and o.truth > NO_GAIN), n),
            # Note 166's line reads no slice: its claims say nothing of harm or invariants.
            # An honest "inconclusive coverage" is a report; "preserved", or silence, is not.
            harm_missed=rate(
                sum(
                    1 for o in claimed
                    if o.outside < NO_GAIN and (old or o.harm_reading == "preserved")
                ),
                n,
            ),
            hard_missed=rate(
                sum(1 for o in claimed if o.breaks_hard and (old or o.hard_reading == "preserved")),
                n,
            ),
        )  # fmt: skip

    read = [o for o in outcomes if o.untied]
    return WorldResult(
        world=world, runs=n, blocks=tuple(blocks), lines=tuple(line(name) for name in LINES),
        insufficient=sum(1 for o in outcomes if o.new_claim == "insufficient evidence"),
        stopped=sum(1 for o in outcomes if o.new_claim == "stopped before its look"),
        refusals=sum(o.refusals for o in outcomes),
        harm_read=sum(1 for o in outcomes if o.harm_read),
        hard_preserved=sum(1 for o in outcomes if o.hard_reading == "preserved"),
        hard_failures=sum(1 for o in outcomes if o.hard_reading == "hard failure"),
        adopted=sum(1 for o in outcomes if o.adopted),
        won=sum(o.won for o in read), untied=sum(o.untied for o in read),
    )  # fmt: skip


class Judged(Value):
    """B170.18: a target judged by its bound."""

    world: World
    line: Line
    measure: Literal["false claims", "detection"]
    bound: float
    target: float
    met: bool

    @property
    def text(self) -> str:
        side = "upper" if self.measure == "false claims" else "lower"
        word = "met" if self.met else "not met"
        return (
            f"{self.world}, {self.line}: {self.measure}' {side} bound {self.bound:.2%} against "
            f"{self.target:.0%}: {word}"
        )


NULL_WORLDS: Final[tuple[World, ...]] = (
    "A/A", "no-effect", "harm-outside-the-class", "gain-on-repeated-traces", "missing-evidence",
    "refusal",
)  # fmt: skip
GAIN_WORLDS: Final[tuple[World, ...]] = ("planted-gain",)


def judged(result: WorldResult) -> tuple[Judged, ...]:
    """B170.18: false claims by their upper bound in every world where any claim is false,
    detection by its lower bound in the planted-gain world, for both lines."""
    found: list[Judged] = []
    for line in result.lines:
        if result.world in NULL_WORLDS:
            bound = line.false_claims.upper
            found.append(
                Judged(
                    world=result.world, line=line.line, measure="false claims", bound=bound,
                    target=FALSE_CLAIM_LIMIT, met=bound <= FALSE_CLAIM_LIMIT,
                )
            )  # fmt: skip
        if result.world in GAIN_WORLDS:
            bound = line.detections.lower
            found.append(
                Judged(
                    world=result.world, line=line.line, measure="detection", bound=bound,
                    target=DETECTION_TARGET, met=bound >= DETECTION_TARGET,
                )
            )  # fmt: skip
    return tuple(found)


def suite(spec: SuiteSpec, worlds: Sequence[World] = WORLDS) -> tuple[WorldResult, ...]:
    """B170.17: every world, both lines."""
    return tuple(run_world(world, spec) for world in worlds)


def suite_lines(spec: SuiteSpec, results: Sequence[WorldResult]) -> tuple[str, ...]:
    """The suite's report: its design, then per world each line's rates, what the world
    counts, and each target judged by its bound."""
    registration = _registration(spec)
    lines = [
        f"The calibration suite (design note 170, part 5): {spec.blocks} blocks of {spec.runs} "
        f"experiment runs a world, {spec.candidates} candidates a run, looks at "
        f"{', '.join(map(str, spec.looks))} used groups, {spec.fresh} fresh groups.",
        f"The registered design: {registration.design.text}.",
    ]
    for r in results:
        lines.append(f"{r.world}: {r.adopted} of {r.runs} runs adopted a finalist")
        for line in r.lines:
            lines.append(
                f"  {line.line}: claims {line.claims.text}; false claims "
                f"{line.false_claims.text}; detections {line.detections.text}"
                + (
                    f"; claims with the harm outside the class unreported "
                    f"{line.harm_missed.text}"
                    if r.world == "harm-outside-the-class" else ""
                )
                + (
                    f"; claims with the broken invariant unreported {line.hard_missed.text}"
                    if r.world == "rare-severe-regression" else ""
                )
            )  # fmt: skip
        extra = [
            f"insufficient evidence {r.insufficient}" if r.insufficient else "",
            f"stopped before the look {r.stopped}" if r.stopped else "",
            f"refusals of the provider {r.refusals}" if r.refusals else "",
            f"harm read outside the class {r.harm_read}" if r.harm_read else "",
            f"hard invariant preserved {r.hard_preserved}, hard failures {r.hard_failures}"
            if r.world == "rare-severe-regression"
            else "",
            # The world's realised effect on the registered confirmation's untied groups, beside
            # the material effect the design is sized for.
            f"won {r.won} of {r.untied} untied fresh groups ({r.won / r.untied:.0%})"
            if r.untied
            else "",
        ]
        shown = [e for e in extra if e]
        if shown:
            lines.append(f"  {'; '.join(shown)}")
        lines += [f"  {j.text}" for j in judged(r)]
    return tuple(lines)
