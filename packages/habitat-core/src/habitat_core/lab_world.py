"""A synthetic world for the layer experiment's runner (design note 098, `--simulate`). Pure.

Tasks have seeded difficulty, a configuration's effects add up on the logit scale, and an
episode is a hash-drawn Bernoulli trial, so the runner's allocation and stopping can be shown
and tested in seconds, at no cost. Nothing here says anything about real models.
"""

import math
from statistics import NormalDist

from pydantic import Field

from .domain import Value
from .draws import uniform
from .lab_types import LabLayer, PanelItem, PanelRun

_NORMAL = NormalDist()

# --- The synthetic world (`--simulate`) ------------------------------------------------------


class SyntheticLayer(Value):
    """What a layer's candidates do in the synthetic world: a logit shift drawn per step from
    N(gain x decay^k, sd^2), and a factor on an episode's cost."""

    gain: float = 0.0
    sd: float = 0.2
    decay: float = 0.6
    cost_factor: float = 1.0
    round_usd: float = 0.05


class SyntheticWorld(Value):
    """A pure world for the runner (note 098): tasks with seeded difficulty, configurations
    whose effects add up on the logit scale, episodes as hash-drawn Bernoulli trials."""

    base_rate: float = Field(default=0.4, gt=0, lt=1)
    task_sd: float = Field(default=1.0, ge=0)
    episode_usd: float = Field(default=0.08, gt=0)
    episode_tokens: int = Field(default=120_000, ge=1)
    layers: dict[LabLayer, SyntheticLayer] = Field(default_factory=dict[LabLayer, SyntheticLayer])
    options: dict[str, tuple[float, float]] = Field(default_factory=dict[str, tuple[float, float]])
    # Design note 139: each attempt's logit shift by layer and attempt number (from 1), in place
    # of the layer's draw, so a test sets which branches are positive; and how a layer's
    # combination of branches adds up: its shift is the start's plus the layer's `interaction`
    # times the branches' sum (1, the default: they add; below 1 they interfere; below 0 the
    # combination comes apart).
    attempts: dict[LabLayer, tuple[float, ...]] = Field(
        default_factory=dict[LabLayer, tuple[float, ...]]
    )
    interaction: dict[LabLayer, float] = Field(default_factory=dict[LabLayer, float])
    # Design note 141: an attempt's other variants' shifts over its first, by layer.
    variants: dict[LabLayer, tuple[float, ...]] = Field(
        default_factory=dict[LabLayer, tuple[float, ...]]
    )


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


def synthetic_effect(world: SyntheticWorld, seed: int, layer: LabLayer, step: int, k: int) -> float:
    """The logit shift of a layer's candidate at its k-th step."""
    found = world.layers.get(layer, SyntheticLayer())
    u = min(max(uniform(seed, "synthetic-effect", layer, step), 1e-9), 1 - 1e-9)
    return found.gain * found.decay**k + found.sd * _NORMAL.inv_cdf(u)


def synthetic_pass(
    world: SyntheticWorld, seed: int, effect: float, config: str, item: PanelItem
) -> bool:
    difficulty = _NORMAL.inv_cdf(
        min(max(uniform(seed, "synthetic-task", item.department, item.task_id), 1e-9), 1 - 1e-9)
    )
    logit = _logit(world.base_rate) - world.task_sd * difficulty + effect
    probability = 1 / (1 + math.exp(-logit))
    return (
        uniform(seed, "synthetic-episode", config, item.department, item.task_id, item.seed)
        < probability
    )


def simulated_run(
    world: SyntheticWorld,
    seed: int,
    config: str,
    effect: float,
    cost_factor: float,
    item: PanelItem,
) -> PanelRun:
    return PanelRun(
        department=item.department,
        task_id=item.task_id,
        seed=item.seed,
        passed=synthetic_pass(world, seed, effect, config, item),
        spend_usd=round(world.episode_usd * cost_factor, 6),
        tokens=round(world.episode_tokens * cost_factor),
        seconds=60.0,
        episode_id=f"synthetic-{config[7:19]}-{item.department}-{item.task_id}-{item.seed}",
    )
