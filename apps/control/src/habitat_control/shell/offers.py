"""What an agent's sessions offer, from the env runtime, and its context window (design note
065): what a harness profile's tool names and retrieval are checked against before any
episode runs.
"""

from collections.abc import Callable
from functools import cache

import httpx
from habitat_core.envelope import DepartmentOffer, SessionOffers, context_window, needs_sessions
from habitat_core.harness import RETRIEVALS, HarnessProfile
from habitat_core.workspace import AgentManifest
from pydantic import BaseModel, ConfigDict

from habitat_control.shell.runner import EpisodeError, Settings
from habitat_control.shell.services import Registry

# The offers for a profile, fetched only when its settings name tools or choose a retrieval.
Offers = Callable[[HarnessProfile], SessionOffers | None]


class _Offer(BaseModel):
    """The env runtime's answer (`GET /departments/{department}/offer`)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    retrieval: str | None
    retrievals: tuple[str, ...]
    tools: tuple[str, ...]
    policy_chars: int


def _ask(http: httpx.Client, env_url: str, department: str, retrieval: str | None) -> _Offer:
    params = {"retrieval": retrieval} if retrieval is not None else {}
    response = http.get(f"{env_url}/departments/{department}/offer", params=params)
    if response.status_code >= 400:
        raise EpisodeError(
            f"what {department}'s sessions offer could not be read "
            f"({response.status_code}): {response.text[:200]}"
        )
    return _Offer.model_validate(response.json())


def session_offers(
    http: httpx.Client, services: Registry, settings: Settings, agent: AgentManifest
) -> SessionOffers:
    """Every department of the agent on its own setup and on each variant its pack offers that
    a profile can choose, and the window of the agent's resolve route in the run's profile."""
    env_url = services.services["env"].url
    offers: list[DepartmentOffer] = []
    for department in agent.badges:
        own = _ask(http, env_url, department, None)
        offers.append(
            DepartmentOffer(department=department, tools=own.tools, policy_chars=own.policy_chars)
        )
        for variant in own.retrievals:
            if variant not in RETRIEVALS:
                continue
            found = _ask(http, env_url, department, variant)
            offers.append(
                DepartmentOffer.model_validate(
                    {
                        "department": department,
                        "retrieval": found.retrieval,
                        "tools": found.tools,
                        "policy_chars": found.policy_chars,
                    }
                )
            )
    window = context_window(
        settings.workspace.models, settings.profile, f"agent.{agent.id}.resolve"
    )
    return SessionOffers(offers=tuple(offers), context_window=window)


def offers_for(
    settings: Settings,
    agent: AgentManifest,
    services: Registry,
    client: Callable[[], httpx.Client] | None = None,
) -> Offers:
    """The offers on demand: read once, and only for a profile whose settings need them."""
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(120, connect=10)))

    @cache
    def read() -> SessionOffers:
        with connect() as http:
            return session_offers(http, services, settings, agent)

    def offers(profile: HarnessProfile) -> SessionOffers | None:
        return read() if needs_sessions(profile.settings) else None

    return offers


def live_offers(settings: Settings, agent: AgentManifest) -> Offers:
    """The offers from the running services, which are required only when a profile needs
    them (a person's proposal outside a round)."""
    from habitat_control.shell import services as supervisor

    def offers(profile: HarnessProfile) -> SessionOffers | None:
        if not needs_sessions(profile.settings):
            return None
        try:
            running = supervisor.require(settings.data_dir)
        except supervisor.ServiceError as error:
            raise EpisodeError(
                f"checking the profile's tool names and retrieval needs the env runtime: {error}"
            ) from error
        return offers_for(settings, agent, running)(profile)

    return offers
