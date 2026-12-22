"""Token cost and spend from the workspace's price table (design note 071). Pure.

Prices are kept per model, as the provider publishes them. A role's price is its route's
model's under a profile, or the price of the model a stand-in (the stub's models) is priced
as. An episode's cost is the agent's tokens times those prices: none, never zero, when a
role has no price. Only episodes on the `fast` profile may reach the post's tables.

Spend per role covers every model a run uses that is on record (note 093): the agent's roles
and the customer simulator's from the episodes' archives, and the simulated person's from the
attempts beside the run's log, each priced under the profile its call ran on.

A model option's route, `<role>@<option>`, is priced at the option's model under the profile
(note 099): usage recorded under it costs what that model costs, or nothing is known.

A run's spend covers every model it uses (note 100): the episodes' models, the learners' and
the environment designer's reported usage, and the sealed measurement's spend, each priced with
`priced_usd`.
"""

from collections.abc import Iterable
from typing import Final

from pydantic import Field

from .domain import Value
from .episodes import Usage
from .gateway import resolve_routes, served_routes
from .problems import Problems
from .scorecard import PersonCall
from .simulated import Attempt, attempt_usage
from .workspace import Price, PricesManifest, Route, Workspace

PUBLISHABLE: Final = frozenset({"fast"})
# The cost axis of the configuration frontier (note 123 §4) and of a comparison on a profile
# whose models carry no price (note 145, B145.1).
TOKENS_PRICED_AS_HOSTED: Final = "tokens_priced_as_hosted"
DIGITS: Final = 6


def publishable(profile: str | None) -> bool:
    """Whether episodes on `profile` may reach the post's tables and experiments."""
    return profile in PUBLISHABLE


class RolePrice(Value):
    """One role's model under a profile, the model it is priced as, and its price."""

    role: str
    model: str
    priced_as: str | None = None
    price: Price | None = None


def model_price(prices: PricesManifest | None, model: str) -> tuple[str, Price] | None:
    """The model a model is priced as (itself, or its stand-in's) and that price."""
    if prices is None:
        return None
    priced = prices.priced_as.get(model, model)
    found = prices.models.get(priced)
    return (priced, found) if found is not None else None


def role_prices(workspace: Workspace, profile: str) -> tuple[RolePrice, ...] | Problems:
    """Every declared role's model and price under `profile`, every agent role's model
    options as `<role>@<option>` (note 099) and every customer role's simulators as
    `<role>@<member>` (note 122 §2), in role order."""
    routes = resolve_routes(workspace.models, profile)
    if isinstance(routes, tuple):
        return routes
    table = workspace.models.profiles[profile]
    served: dict[str, Route] = {
        **{role: table[pattern] for role, pattern in routes.items()},
        **served_routes(workspace.models, profile),
    }
    found: list[RolePrice] = []
    for role in sorted(served):
        model = served[role].model
        priced = model_price(workspace.prices, model)
        found.append(
            RolePrice(
                role=role,
                model=model,
                priced_as=priced[0] if priced is not None and priced[0] != model else None,
                price=priced[1] if priced is not None else None,
            )
        )
    return tuple(found)


def _price_by_role(workspace: Workspace, profile: str) -> dict[str, Price | None]:
    """Each role's price; none at all when the profile does not route every role."""
    return {r.role: r.price for r in role_prices(workspace, profile) if isinstance(r, RolePrice)}


def usage_cost(usage: Usage, price: Price, per_tokens: int) -> float:
    """Uncached input, cached input and output tokens times their prices, in dollars."""
    cached = min(usage.cached_input_tokens, usage.input_tokens)
    return (
        (usage.input_tokens - cached) * price.input
        + cached * price.cached_input
        + usage.output_tokens * price.output
    ) / per_tokens


def usage_price(workspace: Workspace, profile: str, usage: Usage) -> float | None:
    """One role's tokens priced under `profile`, an option route's at the option's model
    (note 099); none without a price table or a price, never zero."""
    if workspace.prices is None:
        return None
    price = _price_by_role(workspace, profile).get(usage.role)
    if price is None:
        return None
    return round(usage_cost(usage, price, workspace.prices.per_tokens), DIGITS)


def equivalent_price(workspace: Workspace, profile: str, usage: Usage) -> float | None:
    """A role's tokens at its price, or for a local model at its hosted equivalent's (note 123
    §4): the configuration frontier's cost axis, never spend; none without either."""
    found = usage_price(workspace, profile, usage)
    if found is not None or workspace.prices is None:
        return found
    model = next((r.model for r in _role_rows(workspace, profile) if r.role == usage.role), None)
    hosted = workspace.prices.hosted_equivalents.get(model or "")
    price = workspace.prices.models.get(hosted or "")
    if price is None:
        return None
    return round(usage_cost(usage, price, workspace.prices.per_tokens), DIGITS)


