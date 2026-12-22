"""The model view (design note 129): which model each agent's modules run on under each
profile, at what price, and which model options a profile offers them. Pure.

Routes come from `models.yaml` as the gateway resolves them (the winning pattern per role),
prices from `prices.yaml` as episodes are priced (a model's own price or its stand-in's).
"""

from .domain import Value
from .gateway import resolve_routes
from .prices import Price, model_price
from .workspace import Route, Workspace


class RouteView(Value):
    """One model a module or an option runs on, and its price per `per_tokens` tokens."""

    model: str
    backend: str
    kind: str
    reasoning_effort: str | None = None
    context_window: int | None = None
    family: str | None = None
    priced_as: str | None = None
    price: Price | None = None


class ModuleRoutes(Value):
    module: str
    role: str
    # Profile name to the route it gives the module; a profile that cannot route the role is
    # left out.
    profiles: dict[str, RouteView]


class OptionView(Value):
    name: str
    route: RouteView


class AgentModels(Value):
    agent: str
    name: str
    modules: tuple[ModuleRoutes, ...]
    # Profile name to the model options its agent roles may run on (note 099).
    options: dict[str, tuple[OptionView, ...]]


class ModelsView(Value):
    profiles: tuple[str, ...] = ()
    currency: str | None = None
    per_tokens: int | None = None
    agents: tuple[AgentModels, ...] = ()


def _route_view(workspace: Workspace, route: Route) -> RouteView:
    backend = workspace.models.backends.get(route.backend)
    priced = model_price(workspace.prices, route.model)
    return RouteView(
        model=route.model,
        backend=route.backend,
        kind=backend.kind if backend is not None else "unknown",
        reasoning_effort=route.reasoning_effort,
        context_window=route.context_window,
        family=route.family,
        priced_as=priced[0] if priced is not None and priced[0] != route.model else None,
        price=priced[1] if priced is not None else None,
    )


def model_view(workspace: Workspace) -> ModelsView:
    """Every agent's modules routed under every profile, and each profile's options."""
    models = workspace.models
    profiles = tuple(models.profiles)
    resolved = {p: resolve_routes(models, p) for p in profiles}
    agents: list[AgentModels] = []
    for agent in workspace.agents:
        modules: list[ModuleRoutes] = []
        for module in agent.modules:
            role = f"agent.{agent.id}.{module}"
            routes: dict[str, RouteView] = {}
            for profile in profiles:
                found = resolved[profile]
                if isinstance(found, tuple):
                    continue
                pattern = found.get(role)
                if pattern is not None:
                    routes[profile] = _route_view(workspace, models.profiles[profile][pattern])
            modules.append(ModuleRoutes(module=module, role=role, profiles=routes))
        options = {
            profile: tuple(
                OptionView(name=name, route=_route_view(workspace, route))
                for name, route in found.items()
            )
            for profile, found in models.options.items()
        }
        agents.append(
            AgentModels(agent=agent.id, name=agent.name, modules=tuple(modules), options=options)
        )
    prices = workspace.prices
    return ModelsView(
        profiles=profiles,
        currency=prices.currency if prices is not None else None,
        per_tokens=prices.per_tokens if prices is not None else None,
        agents=tuple(agents),
    )
