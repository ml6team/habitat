"""The values the baseline condition's, the comparison's and the model frontier's events carry
(design notes 105, 106 and 119). Pure.

Kept apart from the modules that fold and decide (`baseline`, `comparison`, `frontier`), so
`habitat_core.events` can name these types without importing the folds.
"""

from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from .domain import Value

# --- The baseline condition (design note 119) ----------------------------------------------

# Why a person adopted a version: an experiment's candidates taken in, a new scan of the
# environment, or earlier content adopted again (a rollback is a new version, note 119).
BaselineReason = Literal["incorporate", "new_scan", "rollback"]
# Design note 134: who made a version no person adopted.
BaselineSource = Literal["generated", "extracted"]
ConditionPart = Literal["selection", "held_out"]
ItemOutcome = Literal["pass", "fail", "ungradable"]
# What a change of a fingerprint field does (note 119): re-derive from stored data, ask a
# person, or nothing.
ChangeClass = Literal["re-derive", "ask", "ignore"]
DerivationKind = Literal["reprice", "refold", "regrade"]


class RoleTokens(Value):
    """One role's calls and tokens by class in an episode, as stored for re-pricing."""

    role: str
    calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    # The model versions the provider returned for this role's calls, first seen first.
    returned_models: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)


# --- The layer comparison (design note 105) ------------------------------------------------

ArmDecision = Literal["graduated", "futile", "inconclusive"]
ClaimKind = Literal["gain", "as_good_cheaper", "none"]


class ComparisonPair(Value):
    """One held-out task of a block: a candidate's episode and the condition's paired one."""

    layer: str
    department: str
    task_id: str
    candidate_episode: str
    candidate_passed: bool
    condition_episode: str
    condition_passed: bool
    candidate_usd: float | None = None
    condition_usd: float | None = None
    # Design note 122 §2: the simulator pool's member both episodes met; none without a pool.
    member: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 145 (B145.4): whether the task's gold makes a write, which only the grader
    # knows (its gold state differs from the episode's start); none when the record does not
    # say, and omitted then, so recorded pairs keep their hashes.
    write_required: bool | None = Field(default=None, exclude_if=lambda v: v is None)


class ComparisonClaim(Value):
    """What the comparison says of one layer's candidate: a claim, or an estimate only."""

    layer: str
    kind: ClaimKind
    decision: ArmDecision | None = None
    tasks: int = Field(default=0, ge=0)
    wins: int = Field(default=0, ge=0)
    losses: int = Field(default=0, ge=0)
    gain: float | None = None
    low: float | None = None
    high: float | None = None
    p_raw: float | None = None
    p_adjusted: float | None = None
    drift_tolerance: float | None = None
    confirm_concurrently: bool = False
    # The expected cost per case (note 106) at the registered values and at each sensitivity
    # value, by name ("registered", "h_low", ...), in euros.
    utility: dict[str, float] = Field(default_factory=dict[str, float])
    text: str = ""
    # Design note 122 §2 (B122.5): the effect per simulator member, the homogeneity test's p
    # and whether the claim is simulator-sensitive; omitted without a pool.
    per_simulator: dict[str, float] = Field(
        default_factory=dict[str, float], exclude_if=lambda v: not v
    )
    simulator_p: float | None = Field(default=None, exclude_if=lambda v: v is None)
    simulator_sensitive: bool = Field(default=False, exclude_if=lambda v: not v)


# --- The model frontier (design note 106) --------------------------------------------------

DropReason = Literal["probability", "dominated"]
# Why a role's search stopped: no arm uncertain after a batch that dropped nothing, one arm
# left, the selection tasks spent, or the budget.
FrontierStop = Literal["settled", "one_arm", "tasks", "budget"]


class FrontierOutcome(Value):
    """One arm on one task of a batch."""

    arm: str
    task_id: str
    episode_id: str
    passed: bool
    cost_usd: float | None = None
    handoffs: int = Field(default=0, ge=0)


class HRange(Value):
    """The values of h, in euros, at which an arm has the least expected cost: from `low` up
    to but not including `high`; `high` none: without bound."""

    low: float = Field(ge=0)
    high: float | None = None

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.high is not None and not self.low < self.high:
            raise ValueError("an h-range ends above where it starts")
        return self


Document = dict[str, JsonValue]
