"""The broker's checks applied to one episode (design note 108 §3). Pure.

A version 2 hook's `broker.call(tool, arguments)` crosses back from the sandbox as a frame. The
rollout reads it as a `BrokerRequest` from the plugin by artefact id, checks it with
`habitat_core.broker.broker_check` against the episode's use so far, makes an allowed call
through the same tools as the agent's own (the shell does that), and records every decision in
an audit chained to the last entry. The ledger is the episode's use and its audit; the plugin
reads only the answer: the result capped, its error flag kept, or why it was refused.
"""

from collections.abc import Mapping
from typing import cast

from habitat_core.broker import (
    AUDIT_START,
    PER_HOOK_CALL,
    Allowed,
    AuditEntry,
    BrokerRequest,
    BrokerUse,
    Decision,
    Refused,
    audit_entry,
    broker_check,
    capped,
    used,
)
from habitat_core.domain import ToolResult, ToolSpec, Value
from habitat_core.plugin_kinds import Manifest
from pydantic import JsonValue

# A hook that keeps asking after this many requests in one hook call (twice what the budget
# allows) is at fault: its requests are refused unrecorded, and the plugin is switched off.
REQUEST_LIMIT = 2 * PER_HOOK_CALL


class BrokerLedger(Value):
    """What the episode's broker has allowed so far, and every decision it made, in order."""

    use: BrokerUse = BrokerUse()
    audit: tuple[AuditEntry, ...] = ()

    @property
    def last(self) -> str:
        return self.audit[-1].digest if self.audit else AUDIT_START


def hook_started(ledger: BrokerLedger) -> BrokerLedger:
    """The ledger as a new hook call starts: its per-hook-call count back to zero."""
    return ledger.model_copy(update={"use": ledger.use.model_copy(update={"in_hook": 0})})


def asked(plugin: str, frame: JsonValue) -> tuple[BrokerRequest, Refused | None]:
    """The request a broker frame makes, and its refusal when the frame is not a tool name
    with a JSON object of arguments (the arguments check, failing closed)."""
    found = cast("dict[str, JsonValue]", frame) if isinstance(frame, dict) else {}
    tool = found.get("tool")
    arguments = found.get("arguments")
    name = tool if isinstance(tool, str) else str(tool)
    if not isinstance(arguments, dict):
        return (
            BrokerRequest(plugin=plugin, tool=name, arguments={}),
            Refused(check="arguments", reason="the arguments are not a JSON object"),
        )
    request = BrokerRequest(plugin=plugin, tool=name, arguments=arguments)
    if not isinstance(tool, str):
        return request, Refused(check="allow-list", reason="the tool is not named by text")
    return request, None


def decided(
    ledger: BrokerLedger,
    request: BrokerRequest,
    refused: Refused | None,
    *,
    session_plugins: frozenset[str],
    manifest: Manifest,
    offered: Mapping[str, ToolSpec],
) -> Decision:
    """The broker's five checks on this request, given the episode's use so far (B108.3)."""
    if refused is not None:
        return refused
    return broker_check(
        request,
        session_plugins=session_plugins,
        manifest=manifest,
        offered=offered,
        use=ledger.use,
    )


def recorded(
    ledger: BrokerLedger,
    request: BrokerRequest,
    decision: Decision,
    result: ToolResult | None = None,
) -> BrokerLedger:
    """The ledger after a decision and, when allowed, the call's result: the use counted and
    an audit entry chained to the last, with the digest of what the plugin reads."""
    content = capped(result.content) if result is not None else None
    entry = audit_entry(ledger.last, request, decision, content)
    return BrokerLedger(
        use=used(ledger.use, decision, succeeded=result is not None and not result.error),
        audit=(*ledger.audit, entry),
    )


def broker_answer(decision: Decision, result: ToolResult | None = None) -> dict[str, JsonValue]:
    """What the plugin's `broker.call` returns: the result capped with its error flag, or
    `{"refused": reason}` (note 108 §6: a refusal is a recorded decision, the plugin's to
    handle)."""
    if isinstance(decision, Allowed) and result is not None:
        return {"content": capped(result.content), "error": result.error}
    reason = decision.reason if isinstance(decision, Refused) else "the call was not made"
    return {"refused": reason}
