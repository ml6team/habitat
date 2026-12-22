"""The factorial (design note 105 §6): frozen candidates composed into 2^k configurations with
the baseline, and their main effects, two-way interactions and exact Shapley values from the
cells' means. Pure.

A candidate is a delta on the baseline's configuration: the fields it sets, each to a content
id or a value (`context`, `harness`, `model_options.<module>`). Candidates compose when no two
of them set the same field; a cell is the baseline with some of them applied.
"""

import itertools
import math
from collections.abc import Mapping, Sequence

from pydantic import Field

from .domain import Value
from .problems import Problem, Problems

CellMeans = Mapping[frozenset[str], float]


class Candidate(Value):
    """One layer's frozen candidate as the fields it changes on the baseline."""

    layer: str
    changes: dict[str, str] = Field(min_length=1)


class Cell(Value):
    """A configuration of the factorial: the candidates applied, in the candidates' order (none:
    the baseline), and the fields they set together."""

    layers: tuple[str, ...]
    changes: dict[str, str]


def _clashes(candidates: Sequence[Candidate]) -> Problems:
    found: list[Problem] = []
    layers = [c.layer for c in candidates]
    found.extend(
        Problem(
            code="invalid_factorial",
            message=f"two candidates for the layer {layer!r}; a factorial has one per layer",
            path=layer,
        )
        for layer in sorted({x for x in layers if layers.count(x) > 1})
    )
    for first, second in itertools.combinations(candidates, 2):
        found.extend(
            Problem(
                code="invalid_factorial",
                message=(
                    f"the {first.layer} and {second.layer} candidates both change the field "
                    f"{field!r}, so they cannot compose"
                ),
                path=field,
            )
            for field in sorted(set(first.changes) & set(second.changes))
        )
    return tuple(found)


def cells(candidates: Sequence[Candidate]) -> tuple[Cell, ...] | Problems:
    """The 2^k cells in standard order (the first candidate varies fastest): the baseline, each
    candidate alone, and every combination; refused before any episode when two candidates set
    the same field or share a layer (B105.12)."""
    clashes = _clashes(candidates)
    if clashes:
        return clashes
    built: list[Cell] = []
    for index in range(2 ** len(candidates)):
        chosen = [c for bit, c in enumerate(candidates) if index >> bit & 1]
        changes = {field: value for c in chosen for field, value in c.changes.items()}
        built.append(Cell(layers=tuple(c.layer for c in chosen), changes=changes))
    return tuple(built)


def compose(baseline: Mapping[str, str], cell: Cell) -> dict[str, str]:
    """The cell's whole configuration: the baseline's fields with the cell's changes applied."""
    return {**baseline, **cell.changes}


def _subsets(layers: Sequence[str]) -> tuple[frozenset[str], ...]:
    return tuple(
        frozenset(chosen)
        for size in range(len(layers) + 1)
        for chosen in itertools.combinations(layers, size)
    )


def _complete(layers: Sequence[str], means: CellMeans) -> None:
    missing = [s for s in _subsets(layers) if s not in means]
    if missing:
        raise ValueError(f"the factorial lacks {len(missing)} of its {2 ** len(layers)} cells")


def _contrast(layers: Sequence[str], means: CellMeans, factors: Sequence[str]) -> float:
    """The effect of a set of factors with effect coding: the sum over cells of the product of
    each factor's sign (+1 on, -1 off) times the cell's mean, over 2^(k-1)."""
    total = 0.0
    for cell in _subsets(layers):
        sign = math.prod(1 if f in cell else -1 for f in factors)
        total += sign * means[cell]
    return total / 2 ** (len(layers) - 1)


def main_effects(layers: Sequence[str], means: CellMeans) -> dict[str, float]:
    """Each layer's main effect: the mean of the cells with its candidate less the mean of the
    cells without it."""
    _complete(layers, means)
    return {layer: _contrast(layers, means, (layer,)) for layer in layers}


def interactions(layers: Sequence[str], means: CellMeans) -> dict[tuple[str, str], float]:
    """Every two-way interaction with effect coding: half the difference between one layer's
    effect with the other's candidate and without it, averaged over the remaining layers."""
    _complete(layers, means)
    return {
        (first, second): _contrast(layers, means, (first, second))
        for first, second in itertools.combinations(layers, 2)
    }


def shapley(layers: Sequence[str], means: CellMeans) -> dict[str, float]:
    """Exact Shapley values of the layers for the game whose value is a cell's mean: each
    layer's marginal gain averaged over every order in which the candidates could be added.
    They sum to the full configuration's mean less the baseline's (B105.12)."""
    _complete(layers, means)
    k = len(layers)
    values: dict[str, float] = {}
    for layer in layers:
        others = [x for x in layers if x != layer]
        total = 0.0
        for coalition in _subsets(others):
            weight = math.factorial(len(coalition)) * math.factorial(k - len(coalition) - 1)
            total += weight * (means[coalition | {layer}] - means[coalition])
        values[layer] = total / math.factorial(k)
    return values
