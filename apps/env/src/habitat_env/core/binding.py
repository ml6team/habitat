"""Who calls a session's tools, and whether the session takes the call (design note 076). Pure.

The gateway names the caller from the key it verified (`habitat-agent`, the key's role) and
proves the call came through it with its own credential (`habitat-gateway`). A session
opened for an agent takes tool calls only from that agent as the gateway attests it; a
session opened for nobody (a person's seat, the grader's gold play) only calls that did not
come through the gateway.
"""

import hmac
from collections.abc import Mapping

from habitat_core.domain import Value

from habitat_env.core.session import Refusal

AGENT_HEADER = "habitat-agent"
GATEWAY_HEADER = "habitat-gateway"


class Caller(Value):
    """`attested`: the call carried the gateway's credential. `agent`: the verified key's
    role (`agent.<id>`) as the gateway named it; meaningless unless attested."""

    attested: bool
    agent: str | None = None


UNATTESTED = Caller(attested=False)


def caller_of(headers: Mapping[str, str], token: str | None) -> Caller | Refusal:
    """The caller a request's headers attest. A credential that is not the gateway's is
    refused, never read as no credential. Without a token the runtime attests nobody."""
    lowered = {k.lower(): v for k, v in headers.items()}
    presented = lowered.get(GATEWAY_HEADER)
    if token is None or presented is None:
        return UNATTESTED
    if not hmac.compare_digest(presented.encode(), token.encode()):
        return Refusal(reason="the call carries a credential that is not the gateway's credential")
    return Caller(attested=True, agent=lowered.get(AGENT_HEADER))


def role_of(agent: str) -> str:
    return f"agent.{agent}"


def admit_caller(bound: str | None, caller: Caller) -> Refusal | None:
    """Why a session must not take this caller's call, or None."""
    if bound is None:
        if caller.attested:
            return Refusal(reason="this session is not open to agents through the gateway")
        return None
    if not caller.attested:
        return Refusal(reason="this session takes tool calls only through the gateway")
    if caller.agent != role_of(bound):
        return Refusal(reason="this session belongs to another agent")
    return None
