"""The verification map's values (design note 145 §3): shapes only.

For each kind of decision an agent makes, the map says the cheapest check that would have
caught its failures. `habitat_core.verification` holds the logic (the fold over a run's graded
episodes, the exact binomial bounds, the recommendation); the shell assembles its input from
the event log and the episodes' archives, and writes `<run>/verification-map.json`, which the
frontend reads through the mirror of these shapes in `web/src/floor/contract.ts`.

A tier the record does not hold is "not measured", never zero (note 145 §8.5): the judges are
off in layer runs and comparisons, so their tier is not measured there.
"""

from typing import Final, Literal

from pydantic import Field

from .domain import Value

# Note 145 §2f: the five kinds of decision, for the map's rows and the stage's cards. An
# environment maps each of its tools to one in `constitution/verification.yaml`.
DecisionKind = Literal["read", "reversible_write", "irreversible_write", "hand_over", "final_reply"]
DECISION_KINDS: Final[tuple[DecisionKind, ...]] = (
    "read",
    "reversible_write",
    "irreversible_write",
    "hand_over",
    "final_reply",
)

# Note 145 §3a: the tiers, cheapest first. `none` is no check at all; the other three are the
# checks whose flags the record may hold.
VerificationTier = Literal["none", "programmatic", "judge", "person"]
CheckTier = Literal["programmatic", "judge", "person"]
TIERS: Final[tuple[VerificationTier, ...]] = ("none", "programmatic", "judge", "person")
CHECK_TIERS: Final[tuple[CheckTier, ...]] = ("programmatic", "judge", "person")

# Note 145 §3b: one recommendation per row. The last is the default when a row has too few
# decisions to bound its failure rate (B145.17).
Recommendation = Literal["none", "programmatic", "judge", "person", "person_not_enough_evidence"]

# Whether a tier flagged a graded episode before the grader did. `not_measured`: the record
# holds no signal of that tier for the episode.
Flag = Literal["flagged", "quiet", "not_measured"]

# A risk class's name, human-owned (`verification.yaml`); the defaults are `reversible` and
# `irreversible` (note 145, default 3).
RiskClass = str
MAP_VERSION: Final = 0


# --- constitution/verification.yaml (human-owned) ------------------------------------------


class RiskPolicy(Value):
    """One risk class: the share of a row's decisions that may fail unchecked."""

    tolerance: float = Field(gt=0, lt=1)


class ToolPolicy(Value):
    """One tool of a department: its decision kind and its risk class (B145.19: a tool
    without one is refused by validation)."""

    kind: DecisionKind
    risk: RiskClass
    # Track C's addition: the tool's own title, from its description in the environment, for
    # the map's rows (`VerificationRow.title`); none shows the tool's name.
    title: str | None = None


class DepartmentPolicy(Value):
    """A department's tools, and the risk classes of the two decisions that are no tool of
    the pack: a hand-over to a person and the reply that ends the case."""

    tools: dict[str, ToolPolicy] = Field(default_factory=dict[str, ToolPolicy])
    hand_over: RiskClass
    final_reply: RiskClass


class VerificationPolicy(Value):
    """`constitution/verification.yaml`: a tolerance per risk class and a risk class per tool.
    No learner reads or writes it (B145.20). `minimum_decisions` is a floor under the bound's
    own answer: a row with fewer decisions is "a person, not enough evidence" whatever its
    counts."""

    version: Literal[0]
    risk_classes: dict[RiskClass, RiskPolicy] = Field(min_length=1)
    departments: dict[str, DepartmentPolicy] = Field(default_factory=dict[str, DepartmentPolicy])
    minimum_decisions: int = Field(default=1, ge=1)
    # The completion judge's score below which the judge tier counts as having flagged.
    judge_threshold: float = Field(default=0.5, ge=0, le=1)


# --- The fold's input: one graded episode --------------------------------------------------


class DecisionMade(Value):
    """One decision of a graded episode: its kind, its tool (none for a final reply), and the
    agent's action number in the episode, from 1."""

    kind: DecisionKind
    tool: str | None = None
    action: int = Field(ge=1)


