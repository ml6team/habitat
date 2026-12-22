"""A curriculum's variants are played, and counted (design note 102); a round learns on the
tasks that move (design note 137). Pure.

When a round's train items include variants, every minibatch holds exactly one variant, in a
seeded order that plays each variant once before any twice; the rest of the minibatch comes
from the base items, shuffled per epoch and padded as GEPA's own sampler does. Without
variants but with weights, each minibatch is a weighted draw without repeats. Otherwise the
round leaves sampling to GEPA, unchanged.
"""

import random
from collections.abc import Sequence


def _epoch(ids: Sequence[int], size: int, seed: int, epoch: int) -> list[int]:
    """One epoch of base ids: shuffled, then padded to a multiple of `size` from its start."""
    order = list(ids)
    random.Random(f"{seed}:base:{epoch}").shuffle(order)
    short = (-len(order)) % size
    return order + order[:short]


def variant_at(variant_ids: Sequence[int], seed: int, iteration: int) -> int:
    """The variant of an iteration: cycle by cycle, each a seeded order of every variant."""
    cycle, position = divmod(iteration, len(variant_ids))
    order = list(variant_ids)
    random.Random(f"{seed}:variants:{cycle}").shuffle(order)
    return order[position]


def base_at(base_ids: Sequence[int], size: int, seed: int, iteration: int) -> list[int]:
    """The base part of an iteration's minibatch, `size` ids, epoch after epoch."""
    if size == 0 or not base_ids:
        return []
    per_epoch = len(_epoch(base_ids, size, seed, 0))
    start = iteration * size
    epoch, offset = divmod(start, per_epoch)
    return _epoch(base_ids, size, seed, epoch)[offset : offset + size]


def exposure_ids(
    base_ids: Sequence[int],
    variant_ids: Sequence[int],
    minibatch: int,
    seed: int,
    iteration: int,
) -> list[int]:
    """B102.13: the ids of an iteration's minibatch, exactly one of them a variant."""
    return [
        variant_at(variant_ids, seed, iteration),
        *base_at(base_ids, minibatch - 1, seed, iteration),
    ]


def weighted_ids(weights: Sequence[float], minibatch: int, seed: int, iteration: int) -> list[int]:
    """B137.12: an iteration's minibatch, `minibatch` distinct ids drawn by weight without
    replacement (each id keyed by u ** (1 / weight), the largest keys taken), in id order."""
    draw = random.Random(f"{seed}:moving:{iteration}")
    keys = [draw.random() ** (1 / weight) for weight in weights]
    chosen = sorted(range(len(weights)), key=lambda i: keys[i], reverse=True)[:minibatch]
    return sorted(chosen)
