"""The exposure sampler (design note 102) and the moving-task sampler (design note 137) at
GEPA's batch-sampler seam."""

from collections.abc import Sequence
from typing import Any, Literal

from habitat_core.learning import LearnTask

from habitat_learn.core.sampler import exposure_ids, weighted_ids


class ExposureSampler:
    """GEPA's `BatchSampler`: the iteration's minibatch from `exposure_ids`. GEPA counts its
    iterations from 1 in `state.i` once an iteration starts, so the first draw is index 0."""

    def __init__(
        self, base_ids: Sequence[int], variant_ids: Sequence[int], minibatch: int, seed: int
    ) -> None:
        self.base_ids = tuple(base_ids)
        self.variant_ids = tuple(variant_ids)
        self.minibatch = minibatch
        self.seed = seed

    def next_minibatch_ids(self, loader: Any, state: Any) -> list[int]:  # noqa: ARG002
        return exposure_ids(
            self.base_ids, self.variant_ids, self.minibatch, self.seed, int(state.i)
        )


class MovingSampler:
    """GEPA's `BatchSampler`: the iteration's minibatch drawn by the items' weights (B137.12).
    GEPA counts its iterations from 1 in `state.i` once an iteration starts."""

    def __init__(self, weights: Sequence[float], minibatch: int, seed: int) -> None:
        self.weights = tuple(weights)
        self.minibatch = minibatch
        self.seed = seed

    def next_minibatch_ids(self, loader: Any, state: Any) -> list[int]:  # noqa: ARG002
        return weighted_ids(self.weights, self.minibatch, self.seed, int(state.i))


def exposure_sampler(
    items: Sequence[LearnTask], minibatch: int, seed: int
) -> ExposureSampler | MovingSampler | Literal["epoch_shuffled"]:
    """The sampler a round's train items need: the exposure sampler when any is a variant;
    else the moving-task sampler when they carry weights (design note 137); else GEPA's own,
    which shares GEPA's generator exactly as every recorded round did."""
    variants = [i for i, t in enumerate(items) if t.variant is not None]
    if not variants:
        if items and all(t.weight is not None for t in items):
            return MovingSampler([t.weight or 0.0 for t in items], minibatch, seed)
        return "epoch_shuffled"
    base = [i for i, t in enumerate(items) if t.variant is None]
    return ExposureSampler(base, variants, minibatch, seed)
