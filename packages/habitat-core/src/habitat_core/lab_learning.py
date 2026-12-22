"""Layer runs that learn (design note 131): the relative frontier gain a change is adopted on,
the probe sweep's adoption, what a round searches, the environment step's targets, and what a
chained iteration carries over from the one before it. Pure.

A change is judged on the Pareto frontier of panel pass rate against cost per episode
(dollars when priced; seconds and tokens when not). Its relative frontier gain is the volume
it adds to the incumbent's dominated box, with the reference at quality 0 and twice the
incumbent's cost, relative to the incumbent's own volume: zero for a dominated change, the
relative pass-rate gain at equal cost, the relative saving at equal quality.
"""

import math
import statistics
from collections.abc import Mapping, Sequence

from .canonical import canonical_json, sha256_hex
from .draws import uniform
from .events import EpisodeCompleted, EpisodeGraded, EpisodeStarted, LabStepped, Log
from .lab import PROMOTED, LabPolicy, LabSpec, LabState, lab_state, posterior, unpriced
from .lab_types import (
    LAB_LAYERS,
    Carried,
    CarriedPiece,
    FrontierGain,
    LabConfig,
    LabFrontierPoint,
    LabLayer,
    Paired,
    PanelItem,
    Piece,
    Prior,
    SettledOption,
    StepOutcome,
    TaskRate,
)

# The reference cost, as a multiple of the incumbent's: a change that doubles a cost adds no
# volume (design note 131 §6).
REFERENCE_COST = 2.0
REJECTED: frozenset[StepOutcome] = frozenset({"no_gain", "regressed"})
PIECES: tuple[Piece, ...] = ("option", "harness", "context")

# --- The frontier ----------------------------------------------------------------------------


def _axes(paired: Paired) -> list[tuple[str, float | None, float | None]]:
    c, i = paired.candidate, paired.incumbent
    if unpriced(paired):
        return [
            ("seconds per episode", c.seconds_per_episode, i.seconds_per_episode),
            ("tokens per episode", c.tokens_per_episode, i.tokens_per_episode),
        ]
    return [("dollars per episode", c.usd_per_episode, i.usd_per_episode)]


def relative_frontier_gain(
    q_candidate: float, q_incumbent: float, costs: Sequence[float], floor: float
) -> float:
    """The volume the candidate adds to the incumbent's, relative to the incumbent's: `costs`
    are the candidate's, each divided by the incumbent's (B131.10)."""
    volume = q_candidate * math.prod(max(0.0, REFERENCE_COST - c) for c in costs)
    overlap = min(q_candidate, q_incumbent) * math.prod(
        max(0.0, REFERENCE_COST - max(1.0, c)) for c in costs
    )
    return max(0.0, volume - overlap) / max(q_incumbent, floor)


def frontier_gain(paired: Paired, policy: LabPolicy, rule: StepOutcome) -> FrontierGain:
    """A step's frontier evidence: eligible when note 098's rule promoted it (`rule`) and it
    is not dominated (B131.11)."""
    axes = [
        (name, c, i) for name, c, i in _axes(paired) if c is not None and i is not None and i > 0
    ]
    ratios = [c / i for _, c, i in axes]
    gain = relative_frontier_gain(
        paired.candidate.rate, paired.incumbent.rate, ratios, policy.min_gain
    )
    return FrontierGain(
        axes=tuple(name for name, _, _ in axes),
        candidate=LabFrontierPoint(
            rate=paired.candidate.rate, costs={name: round(c, 6) for name, c, _ in axes}
        ),
        incumbent=LabFrontierPoint(
            rate=paired.incumbent.rate, costs={name: round(i, 6) for name, _, i in axes}
        ),
        gain=round(gain, 6),
        eligible=rule in PROMOTED and gain > 0,
        rule=rule,
    )


def frontier_text(found: FrontierGain) -> str:
    axes = ", ".join(found.axes) or "no cost axis"
    return f"relative frontier gain {found.gain:+.2f} (pass rate against {axes})"


