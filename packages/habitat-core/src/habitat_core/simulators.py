"""Customer simulator pools (design note 122 §2, "Part 2 as built"). Pure.

A profile declares named simulator routes (`models.yaml` `simulators`); an experiment names
its pool and its mode. Crossed: each task's member is a seeded rotation of the pool along the
registered task order, so the arm never enters (both episodes of a pair meet one simulator)
and every contiguous block of a department gives each member ⌊n/k⌋ or ⌈n/k⌉ tasks. Fixed: a
pool of one. Under a pool, a baseline condition plays repeat r on member r mod k, so any
draw finds its pair (note 119).
"""

import math
from collections.abc import Mapping, Sequence
from typing import Final, Literal, Self, cast

from pydantic import Field, ValidationError, model_validator

from .canonical import canonical_json, sha256_hex
from .domain import Value
from .draws import uniform
from .problems import Problem, Problems
from .workspace import ModelsManifest

SENSITIVE_P: Final = 0.1


class Customers(Value):
    """The customer simulator every episode of a run meets: an empty pool keeps the
    profile's own `customer.*` route."""

    pool: tuple[str, ...] = ()
    mode: Literal["fixed", "crossed"] = "fixed"

    @model_validator(mode="before")
    @classmethod
    def _default_mode(cls, data: object) -> object:
        """Crossed is the default for a pool of two or more (note 122 §2), fixed for one."""
        if not isinstance(data, dict):
            return data
        fields = cast(dict[str, object], data)
        if "mode" in fields:
            return fields
        pool = fields.get("pool") or ()
        many = isinstance(pool, (list, tuple)) and len(cast(Sequence[object], pool)) > 1
        return {**fields, "mode": "crossed" if many else "fixed"}

    @model_validator(mode="after")
    def _size(self) -> Self:
        if len(set(self.pool)) != len(self.pool):
            raise ValueError("a pool names each simulator once")
        if self.mode == "fixed" and len(self.pool) > 1:
            raise ValueError("a fixed pool holds one simulator; name one, or mode crossed")
        if self.mode == "crossed" and len(self.pool) < 2:
            raise ValueError("a crossed pool holds at least two simulators")
        return self

    @property
    def pooled(self) -> bool:
        return bool(self.pool)


def load_customers(data: object, file: str) -> Customers | Problems:
    try:
        return Customers.model_validate(data)
    except ValidationError as error:
        return tuple(
            Problem(
                code="invalid_customers",
                message=f"customers.{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
                if e["loc"]
                else f"customers: {e['msg']}",
                file=file,
                path="customers",
            )
            for e in error.errors()
        )


def customers_problems(
    customers: Customers, models: ModelsManifest, profile: str, file: str
) -> Problems:
    """B122.1: every member is a simulator the run's profile declares."""
    declared = models.simulators.get(profile, {})
    return tuple(
        Problem(
            code="unknown_simulator",
            message=f"profile {profile!r} declares no simulator {member!r}"
            + (f" (it declares {', '.join(sorted(declared))})" if declared else ""),
            file=file,
            path="customers.pool",
        )
        for member in customers.pool
        if member not in declared
    )


def _order(customers: Customers, seed: int, department: str) -> tuple[str, ...]:
    return tuple(
        sorted(customers.pool, key=lambda m: uniform(seed, "simulator-order", department, m))
    )


def draw_members(
    customers: Customers,
    seed: int,
    tasks: Sequence[str],
    repeat: int = 0,
    *,
    department: str = "",
) -> tuple[str, ...]:
    """Each task's member, in the registered order of `tasks` (B122.2, B122.3); none for a
    run without a pool."""
    if not customers.pooled:
        return ()
    order = _order(customers, seed, department)
    k = len(order)
    offset = int(uniform(seed, "simulator-offset", department) * k)
    return tuple(order[(i + offset + repeat) % k] for i in range(len(tasks)))


def draw_table(
    customers: Customers, seed: int, orders: Mapping[str, Sequence[str]]
) -> dict[str, dict[str, str]]:
    """Per department, each task's member on repeat 0."""
    return {
        department: dict(
            zip(tasks, draw_members(customers, seed, tasks, department=department), strict=True)
        )
        for department, tasks in sorted(orders.items())
        if customers.pooled
    }


