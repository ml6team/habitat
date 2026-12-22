"""Design note 171, part 4: the tracker's interventions, indexed by keys and never by text.
Pure.

Control computes one tracked intervention per change set from the record: its keys (agent,
lever, mechanism, the tools its plan hides or needs, the parent configuration), what its plan
predicted beside what its result observed, its status by the newest record that decided it,
its costs, and the configuration and policy it was measured under. A plan retrieves the
tracked interventions that share its keys; its words play no part (B171.8). A summary the
tracker wrote at adoption never overrides a later revert (B171.7), and a change of the
environment's policy marks earlier measurements for revalidation (B171.9).
"""

from collections.abc import Sequence
from typing import Final, Literal

from pydantic import Field

from .domain import Value
from .harness_loop import CheckLedger, gain_state
from .harness_records import EffectRange, LoopResult

TrackedStatus = Literal["refused", "provisional", "verified", "reverted", "not measured"]
REVALIDATE: Final = "revalidate: the environment's policy changed since it was measured"


class InterventionKeys(Value):
    """B171.8: what makes two interventions the same, or related: never their words."""

    agent: str = Field(min_length=1)
    lever: str = Field(min_length=1)
    mechanism: str = ""
    tools: tuple[str, ...] = ()
    parent: str = ""


class InterventionFacts(Value):
    """What the record holds of one change set, as control reads it."""

    record: str = Field(min_length=1)
    loop: int = Field(ge=1)
    keys: InterventionKeys
    predicts: str = ""
    effect: EffectRange | None = None
    result: LoopResult | None = None
    harms: tuple[str, ...] = ()
    minutes: float = Field(default=0.0, ge=0)
    tokens: int = Field(default=0, ge=0)
    counterexamples: int | None = None
    agent_digest: str = ""
    policy: str = ""


class TrackedIntervention(Value):
    """B171.7 to B171.9: one change set as the index holds it."""

    record: str
    loop: int
    keys: InterventionKeys
    status: TrackedStatus
    why: str = ""
    predicted: str = ""
    observed: str = ""
    harms: tuple[str, ...] = ()
    minutes: float = 0.0
    tokens: int = 0
    counterexamples: int | None = None
    agent_digest: str = ""
    policy: str = ""
    revalidate: str = ""

    @property
    def text(self) -> str:
        k = self.keys
        what = f"{k.lever} of {k.agent}" + (f" on {k.mechanism}" if k.mechanism else "")
        said = [
            f"learning loop {self.loop}: {what}: {self.status}"
            + (f" ({self.why})" if self.why else "")
        ]
        if self.predicted or self.observed:
            predicted, observed = self.predicted or "nothing stated", self.observed or "nothing"
            said.append(f"predicted {predicted}; observed {observed}")
        if self.harms:
            said.append(f"harms: {'; '.join(self.harms)}")
        said.append(f"{self.minutes:g} minutes, {self.tokens:,} tokens")
        if self.revalidate:
            said.append(self.revalidate)
        return "; ".join(said)


def _status(loop: int, result: LoopResult | None, ledger: CheckLedger) -> tuple[TrackedStatus, str]:
    """B171.7: the newest decision's status: a check's revert overrides an adoption."""
    if loop in ledger.reverted:
        return "reverted", dict(ledger.reverted_why).get(loop, "")
    if result is None:
        return "not measured", ""
    if result.verdict != "adopted":
        return "refused", ""
    state = gain_state(loop, result, ledger)
    if state is None:
        return "provisional", ""
    word: TrackedStatus = "verified" if state.state == "verified" else "provisional"
    return word, state.why


def _predicted(facts: InterventionFacts) -> str:
    effect = facts.effect
    rang = f"{effect.low:g} to {effect.high:g} points" if effect is not None else ""
    return ", ".join(w for w in (rang, facts.predicts) if w)


def index(
    facts: Sequence[InterventionFacts], ledger: CheckLedger, policy: str = ""
) -> tuple[TrackedIntervention, ...]:
    """B171.7, B171.9: each change set's tracked intervention, in the order given. `policy` is
    the environment's policy digest now (empty: the executor cannot say, and nothing is
    marked)."""
    found: list[TrackedIntervention] = []
    for f in facts:
        status, why = _status(f.loop, f.result, ledger)
        observed = (
            f"{f.result.gain_points:g} points on held-out cases" if f.result is not None else ""
        )
        stale = bool(policy and f.policy and f.policy != policy)
        found.append(
            TrackedIntervention(
                record=f.record, loop=f.loop, keys=f.keys, status=status, why=why,
                predicted=_predicted(f), observed=observed, harms=f.harms, minutes=f.minutes,
                tokens=f.tokens, counterexamples=f.counterexamples,
                agent_digest=f.agent_digest, policy=f.policy,
                revalidate=REVALIDATE if stale else "",
            )
        )  # fmt: skip
    return tuple(found)


def related_keys(asked: InterventionKeys, held: InterventionKeys) -> bool:
    """B171.8: the same agent, and the same lever and mechanism or a tool in common."""
    if asked.agent != held.agent:
        return False
    same = asked.lever == held.lever and asked.mechanism == held.mechanism
    return same or bool(set(asked.tools) & set(held.tools))


def related(
    asked: InterventionKeys, tracked: Sequence[TrackedIntervention]
) -> tuple[TrackedIntervention, ...]:
    """B171.8: the tracked interventions a plan's keys retrieve, newest first."""
    return tuple(t for t in reversed(tracked) if related_keys(asked, t.keys))
