"""Pools of held-out tasks beyond a department's catalogue, and the draws from them (design
note 104).

A pool is a named, human-owned task set a pack serves beyond a department's catalogue
(`constitution/pools.yaml`). The environment runtime lists it as task ids with their case
types, never their content. A draw from a listing is fixed before any run: stratified by case
type, cut into blocks consumed in order, and digested so every result can name it.
"""

import random
from collections import Counter
from collections.abc import Collection, Iterable
from itertools import accumulate
from typing import Literal, Self

from pydantic import Field, ValidationError, model_validator

from .canonical import canonical_json, sha256_hex
from .domain import Value
from .problems import Problem, Problems
from .splits import SplitLock, lock_digest

POOLS_FILE = "pools.yaml"
ONE_CASE_TYPE = "all"


class Pool(Value):
    """A pool in `pools.yaml`: the department whose pack serves it, the pack's task set, and
    whether the department's catalogue is kept out of it."""

    department: str
    task_set: str
    exclude_catalogue: bool = True


class PoolsManifest(Value):
    version: Literal[0]
    pools: dict[str, Pool]


class PoolTask(Value):
    """A pool task as the runtime lists it: its id and case type, never its content."""

    id: str
    case_type: str


class DrawSpec(Value):
    """A draw's seed, size and block size; the size is a whole number of blocks."""

    seed: int
    size: int = Field(gt=0)
    block: int = Field(gt=0)

    @model_validator(mode="after")
    def _whole_blocks(self) -> Self:
        if self.size % self.block:
            raise ValueError(f"size {self.size} is not a whole number of blocks of {self.block}")
        return self


class PoolDraw(Value):
    """A draw as recorded before any run: the listing's digest, the spec, and the blocks in
    the order they are consumed."""

    pool: str
    listing: str
    spec: DrawSpec
    blocks: tuple[tuple[str, ...], ...]
    digest: str


class SplitStamp(Value):
    """What a comparison's or a model frontier's result names (B104.8)."""

    split_lock: str
    draw: str


def case_type(task_id: str) -> str:
    """A τ telecom id's leading bracket: `[mms_issue]...` is `mms_issue`. An id without one
    is of the one case type `all` (design note 104)."""
    end = task_id.find("]")
    if task_id.startswith("[") and end > 1:
        return task_id[1:end]
    return ONE_CASE_TYPE


def load_pools(data: object, departments: Collection[str]) -> PoolsManifest | Problems:
    """`pools.yaml` against the workspace's departments: a pool naming a department the
    workspace lacks is refused naming both (B104.3). Whether the pack has the task set is the
    runtime's to check, since only it holds the pack."""
    try:
        manifest = PoolsManifest.model_validate(data)
    except ValidationError as error:
        return tuple(
            Problem(
                code="invalid_pools",
                message=item["msg"],
                file=POOLS_FILE,
                path=".".join(str(part) for part in item["loc"]) or None,
            )
            for item in error.errors(include_input=False, include_url=False)
        )
    problems = tuple(
        Problem(
            code="unknown_department",
            message=f"pool {name!r} names department {pool.department!r},"
            " which the workspace does not have",
            file=POOLS_FILE,
            path=f"pools.{name}.department",
        )
        for name, pool in sorted(manifest.pools.items())
        if pool.department not in departments
    )
    if problems:
        return problems
    return manifest


def listing_problems(
    name: str, pool: Pool, listing: Iterable[PoolTask], catalogue: Iterable[str]
) -> Problems:
    """What a pool may not serve (B104.3): a task listed twice, or a task of the department's
    catalogue while the pool excludes it. Each problem names the pool and the task."""
    listed = Counter(t.id for t in listing)
    excluded = set(catalogue) if pool.exclude_catalogue else set[str]()
    twice = (
        Problem(
            code="duplicate_task",
            message=f"pool {name!r} lists task {task!r} {count} times",
            path=f"pools.{name}",
        )
        for task, count in sorted(listed.items())
        if count > 1
    )
    held = (
        Problem(
            code="catalogue_task",
            message=f"pool {name!r} lists task {task!r}, which is in the catalogue",
            path=f"pools.{name}",
        )
        for task in sorted(listed)
        if task in excluded
    )
    return (*twice, *held)


def _sorted(listing: Iterable[PoolTask]) -> tuple[PoolTask, ...]:
    return tuple(sorted(listing, key=lambda t: (t.id, t.case_type)))