def draw_digest(customers: Customers, seed: int, orders: Mapping[str, Sequence[str]]) -> str:
    """What a registration records of the draw: pool, mode, seed and every task's member."""
    content = {
        "pool": list(customers.pool),
        "mode": customers.mode,
        "seed": seed,
        "draw": draw_table(customers, seed, orders),
    }
    return "sha256:" + sha256_hex(canonical_json(content))


def condition_member(customers: Customers, repeat: int) -> str | None:
    """The member a baseline condition's repeat plays on (r mod k); none without a pool."""
    if not customers.pooled:
        return None
    return customers.pool[repeat % len(customers.pool)]


def condition_repeat(customers: Customers, member: str | None) -> int:
    """The condition's repeat on `member`, which a crossed candidate pairs with; 0 without."""
    if member is None or not customers.pooled:
        return 0
    return customers.pool.index(member)


# --- Reading the effect per simulator (B122.5, B122.19) ----------------------------------------


class MemberCounts(Value):
    """A paired effect on one member's tasks: the pairs, and the discordant ones each way."""

    member: str
    wins: int = Field(ge=0)
    losses: int = Field(ge=0)
    pairs: int = Field(ge=0)


class Sensitivity(Value):
    """Each member's effect ((wins - losses) / pairs), the homogeneity test of the members'
    win shares among discordant pairs, and whether the effect is simulator-sensitive."""

    effects: dict[str, float]
    test: Literal["fisher", "chi2", "none"]
    p: float = Field(ge=0, le=1)
    sensitive: bool


def _fisher(a: int, b: int, c: int, d: int) -> float:
    """Two-sided Fisher's exact test of [[a, b], [c, d]]: the tables with the same margins
    that are no more likely than the one observed."""
    rows, column, total = a + b, a + c, a + b + c + d

    def chance(x: int) -> float:
        return math.comb(rows, x) * math.comb(total - rows, column - x) / math.comb(total, column)

    observed = chance(a)
    low, high = max(0, column - (total - rows)), min(rows, column)
    found = sum(chance(x) for x in range(low, high + 1) if chance(x) <= observed * (1 + 1e-9))
    return min(1.0, found)


def _chi2_survival(statistic: float, df: int) -> float:
    """P(χ² with `df` degrees of freedom ≥ `statistic`), by the closed forms for whole df."""
    half = statistic / 2
    if df % 2 == 0:
        term, total = 1.0, 1.0
        for i in range(1, df // 2):
            term *= half / i
            total += term
        return min(1.0, math.exp(-half) * total)
    found = math.erfc(math.sqrt(half))
    term = math.sqrt(half) * math.exp(-half) / math.gamma(1.5)
    for i in range(1, (df + 1) // 2):
        found += term
        term *= half / (i + 0.5)
    return min(1.0, found)


def _chi2(counts: Sequence[MemberCounts]) -> float:
    wins = sum(c.wins for c in counts)
    losses = sum(c.losses for c in counts)
    total = wins + losses
    if wins == 0 or losses == 0:
        return 1.0
    statistic = 0.0
    for c in counts:
        n = c.wins + c.losses
        for observed, share in ((c.wins, wins / total), (c.losses, losses / total)):
            expected = n * share
            statistic += (observed - expected) ** 2 / expected
    return _chi2_survival(statistic, len(counts) - 1)


def simulator_sensitivity(counts: Sequence[MemberCounts]) -> Sensitivity:
    """B122.19: sensitive when two members' effects differ in sign, or when the members' win
    shares among discordant pairs differ at p ≤ 0.1: Fisher's exact test for two members, χ²
    with k - 1 degrees of freedom for more. Members without discordant pairs add nothing."""
    effects = {c.member: (c.wins - c.losses) / c.pairs if c.pairs else 0.0 for c in counts}
    tested = [c for c in counts if c.wins + c.losses > 0]
    if len(tested) < 2:
        test, p = "none", 1.0
    elif len(tested) == 2:
        first, second = tested
        test, p = "fisher", _fisher(first.wins, first.losses, second.wins, second.losses)
    else:
        test, p = "chi2", _chi2(tested)
    signs = {math.copysign(1, e) for e in effects.values() if e != 0}
    return Sensitivity(
        effects=effects,
        test=test,  # type: ignore[arg-type]
        p=round(p, 12),
        sensitive=len(signs) > 1 or p <= SENSITIVE_P,
    )
