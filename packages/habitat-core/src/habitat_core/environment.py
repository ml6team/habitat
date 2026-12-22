"""Environment variants: what the environment layer changes, and how variants are scored
(design notes 026 to 028). Pure.

A variant reshapes one train task: setup calls replayed after reset, EnvHarness rules run
only in the sandbox, and customer settings. Its id is a content address. The base
environment is the empty variant and is never registered.
"""

import math
import random
from collections.abc import Iterable
from typing import Final, Literal

from pydantic import Field

from .artefacts import artifact_id
from .canonical import canonical_json
from .domain import ToolCall, Value

ENVIRONMENT_KIND = "environment"
BAND: tuple[float, float] = (0.3, 0.7)  # EnvHarness's DifficultyZone default
TOUCH_PATHS = 20
WALK_AWAY = "I have to go now. Goodbye."
BLOCKED = "[blocked]"

Hook = Literal["filter_action", "modify_transition", "filter_observation"]
HOOKS: tuple[Hook, ...] = ("filter_action", "modify_transition", "filter_observation")
Sampling = Literal["all", "learnability", "uniform", "hardest"]


STYLE_LIMIT: Final = 400


class CustomerVariant(Value):
    """How the customer behaves on top of the pack's own counterpart: `patience` caps the
    agent's turns (note 026); `style` is added to a model-played customer's instructions
    (note 122 §4), omitted when unset so a variant without one keeps its id."""

    patience: int | None = Field(default=None, ge=1)
    style: str | None = Field(
        default=None, min_length=1, max_length=STYLE_LIMIT, exclude_if=lambda v: v is None
    )


class EnvVariant(Value):
    department: str
    task_id: str
    setup: tuple[ToolCall, ...] = ()
    rules: str = ""
    customer: CustomerVariant = Field(default_factory=CustomerVariant)


def is_base(variant: EnvVariant) -> bool:
    customer = variant.customer
    return (
        not variant.setup
        and not variant.rules.strip()
        and customer.patience is None
        and customer.style is None
    )


def published_caveat(variant: EnvVariant | None) -> str | None:
    """B122.10: why a result on the variant is not comparable to the pack's published
    results (a changed customer style); none when it is."""
    if variant is None or variant.customer.style is None:
        return None
    return (
        "not comparable to τ's published results: the variant changes the customer's style "
        "(note 122 §4)"
    )


def variant_content(variant: EnvVariant) -> str:
    return canonical_json(variant.model_dump(mode="json"))


def variant_id(variant: EnvVariant) -> str:
    return artifact_id(ENVIRONMENT_KIND, 0, variant_content(variant))


class Touch(Value):
    """A hook changed the copy of the state it was given (note 026): refused and logged."""

    call: int = Field(ge=0)
    hook: Hook
    paths: tuple[str, ...] = Field(max_length=TOUCH_PATHS)


class HookDecision(Value):
    """What one hook decided, as data: let the call through, block it, or replace the text
    the agent sees."""

    action: Literal["pass", "block", "replace"] = "pass"
    reason: str = ""
    text: str | None = None


# --- Learnability ----------------------------------------------------------------------------


def posterior(passes: int, rollouts: int) -> tuple[float, float]:
    """Beta(1 + s, 1 + f): the uniform prior updated on s passes in n gradable rollouts."""
    if not 0 <= passes <= rollouts:
        raise ValueError("passes must lie between 0 and the number of rollouts")
    return 1.0 + passes, 1.0 + rollouts - passes


def learnability(passes: int, rollouts: int) -> float:
    """4·E[p(1-p)] under the posterior: in [0, 1], largest when half the rollouts pass."""
    a, b = posterior(passes, rollouts)
    return 4 * a * b / ((a + b) * (a + b + 1))


def posterior_mean(passes: int, rollouts: int) -> float:
    a, b = posterior(passes, rollouts)
    return a / (a + b)


def in_band(passes: int, rollouts: int, band: tuple[float, float] = BAND) -> bool:
    low, high = band
    return rollouts > 0 and low <= posterior_mean(passes, rollouts) <= high


def _beta_cf(a: float, b: float, x: float) -> float:
    """Continued fraction for the regularised incomplete beta (modified Lentz)."""
    tiny = 1e-300
    c, d = 1.0, 1.0 - (a + b) * x / (a + 1)
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        for numerator in (
            m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
            -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1)),
        ):
            d = 1.0 + numerator * d
            d = 1.0 / (d if abs(d) > tiny else tiny)
            c = 1.0 + numerator / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1.0) < 1e-12:
            break
    return h