class DecisionFailed(Value):
    """The decision the grader located as the episode's failure: one that was made and is
    wrong (`action` is its number), or one that was due and never made (`missing`)."""

    kind: DecisionKind
    tool: str | None = None
    missing: bool = False
    action: int | None = Field(default=None, ge=1)


class EpisodeFlags(Value):
    """What each tier said of the episode before the grader did. Programmatic: a write the
    verifier stopped, a call a rule blocked, a middleware that changed what happened, an ending
    the harness cut off. Judge: the completion judge's score below its threshold. Person: a
    hand-over or a review that asked for rework. `programmatic_tools` names the tools a veto
    or a blocked call was about, when the record says."""

    programmatic: Flag = "not_measured"
    judge: Flag = "not_measured"
    person: Flag = "not_measured"
    programmatic_tools: tuple[str, ...] = ()
    # Track C's addition (note 145 §3): the episode ended early by a rule of the harness or the
    # record (`habitat_core.episodes.PREMATURE`): a programmatic flag on the case's outcome, so
    # it flags a missing decision or the final reply, never a wrong decision that was made.
    premature: bool = False


class GradedEpisodeChecks(Value):
    """One graded episode as the map's fold reads it: where it played, what the grader found,
    the decisions made in it, the located failure (none on a pass, or on a fail the grader
    could not locate) and each tier's flag."""

    episode_id: str
    department: str
    agent: str
    passed: bool
    decisions: tuple[DecisionMade, ...] = ()
    failure: DecisionFailed | None = None
    flags: EpisodeFlags = EpisodeFlags()


# --- The map -------------------------------------------------------------------------------


class TierShare(Value):
    """Of a row's failures, what one tier flagged. When `measured` is false the record holds
    no signal of the tier for this row, and the counts and the bound are absent, never zero.
    `missed_upper` is the upper bound, at the map's confidence, of the failures the tier did
    not flag as a share of the row's decisions."""

    tier: CheckTier
    measured: bool
    flagged: int | None = Field(default=None, ge=0)
    failures: int | None = Field(default=None, ge=0)
    missed_upper: float | None = Field(default=None, ge=0, le=1)
    # Track C's addition: of the row's failures, those whose episode this tier flagged as a
    # whole while the record ties the flag to no decision of the row (a judge's score of the
    # episode beside a wrong write): reported here, never counted as flagged.
    unattributed: int | None = Field(default=None, ge=0)


class VerificationRow(Value):
    """One department and decision: a tool (with the title its environment gives it), a
    hand-over or a final reply. `failures` counts the decisions the grader found wrong or
    missing; `failure_upper` is the exact binomial upper bound of their share of
    `decisions`, none when the row has no decision to bound."""

    department: str
    kind: DecisionKind
    tool: str | None = None
    title: str | None = None
    risk: RiskClass
    tolerance: float = Field(gt=0, lt=1)
    decisions: int = Field(ge=0)
    failures: int = Field(ge=0)
    failure_upper: float | None = Field(default=None, ge=0, le=1)
    tiers: tuple[TierShare, ...] = ()
    recommendation: Recommendation
    # Track C's additions: of `decisions` and `failures`, the decisions that were due and never
    # made (each one a decision and a failure), and on a final reply's row the failed episodes
    # whose failure the grader could not locate, which fall on the reply that ended the case.
    missing: int = Field(default=0, ge=0)
    unlocated: int = Field(default=0, ge=0)


class VerificationMap(Value):
    """`<run>/verification-map.json`: the rows in a stable order (department, then the
    decision kinds' order, then tool), the confidence of the bounds (the gate's), how many
    graded episodes it rests on, and the digests of the policy and of those episodes' ids.
    The same episodes and policy give the same map (B145.16)."""

    version: Literal[0] = MAP_VERSION
    run: str
    experiment: str | None = None
    confidence: float = Field(gt=0, lt=1)
    episodes: int = Field(ge=0)
    policy_digest: str
    episodes_digest: str
    synthetic: bool = False
    rows: tuple[VerificationRow, ...] = ()


class ChangedRow(Value):
    """A row whose recommendation differs between two maps of one experiment (B145.21, the
    stage's last beat). Mirrors `web/src/floor/contract.ts`'s `ChangedRow`."""

    department: str
    kind: DecisionKind
    tool: str | None
    title: str | None
    before: Recommendation
    after: Recommendation