def pending_adoption(
    state: LabState, policy: LabPolicy
) -> tuple[LabStepped, tuple[str, ...]] | None:
    """B131.12: once every layer has probed or stopped, the eligible probe with the largest
    relative frontier gain (ties: the layers' order), and the ranking; none under stepwise
    adoption, after the sweep's adoption, or with nothing eligible."""
    if policy.adoption != "frontier" or any(s.phase == "adopt" for s in state.steps):
        return None
    if any(mine.steps == 0 and mine.stopped is None for mine in state.layers.values()):
        return None
    eligible = [
        s
        for s in state.steps
        if s.outcome == "eligible" and s.frontier is not None and s.candidate is not None
    ]
    if not eligible:
        return None

    def gain(step: LabStepped) -> float:
        return step.frontier.gain if step.frontier is not None else 0.0

    ranked = sorted(
        eligible,
        key=lambda s: (-gain(s), LAB_LAYERS.index(s.layer) if s.layer != "baseline" else -1),
    )
    best = ranked[0]
    return best, (
        f"adopted: {best.layer}'s relative frontier gain {gain(best):+.2f}, the largest of "
        f"{len(ranked)} eligible probe(s) against the same incumbent",
        "ranking: " + ", ".join(f"{s.layer} {gain(s):+.2f}" for s in ranked),
    )


# --- What a round searches -------------------------------------------------------------------