def beta_cdf(x: float, a: float, b: float) -> float:
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    log_front = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    )
    if x < (a + 1) / (a + b + 2):
        return math.exp(log_front) * _beta_cf(a, b, x) / a
    return 1.0 - math.exp(log_front) * _beta_cf(b, a, 1 - x) / b


def beta_quantile(q: float, a: float, b: float) -> float:
    low, high = 0.0, 1.0
    for _ in range(60):
        mid = (low + high) / 2
        low, high = (mid, high) if beta_cdf(mid, a, b) < q else (low, mid)
    return (low + high) / 2


def pass_interval(passes: int, rollouts: int, mass: float = 0.8) -> tuple[float, float]:
    """The central `mass` interval of the posterior on the pass rate."""
    a, b = posterior(passes, rollouts)
    tail = (1 - mass) / 2
    return beta_quantile(tail, a, b), beta_quantile(1 - tail, a, b)


# --- Curricula and pools ---------------------------------------------------------------------


class Scored(Value):
    """One variant's evaluation, as the search and the log know it."""

    candidate: str
    task_id: str
    solvable: bool
    rollouts: int = Field(ge=0)
    passes: int = Field(ge=0)
    touches: int = Field(default=0, ge=0)
    errors: int = Field(default=0, ge=0)

    @property
    def usable(self) -> bool:
        return self.solvable and self.touches == 0 and self.errors == 0 and self.rollouts > 0

    @property
    def score(self) -> float:
        return learnability(self.passes, self.rollouts) if self.usable else 0.0


def curriculum(
    scored: Iterable[Scored], band: tuple[float, float] = BAND, keep: int = 1
) -> tuple[str, ...]:
    """Per task, the best-scoring usable variants whose posterior mean lies in the band."""
    eligible = [s for s in scored if s.usable and in_band(s.passes, s.rollouts, band)]
    by_task: dict[str, list[Scored]] = {}
    for item in eligible:
        by_task.setdefault(item.task_id, []).append(item)
    return tuple(
        item.candidate
        for task in sorted(by_task)
        for item in sorted(by_task[task], key=lambda s: (-s.score, s.candidate))[:keep]
    )


def band_distance(passes: int, rollouts: int, band: tuple[float, float] = BAND) -> float:
    """How far the posterior mean lies outside the band (0 inside it)."""
    low, high = band
    mean = posterior_mean(passes, rollouts)
    return max(low - mean, mean - high, 0.0)


def nearest_to_band(
    scored: Iterable[Scored], band: tuple[float, float] = BAND, keep: int = 1
) -> tuple[str, ...]:
    """Design note 144 §9 (B144.32): when no variant lies in the band, the `keep` usable
    variants nearest it: the most learnable first, then the posterior mean nearest the band,
    then the candidate's id. None when no variant is usable."""
    usable = [s for s in scored if s.usable]
    ranked = sorted(
        usable,
        key=lambda s: (-s.score, band_distance(s.passes, s.rollouts, band), s.candidate),
    )
    return tuple(s.candidate for s in ranked[:keep])


class PoolItem(Value):
    """A train item a context round may draw: a base task or a variant, with its pass rate
    under the seed context. Unsolvable variants carry the grader's verdict."""

    id: str
    rate: float = Field(ge=0, le=1)
    solvable: bool = True


def draw_pool(items: tuple[PoolItem, ...], rule: Sampling, size: int, seed: int) -> tuple[str, ...]:
    """Principle 4's sampling rules (note 028), deterministic for a seed."""
    ordered = sorted(items, key=lambda item: item.id)
    rng = random.Random(seed)
    if rule == "all":
        return tuple(item.id for item in ordered)
    if rule == "uniform":
        return tuple(item.id for item in rng.sample(ordered, min(size, len(ordered))))
    if rule == "hardest":
        hardest = sorted(ordered, key=lambda item: (item.solvable, item.rate, item.id))
        return tuple(item.id for item in hardest[:size])
    weighted = [(item.id, item.rate * (1 - item.rate)) for item in ordered if item.solvable]
    weighted = [(name, weight) for name, weight in weighted if weight > 0]
    picks: list[str] = []
    while weighted and len(picks) < size:
        target = rng.random() * sum(weight for _, weight in weighted)
        for index, (name, weight) in enumerate(weighted):
            target -= weight
            if target <= 0 or index == len(weighted) - 1:
                picks.append(name)
                del weighted[index]
                break
    return tuple(picks)