def listing_digest(listing: Iterable[PoolTask]) -> str:
    """The digest of a listing in any order."""
    tasks = [t.model_dump(mode="json") for t in _sorted(listing)]
    return "sha256:" + sha256_hex(canonical_json(tasks))


def _largest_remainder(counts: Counter[str], size: int) -> dict[str, int]:
    """`size` shared among case types in proportion to `counts`: each the floor of its quota,
    then one more to the largest remainders, ties broken by name."""
    total = counts.total()
    floors = {kind: size * count // total for kind, count in counts.items()}
    by_remainder = sorted(counts, key=lambda kind: (-(size * counts[kind] % total), kind))
    extra = set(by_remainder[: size - sum(floors.values())])
    return {kind: floors[kind] + (1 if kind in extra else 0) for kind in counts}


def _blocks(chosen: dict[str, list[str]], count: int) -> list[tuple[str, ...]]:
    """`count` blocks of equal size, each holding `total // count` or one more of every case
    type: the remainders go one to a block, round-robin over the case types in name order."""
    extras = tuple(kind for kind in sorted(chosen) for _ in range(len(chosen[kind]) % count))
    shares = {
        kind: [len(ids) // count + extras[k::count].count(kind) for k in range(count)]
        for kind, ids in chosen.items()
    }
    cuts = {
        kind: [
            tuple(chosen[kind][end - size : end])
            for size, end in zip(shares[kind], accumulate(shares[kind]), strict=True)
        ]
        for kind in chosen
    }
    return [tuple(task for kind in sorted(chosen) for task in cuts[kind][k]) for k in range(count)]


def draw(pool: str, listing: Iterable[PoolTask], spec: DrawSpec) -> PoolDraw | Problems:
    """`spec.size` tasks from a pool's listing, cut into blocks consumed in order (B104.6).

    - Stratified: each case type's share of the size is its quota by the largest-remainder
      method; its tasks are drawn from its listed ids, sorted, with the seed
      `<seed>:<case type>`.
    - Blocks: with n blocks, each block holds `share // n` of a case type, and the
      `share % n` left over go one to a block, round-robin over the case types in name order.
      Every block so holds its exact part of each case type rounded down or up, and since
      the size is a whole number of blocks, the same number of tasks. A case type's drawn
      tasks fill the blocks in their drawn order.
    - Seeded order: the blocks, then the tasks within each, are shuffled with the seed
      `<seed>:blocks`.

    The listing is sorted first, so its order does not matter. The digest covers the
    listing's digest, the spec and the ordered task ids (design note 104).
    """
    tasks = _sorted(listing)
    ids = Counter(t.id for t in tasks)
    if len(ids) < len(tasks):
        repeated = ", ".join(repr(task) for task, count in sorted(ids.items()) if count > 1)
        return (
            Problem(
                code="duplicate_task", message=f"pool {pool!r} lists {repeated} more than once"
            ),
        )
    if spec.size > len(tasks):
        return (
            Problem(
                code="draw_too_large",
                message=f"pool {pool!r} lists {len(tasks)} tasks, fewer than {spec.size}",
            ),
        )
    by_kind = {
        kind: [t.id for t in tasks if t.case_type == kind]
        for kind in sorted({t.case_type for t in tasks})
    }
    shares = _largest_remainder(Counter(t.case_type for t in tasks), spec.size)
    chosen = {
        kind: random.Random(f"{spec.seed}:{kind}").sample(kind_ids, shares[kind])
        for kind, kind_ids in by_kind.items()
    }
    order = random.Random(f"{spec.seed}:blocks")
    cut = _blocks(chosen, spec.size // spec.block)
    blocks = tuple(tuple(order.sample(block, len(block))) for block in order.sample(cut, len(cut)))
    listed = listing_digest(tasks)
    content = {
        "listing": listed,
        "spec": spec.model_dump(mode="json"),
        "tasks": [task for block in blocks for task in block],
    }
    return PoolDraw(
        pool=pool,
        listing=listed,
        spec=spec,
        blocks=blocks,
        digest="sha256:" + sha256_hex(canonical_json(content)),
    )


def stamp(lock: SplitLock, drawn: PoolDraw) -> SplitStamp:
    """The split lock's digest and the draw's digest, for a result to name (B104.8)."""
    return SplitStamp(split_lock=lock_digest(lock), draw=drawn.digest)