def ordered_components(
    available: Sequence[str], named: Sequence[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """B131.7: the named components that run, in the spec's order, and those left out because
    they do not run; without names, every available one in its own order."""
    if not named:
        return tuple(available), ()
    return (
        tuple(c for c in named if c in available),
        tuple(c for c in named if c not in available),
    )


# --- The environment step's targets ----------------------------------------------------------


def train_rates(log: Log, context: str) -> dict[tuple[str, str], TaskRate]:
    """Each base train task's graded episodes under `context` in the run, and its passes."""
    started: dict[str, tuple[str, str]] = {}
    tally: dict[tuple[str, str], tuple[int, int]] = {}
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted() as e if (
                e.split == "train"
                and e.environment is None
                and e.context == context
                and e.episode_id is not None
            ):
                started[e.episode_id] = (e.department, e.task_id)
            case EpisodeGraded() as g if g.episode_id in started and g.outcome in ("pass", "fail"):
                key = started[g.episode_id]
                passes, graded = tally.get(key, (0, 0))
                tally[key] = (passes + (g.outcome == "pass"), graded + 1)
            case _:
                pass
    return {
        key: TaskRate(department=key[0], task_id=key[1], passes=p, graded=n)
        for key, (p, n) in sorted(tally.items())
    }


# --- Design note 137: rounds learn on tasks that move ----------------------------------------

# B137.12: no task is drawn never; a task never played weighs (1 x 1) / 2^2.
MOVE_FLOOR = 0.02


def train_evidence(log: Log) -> dict[tuple[str, str], tuple[int, int]]:
    """Each base train task's passes and graded episodes in the run, under any context: a
    task's difficulty is mostly its own."""
    started: dict[str, tuple[str, str]] = {}
    tally: dict[tuple[str, str], tuple[int, int]] = {}
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted() as e if (
                e.split == "train" and e.environment is None and e.episode_id is not None
            ):
                started[e.episode_id] = (e.department, e.task_id)
            case EpisodeGraded() as g if g.episode_id in started and g.outcome in ("pass", "fail"):
                key = started[g.episode_id]
                passes, graded = tally.get(key, (0, 0))
                tally[key] = (passes + (g.outcome == "pass"), graded + 1)
            case _:
                pass
    return dict(sorted(tally.items()))


def add_evidence(
    *found: Mapping[tuple[str, str], tuple[int, int]],
) -> dict[tuple[str, str], tuple[int, int]]:
    total: dict[tuple[str, str], tuple[int, int]] = {}
    for evidence in found:
        for key, (passes, graded) in evidence.items():
            p, n = total.get(key, (0, 0))
            total[key] = (p + passes, n + graded)
    return dict(sorted(total.items()))


def move_weight(passes: int, graded: int) -> float:
    """B137.12: how much a task's outcome varies, `(passes + 1)(fails + 1) / (graded + 2)^2`,
    at least `MOVE_FLOOR`."""
    fails = graded - passes
    return max(MOVE_FLOOR, (passes + 1) * (fails + 1) / (graded + 2) ** 2)


def move_weights(
    keys: Sequence[tuple[str, str]], evidence: Mapping[tuple[str, str], tuple[int, int]]
) -> dict[tuple[str, str], float]:
    """B138.30: each task's move weight from its evidence, and a task never played the median
    of the played tasks' weights, not the most a weight can be (note 137 §5 gave it 0.25, so
    early in a loop the draw favoured tasks nobody had seen fail or pass); without any played
    task every task weighs the same."""
    played = {k: move_weight(*evidence[k]) for k in keys if evidence.get(k, (0, 0))[1] > 0}
    if not played:
        return dict.fromkeys(keys, 1.0)
    unplayed = statistics.median(played.values())
    return {k: played.get(k, unplayed) for k in keys}


# --- Design note 137: what a loop's start may reuse -------------------------------------------


def reusable_episodes(
    log: Log, items: Sequence[PanelItem], config: LabConfig, *, profile: str, team: bool
) -> dict[int, tuple[str, str]]:
    """B137.3, B137.10: for each panel item, the first graded episode of the log that played
    `config` on it, as (episode id, archive digest): the item's task and seed on the
    validation split, the configuration's context, harness and model option and no other
    option, variant, journey or simulator member, on `profile`, by a team exactly when `team`
    (a team episode records its seats), graded pass or fail."""
    index = {(i.department, i.task_id, i.seed): n for n, i in enumerate(items)}
    started: dict[str, int] = {}
    teamed: dict[str, bool] = {}
    graded: list[tuple[str, str]] = []
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted() as e if (
                e.episode_id is not None
                and e.split == "validation"
                and (e.department, e.task_id, e.seed) in index
                and e.context == config.context
                and e.harness == config.harness
                and e.model_option == config.option
                and not e.model_options
                and e.environment is None
                and e.journey is None
                and e.customer_member is None
                and e.profile == profile
            ):
                started[e.episode_id] = index[(e.department, e.task_id, e.seed)]
            case EpisodeCompleted() as c if c.episode_id in started:
                teamed[c.episode_id] = bool(c.seats)
            case EpisodeGraded() as g if g.episode_id in started and g.outcome in ("pass", "fail"):
                graded.append((g.episode_id, g.trajectory))
            case _:
                pass
    # The grader's verdict is logged before the episode's completion, which holds its seats.
    found: dict[int, tuple[str, str]] = {}
    for episode, trajectory in graded:
        if teamed.get(episode) is team:
            found.setdefault(started[episode], (episode, trajectory))
    return dict(sorted(found.items()))


def choose_targets(
    train: Sequence[str],
    rates: Mapping[str, TaskRate],
    count: int,
    band: tuple[float, float],
    *,
    seed: int,
    department: str,
) -> tuple[str, ...]:
    """B131.9: failing tasks first (lowest rate first), then tasks without evidence, then too
    easy ones, then those in the band; within a group, the seeded draw of note 098."""

    def rank(task: str) -> tuple[int, float, float]:
        draw = uniform(seed, "lab-targets", department, task)
        found = rates.get(task)
        if found is None:
            return (1, 0.0, draw)
        if found.rate < band[0]:
            return (0, found.rate, draw)
        if found.rate > band[1]:
            return (2, 0.0, draw)
        return (3, 0.0, draw)

    return tuple(sorted(train, key=rank)[:count])


def target_rates(
    log: Log, context: str, department: str, carried: Carried | None
) -> dict[str, TaskRate]:
    """The evidence a step's targets are chosen on: the run's own for the incumbent's
    context, else the failing tasks the previous iteration carried (B131.17)."""
    own = {t: r for (d, t), r in train_rates(log, context).items() if d == department}
    if own or carried is None:
        return own
    return {r.task_id: r for r in carried.failing if r.department == department}


# --- What a chained iteration carries over ---------------------------------------------------


def pieces_key(config: LabConfig) -> str:
    """What a model option's verdict depends on besides the option: the context, harness and
    curriculum (B131.16)."""
    return "sha256:" + sha256_hex(
        canonical_json([config.context, config.harness, list(config.curriculum)])
    )


def settled_options(carried: Carried | None, incumbent: LabConfig) -> frozenset[str]:
    """The model options earlier iterations found no better against the incumbent's context,
    harness and curriculum."""
    if carried is None:
        return frozenset()
    key = pieces_key(incumbent)
    return frozenset(o.option for o in carried.settled if o.against == key)


def _changes(step: LabStepped, piece: Piece) -> bool:
    before, after = step.incumbent, step.candidate
    assert after is not None
    match piece:
        case "option":
            return after.option != before.option
        case "harness":
            return after.harness != before.harness
        case "context":
            return after.context != before.context or after.curriculum != before.curriculum


def _value(config: LabConfig, piece: Piece) -> str | None:
    match piece:
        case "option":
            return config.option
        case "harness":
            return config.harness
        case "context":
            return config.context


def adopted_steps(state: LabState) -> tuple[LabStepped, ...]:
    """The steps whose candidate became the incumbent, in order: promotions, and the sweep's
    adoptions under frontier adoption (an `eligible` probe is not one)."""
    return tuple(
        s
        for s in state.steps
        if s.layer != "baseline"
        and s.outcome in PROMOTED
        and s.candidate is not None
        and s.paired is not None
    )


def optimism(state: LabState, policy: LabPolicy) -> tuple[float, str]:
    """The share of the in-sample panel gain that held out of sample (§7a)."""
    adopted = adopted_steps(state)
    panel = sum(s.paired.gain for s in adopted if s.paired is not None)
    if state.measured is None:
        return policy.carry.optimism, (
            f"no sealed measurement: {policy.carry.optimism:.2f} of a panel gain is assumed to hold"
        )
    sealed = state.measured.sealed.pooled.diff
    if panel > 0:
        share = min(max(sealed / panel, 0.0), 1.0)
        return share, (
            f"the sealed gain {sealed * 100:+.0f} pts kept {share:.2f} of the panel's "
            f"{panel * 100:+.0f} pts"
        )
    held = sealed >= -policy.efficiency.margin
    return (1.0 if held else 0.0), (
        f"efficiency only: the sealed gain {sealed * 100:+.0f} pts "
        + ("held" if held else "did not hold")
    )


def carry_over(log: Log, spec: LabSpec, previous: str, iteration: int) -> Carried:
    """B131.14 to B131.17: the next iteration's start, per piece; the layers' priors; the
    settled model options; the failing train tasks of the start's context."""
    state = lab_state(log)
    planned = state.planned
    assert planned is not None, "the previous iteration was planned"
    policy = spec.policy
    before = planned.baseline
    final = state.incumbent or before
    phi, phi_reason = optimism(state, policy)
    if policy.schedule == "phases":
        # B138.19: a loop starts from the previous loop's end; every adoption was confirmed.
        phi, phi_reason = 1.0, "the phased schedule carries every confirmed adoption (note 138)"
    adopted = adopted_steps(state)
    pieces: list[CarriedPiece] = []
    start = before
    for piece in PIECES:
        if _value(final, piece) == _value(before, piece) and (
            piece != "context" or final.curriculum == before.curriculum
        ):
            continue
        gains = [
            (s.frontier.gain if s.frontier is not None else _gain(s, policy))
            for s in adopted
            if _changes(s, piece)
        ]
        compound = math.prod(1 + g for g in gains) - 1
        discounted = phi * compound
        carried = discounted >= policy.carry.min_gain or policy.schedule == "phases"
        reason = (
            f"frontier gain {compound:+.2f} over {len(gains)} adopted step(s), x{phi:.2f} for "
            f"optimism = {discounted:+.2f}: "
            + (
                "carried"
                if carried
                else f"below {policy.carry.min_gain:.2f}, the previous start's is kept"
            )
        )
        pieces.append(
            CarriedPiece(
                piece=piece,
                previous=_value(before, piece),
                final=_value(final, piece),
                gain=round(compound, 6),
                discounted=round(discounted, 6),
                carried=carried,
                reason=reason,
            )
        )
        if carried:
            update: dict[str, object] = (
                {"context": final.context, "curriculum": final.curriculum}
                if piece == "context"
                else {piece: _value(final, piece)}
            )
            start = start.model_copy(update=update)
    earlier = planned.carried
    priors: dict[LabLayer, Prior] = {}
    for layer, mine in state.layers.items():
        mean, sd = posterior(mine, policy)
        priors[layer] = Prior(
            mean=round(mean, 6), sd=round(math.sqrt(sd**2 + policy.carry.widen**2), 6)
        )
    settled = list(earlier.settled if earlier is not None else ())
    for s in state.steps:
        if s.layer == "model" and s.outcome in REJECTED and s.candidate is not None:
            option = s.candidate.option
            if option is None:
                continue
            found = SettledOption(option=option, against=pieces_key(s.incumbent), outcome=s.outcome)
            if found not in settled:
                settled.append(found)
    band = spec.layers.environment.kept_band if spec.layers.environment is not None else (0.3, 0.7)
    rates = train_rates(log, start.context)
    failing = tuple(r for r in rates.values() if r.rate < band[0])
    if not rates and earlier is not None and start.context == before.context:
        failing = earlier.failing
    return Carried(
        previous=previous,
        iteration=iteration,
        start=start,
        pieces=tuple(pieces),
        optimism=round(phi, 6),
        optimism_reason=phi_reason,
        priors=priors,
        settled=tuple(settled),
        failing=failing,
    )


def _gain(step: LabStepped, policy: LabPolicy) -> float:
    """A stepwise run's adopted step has no frontier record: its gain from its panel."""
    assert step.paired is not None
    return frontier_gain(step.paired, policy, step.outcome).gain
