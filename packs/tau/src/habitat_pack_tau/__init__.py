"""Habitat's τ-bench pack (design note 012): `environment`, `counterpart`, `evaluation`.

The `commerce` domain (design notes 111 and 127) holds journeys across the four companies: a
customer's agent visiting them in turn, each visit a τ task at that company's department.
"""

from collections.abc import Mapping
from typing import Literal, overload

from habitat_core.domain import ModelEndpoint
from pydantic import JsonValue

from habitat_pack_tau.commerce import CommerceEnvironment, CommerceSuite
from habitat_pack_tau.customer import TauCustomer
from habitat_pack_tau.customer import counterpart as tau_counterpart
from habitat_pack_tau.journeys import TITLES as UNITS
from habitat_pack_tau.load import DEFAULT_RETRIEVAL
from habitat_pack_tau.pack import TauEnvironment, shared
from habitat_pack_tau.pack import environment as tau_environment
from habitat_pack_tau.suite import TauSuite


# The commerce domain narrows `str` by its literal; the first match wins, as intended.
@overload
def environment(  # pyright: ignore[reportOverlappingOverload]
    domain: Literal["commerce"], options: Mapping[str, JsonValue]
) -> CommerceEnvironment: ...
@overload
def environment(domain: str, options: Mapping[str, JsonValue]) -> TauEnvironment: ...
def environment(
    domain: str, options: Mapping[str, JsonValue]
) -> TauEnvironment | CommerceEnvironment:
    if domain == "commerce":
        retrieval = str(options.get("banking_retrieval", DEFAULT_RETRIEVAL))
        companies = {c: shared(c, retrieval if c == "banking_knowledge" else DEFAULT_RETRIEVAL)
                     for c in UNITS}  # fmt: skip
        return CommerceEnvironment(options, companies)
    return tau_environment(domain, options)


def counterpart(
    pack: TauEnvironment | CommerceEnvironment,
    task_id: str,
    model: ModelEndpoint | None,
    style: str | None = None,
    notes: str | None = None,
) -> TauCustomer:
    if isinstance(pack, CommerceEnvironment):
        raise ValueError("a journey has no customer of its own: each visit has its company's")
    return tau_counterpart(pack, task_id, model, style, notes)


@overload
def evaluation(pack: TauEnvironment) -> TauSuite: ...
@overload
def evaluation(pack: CommerceEnvironment) -> CommerceSuite: ...
def evaluation(pack: TauEnvironment | CommerceEnvironment) -> TauSuite | CommerceSuite:
    if isinstance(pack, CommerceEnvironment):
        return CommerceSuite(pack)
    return TauSuite(pack)


__all__ = ["counterpart", "environment", "evaluation"]