def priced_as_hosted(prices: PricesManifest) -> PricesManifest:
    """The price table of the cost axis `tokens_priced_as_hosted` (note 123 §4; note 145,
    B145.1): every model without a price of its own is priced as its hosted equivalent. For a
    meter whose budgets are checked in hosted-equivalent dollars; never an episode's cost,
    which stays none on a local model (B071.4)."""
    extra = {
        model: hosted
        for model, hosted in prices.hosted_equivalents.items()
        if model_price(prices, model) is None and hosted in prices.models
    }
    if not extra:
        return prices
    return prices.model_copy(update={"priced_as": {**prices.priced_as, **extra}})


def _role_rows(workspace: Workspace, profile: str) -> tuple[RolePrice, ...]:
    rows = role_prices(workspace, profile)
    return tuple(r for r in rows if isinstance(r, RolePrice))


def priced_usd(workspace: Workspace, profile: str, usages: Iterable[Usage]) -> float | None:
    """Usage of any roles priced under `profile`, in dollars (design note 100): the sum of each
    role's price; none, never zero, when any usage has no price or there is no usage."""
    total = 0.0
    priced = False
    for usage in usages:
        found = usage_price(workspace, profile, usage)
        if found is None:
            return None
        total += found
        priced = True
    return round(total, DIGITS) if priced else None


def person_calls(
    workspace: Workspace, run_profile: str, attempts: Iterable[Attempt]
) -> tuple[PersonCall, ...]:
    """The simulated person's model calls from its attempts (note 093), each priced under the
    profile it ran on, else the run's; attempts that called no model are left out."""
    found: list[PersonCall] = []
    for attempt in attempts:
        usage = attempt_usage(attempt)
        if usage is None or attempt.usage is None:
            continue
        found.append(
            PersonCall(
                request=attempt.request,
                at=attempt.at,
                role=usage.role,
                usage=attempt.usage,
                cost_usd=usage_price(workspace, attempt.profile or run_profile, usage),
            )
        )
    return tuple(found)


def episode_cost(workspace: Workspace, profile: str, usage: Iterable[Usage]) -> float | None:
    """The agent's token cost of one episode; none when there is no usage, no price table,
    or a role in the usage has no price."""
    used = tuple(usage)
    if not used or workspace.prices is None:
        return None
    prices = _price_by_role(workspace, profile)
    total = 0.0
    for entry in used:
        price = prices.get(entry.role)
        if price is None:
            return None
        total += usage_cost(entry, price, workspace.prices.per_tokens)
    return round(total, DIGITS)


class SpendRow(Value):
    """One role's tokens over a set of episodes, and their cost when the role is priced."""

    role: str
    calls: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    throttled: int = Field(ge=0)
    usd: float | None


class Spend(Value):
    profile: str
    episodes: int = Field(ge=0)
    rows: tuple[SpendRow, ...]
    usd: float = Field(ge=0)
    unpriced: tuple[str, ...]
    publishable: bool
    # Design note 093: the simulated person's model calls among the rows.
    person_calls: int = Field(default=0, ge=0)


def spend(
    workspace: Workspace,
    profile: str,
    episodes: Iterable[tuple[Usage, ...]],
    person: Iterable[Usage] = (),
) -> Spend:
    """Spend per role over episodes' usage (the rollout's and the customer simulator's, per
    role: notes 071 and 093) and the simulated person's calls outside any episode."""
    totals: dict[str, Usage] = {}
    throttled: dict[str, int] = {}
    folded = tuple(episodes)
    calls = tuple(person)
    for usage in (*folded, calls):
        for entry in usage:
            seen = totals.get(entry.role)
            totals[entry.role] = (
                entry
                if seen is None
                else Usage(
                    role=entry.role,
                    calls=seen.calls + entry.calls,
                    input_tokens=seen.input_tokens + entry.input_tokens,
                    cached_input_tokens=seen.cached_input_tokens + entry.cached_input_tokens,
                    output_tokens=seen.output_tokens + entry.output_tokens,
                )
            )
            throttled[entry.role] = throttled.get(entry.role, 0) + (entry.throttled or 0)
    prices = _price_by_role(workspace, profile)
    per = workspace.prices.per_tokens if workspace.prices is not None else 1_000_000
    rows = tuple(
        SpendRow(
            role=role,
            calls=usage.calls,
            input_tokens=usage.input_tokens,
            cached_input_tokens=usage.cached_input_tokens,
            output_tokens=usage.output_tokens,
            throttled=throttled.get(role, 0),
            usd=round(usage_cost(usage, price, per), DIGITS) if price is not None else None,
        )
        for role, usage in sorted(totals.items())
        for price in (prices.get(role),)
    )
    return Spend(
        profile=profile,
        episodes=len(folded),
        rows=rows,
        usd=round(sum(r.usd for r in rows if r.usd is not None), DIGITS),
        unpriced=tuple(r.role for r in rows if r.usd is None),
        publishable=publishable(profile),
        person_calls=sum(u.calls for u in calls),
    )
