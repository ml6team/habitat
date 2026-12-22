"""The records of the learning harness (design note 159 §4, "How step 3 is built"): what a
loop's moves pass to each other and what its log keeps. Pure values; the events that hold
them are in `habitat_core.events`, the asks that carry them between control and the learn
service in `habitat_core.harness_asks`.

- A **move** is one thing the harness does in a loop, recorded with its reason, its seconds
  and its tokens.
- A **plan** is the performance agent's answer to a diagnosis; it may be "not supported".
- A **change set** is recorded by its surfaces and its lines; its artefacts are the
  candidate configuration control registers.
- A **result** is what a loop measured for a change set, with the gate's verdict in words.
- A **memory entry** is one version of one entry of a memory bank.
- A **review** is the diagnostic agent's second look at a diagnosis or a plan (step 4).
- A **strategy** is the lab agent's own text, one part an agent, in versions (step 5).
"""

from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from .domain import Value
from .lab_types import ChangeSurface

MoveTool = Literal[
    "observe", "index", "diagnose", "plan", "implement", "trial", "run_loop", "track",
    # Steps 4 and 5 (B159.90 to B159.97): the moves only the lab agent chooses.
    "review", "continue_plan", "revise_strategy", "end_experiment_run", "stop",
    # B159.81: a refused move whose name is no move; its name is kept in its arguments.
    "unknown",
    # Design note 166 (B166.6): a change set asked at recorded decisions, under a spec's
    # `harness.screen`; the lab agent's to choose.
    "screen",
    # Design note 166, part 4 (B166.15 to B166.24): under `harness.screen` and `harness.lab`
    # the lab agent decides: it adopts or refuses a change set, reverts an adoption, asks for
    # a check of the processes, and keeps an adoption when control asks after a broken check.
    "adopt", "refuse", "revert", "check", "keep",
]  # fmt: skip
# The fixed order of step 3 (B159.60).
MOVES: tuple[MoveTool, ...] = (
    "observe", "index", "diagnose", "plan", "implement", "trial", "run_loop", "track"
)  # fmt: skip

# Steps 4 and 5: the moves the lab agent may choose, as the note's table lists them. `index`
# and `track` are control's own (it makes them after a move that played episodes, after a
# result and at an experiment run's end).
LAB_MOVES: tuple[MoveTool, ...] = (
    "observe", "diagnose", "review", "plan", "implement", "screen", "trial", "run_loop",
    "adopt", "refuse", "revert", "check", "keep", "continue_plan", "revise_strategy",
    "end_experiment_run", "stop",
)  # fmt: skip

Lever = Literal["model", "context", "harness", "environment", "process", "tooling"]
# B159.92: a review's answer. The same three as `harness_asks.Reviewed`.
ReviewVerdict = Literal["supported", "not_supported", "duplicate"]
# The agents a strategy has a part for (B159.97).
StrategyPart = Literal["lab", "diagnostic", "performance", "tracker"]
STRATEGY_PARTS: tuple[StrategyPart, ...] = ("lab", "diagnostic", "performance", "tracker")
Bank = Literal["agent", "precedents", "lab_agent"]
# How a loop ended for its diagnosis and change set.
ResultVerdict = Literal[
    "adopted",
    "refused",  # by the gate, on its held-out pairs, its time or its pinned set
    "reverted",  # adopted, then a visit broke against the reference
    "refused_at_trial",
    # Design note 166 (B166.4, B166.5): in the fixed order, a change set whose screen fixed
    # no failure point or broke a guard point: no episode was played for it.
    "refused_at_screen",
    "refused_at_checks",
    "not_supported",  # the plan's answer
    "nothing_proposed",  # an agent returned an error or nothing
    "not_admitted",
]
# Design note 166, part 4: who decided a result: the lab agent, or control's rule (the fixed
# order, a lab agent that gave no answer, a loop that ended with a reading and no decision).
DecidedBy = Literal["lab_agent", "rule"]


def _empty(value: object) -> bool:
    return not value


def _none(value: object) -> bool:
    return value is None


class AgentCaps(Value):
    """The caps on one run of an agent (design note 159 §3, B159.42): the module's iterations,
    its calls to the second model, the tokens of both its models, and the characters of an
    interpreter's output the main model is shown."""

    iterations: int = Field(default=20, ge=1, le=60)
    second_model_calls: int = Field(default=50, ge=0, le=500)
    tokens: int = Field(default=2_000_000, ge=1)
    output_chars: int = Field(default=10_000, ge=1)


class TrialSpec(Value):
    """B159.67: a trial's size: at most this many failed learning tasks of the class, each
    played this many times a side."""

    tasks: int = Field(default=3, ge=1, le=6)
    plays: int = Field(default=2, ge=1, le=4)


class HeldOutSpec(Value):
    """B159.63: a class's held-out measurement: at most this many held-out tasks, each
    replayed at least `replays` times a side and so that at least `pairs` pairs are pooled."""

    tasks: int = Field(default=6, ge=2, le=12)
    replays: int = Field(default=3, ge=2, le=20)
    pairs: int = Field(default=18, ge=1, le=60)


class ScreenSizes(Value):
    """Design note 166, part 1 (B166.1, B166.3, B166.9): a change set's screen at decisions:
    the asks a point and arm in a first round (a point between the bounds is asked on, to 20),
    the most guard points, and the margin: a guard point is broken when the change is right
    at least this many fewer times of ten than the start."""

    asks: int = Field(default=5, ge=1, le=20)
    guard: int = Field(default=8, ge=0, le=16)
    margin: int = Field(default=3, ge=1, le=10)


class Move(Value):
    """B159.60: one move of a loop: its number in the loop from 1, its tool, why it was made
    (in step 3: its place in the fixed order, or why it was skipped), the record it returned
    (a diagnosis's, a plan's, a change set's or a result's id), and what it took.

    Under the lab agent (steps 4 and 5, B159.90) the number is the move's place among the
    loop's moves, the reason is the lab agent's, `arguments` are those it gave as control
    resolved them, and `chosen_seconds` and `chosen_tokens` are what its choice took. A move
    control refused holds why in `refused` and made nothing (B159.81); a move control made in
    the lab agent's place holds the lab agent's error in `fallback` (B159.82). All of these are
    omitted when unset, so step 3's recorded moves keep their hashes."""

    number: int = Field(ge=1)
    tool: MoveTool
    reason: str
    record: str | None = Field(default=None, exclude_if=_none)
    seconds: float = Field(default=0.0, ge=0)
    tokens: int = Field(default=0, ge=0)
    episodes: int = Field(default=0, ge=0, exclude_if=_empty)
    # A move that read what the record already held and did nothing.
    skipped: bool = Field(default=False, exclude_if=_empty)
    error: str | None = Field(default=None, exclude_if=_none)
    text: str = Field(default="", exclude_if=_empty)
    chosen_seconds: float | None = Field(default=None, ge=0, exclude_if=_none)
    chosen_tokens: int | None = Field(default=None, ge=0, exclude_if=_none)
    arguments: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue], exclude_if=_empty)
    refused: str | None = Field(default=None, exclude_if=_none)
    fallback: str | None = Field(default=None, exclude_if=_none)
    # Design note 160, stage C (B160.71): the proposals the lab server refused in the run that
    # chose this move, each "<move>: <reason>", in order. They are not moves.
    refused_proposals: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    # Design note 164 (B164.6): what the second model cost the move's agent: its asks, their
    # seconds from the first sent to the last answered, and how many answers ended at the
    # output cap. Omitted when zero, so recorded moves keep their hashes.
    second_model_asks: int = Field(default=0, ge=0, exclude_if=_empty)
    second_model_seconds: float = Field(default=0.0, ge=0, exclude_if=_empty)
    second_model_cut_off: int = Field(default=0, ge=0, exclude_if=_empty)
    # Design note 169 (B169.6): a `run_loop` that added no assignment, answered with the
    # reading in hand: it played nothing, took no look and counts against no ceiling.
    memo: bool = Field(default=False, exclude_if=_empty)
    # Design note 169 (B169.12): the lab runner's provider refused the choice of this move
    # (an answer of no move), apart from a failure of the harness.
    provider_refused: bool = Field(default=False, exclude_if=_empty)


class LegalMove(Value):
    """One move the lab agent may choose now: its name, its arguments in words, and what it
    does (B159.90). Control computes the list; the agent never widens it."""

    move: str
    arguments: str = ""
    does: str = ""


class PlannedChange(Value):
    """One change of a plan: the lever it pulls and the change in a sentence. Design note 171
    (B171.3): and the tools it hides from the agent, omitted when none."""

    lever: Lever
    change: str = Field(min_length=1)
    hides: tuple[str, ...] = Field(default=(), exclude_if=_empty)


class EffectRange(Value):
    """Design note 171: the predicted change in the class's pass rate, in points."""

    low: float
    high: float

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.low > self.high:
            raise ValueError("an effect range's low is at most its high")
        return self


class SliceRisk(Value):
    """Design note 171 (B171.3): a slice a plan puts at risk: its name, the tool it is about
    (none: no one tool), and the most it may drop, in points."""

    name: str = Field(min_length=1)
    tool: str | None = Field(default=None, exclude_if=_none)
    drop: float = Field(default=0.0, ge=0.0)


class ImprovementPlan(Value):
    """B159.64: the performance agent's plan for one or more diagnoses (their record ids), or
    its answer that a diagnosis is not supported by the data, with its evidence."""

    diagnoses: tuple[str, ...] = Field(min_length=1)
    supported: bool = True
    evidence: str = ""
    changes: tuple[PlannedChange, ...] = ()
    # The movement it predicts on which cases, and the passing cases it puts at risk.
    predicts: str = ""
    at_risk: str = ""
    # The trial it asks for; control keeps both within the spec's.
    trial_tasks: int | None = Field(default=None, ge=1, exclude_if=_none)
    trial_plays: int | None = Field(default=None, ge=1, exclude_if=_none)
    # Design note 171, part 2: the effect range, the slices at risk and the tests that would
    # show them preserved, the behaviour left untouched, the tools it needs, how it is undone,
    # a simpler competitor, and for a tooling diagnosis the recommendation in place of
    # changes. Each omitted when unset, so a recorded plan keeps its record id.
    effect: EffectRange | None = Field(default=None, exclude_if=_none)
    slices: tuple[SliceRisk, ...] = Field(default=(), exclude_if=_empty)
    preserves: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    untouched: str = Field(default="", exclude_if=_empty)
    needs: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    rollback: str = Field(default="", exclude_if=_empty)
    competitor: str = Field(default="", exclude_if=_empty)
    recommendation: str = Field(default="", exclude_if=_empty)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.supported and not self.changes and not self.recommendation:
            raise ValueError("a plan names at least one change")
        if self.supported and not self.predicts and not self.recommendation:
            raise ValueError("a plan says what it predicts on which cases")
        if not self.supported and not self.evidence:
            raise ValueError("a plan that is not supported gives its evidence")
        return self


class ChangeLines(Value):
    """One change of a change set as the log keeps it: its surface and the change in lines."""

    surface: ChangeSurface
    lines: tuple[str, ...] = ()


class ChangeSetRecord(Value):
    """B159.65: a change set as the log keeps it: the agent it changes, the plan it carries
    out, each change's surface and lines, and the performance agent's own summary. The
    artefacts are the candidate configuration recorded beside it."""

    agent: str
    plan: str | None = None
    changes: tuple[ChangeLines, ...] = Field(min_length=1)
    summary: str = ""


class ArmCount(Value):
    """Plays passed of plays played, one arm."""

    passed: int = Field(ge=0)
    played: int = Field(ge=0)


SignalName = Literal["pinned", "lost", "handed", "stacked"]


class Signal(Value):
    """Design note 162 §3 (B162.10): one early signal of a loop's result, read from what the
    gate replayed: its name, whether it fired, and the counts it read, in words."""

    name: SignalName
    fired: bool = False
    read: str = ""


class LoopResult(Value):
    """B159.68: what a loop measured for a change set: both arms on the trial's learning
    tasks and on the held-out tasks, the pinned set, what it took, and the verdict."""

    diagnosis: str
    plan: str | None = Field(default=None, exclude_if=_none)
    change_set: str | None = Field(default=None, exclude_if=_none)
    verdict: ResultVerdict
    text: str
    trial_with: ArmCount | None = Field(default=None, exclude_if=_none)
    trial_without: ArmCount | None = Field(default=None, exclude_if=_none)
    held_with: ArmCount | None = Field(default=None, exclude_if=_none)
    held_without: ArmCount | None = Field(default=None, exclude_if=_none)
    won: int | None = Field(default=None, ge=0, exclude_if=_none)
    lost: int | None = Field(default=None, ge=0, exclude_if=_none)
    p: float | None = Field(default=None, exclude_if=_none)
    pinned_with: ArmCount | None = Field(default=None, exclude_if=_none)
    pinned_without: ArmCount | None = Field(default=None, exclude_if=_none)
    # Points of pass rate gained on the held-out tasks; counted only when adopted and kept.
    gain_points: float = 0.0
    seconds: float = Field(default=0.0, ge=0)
    tokens: int = Field(default=0, ge=0)
    # Design note 162 (B162.5, B162.10): the held-out cases each arm handed to a person, the
    # early signals with the counts they read, and whether the adoption had no check of the
    # processes when it was recorded (a later check is a `CheckPlayed`). Omitted when unset, so
    # a result of before the note keeps its record id.
    handed_with: int | None = Field(default=None, ge=0, exclude_if=_none)
    handed_without: int | None = Field(default=None, ge=0, exclude_if=_none)
    signals: tuple[Signal, ...] = Field(default=(), exclude_if=_empty)
    provisional: bool = Field(default=False, exclude_if=lambda value: not value)
    # Design note 166, part 3 (B166.12): under `harness.screen`, the held-out tasks won, lost
    # and tied (a task won when the change passed more of its replays); `p` is then the
    # test's over the tasks. Omitted when unset.
    tasks_won: int | None = Field(default=None, ge=0, exclude_if=_none)
    tasks_lost: int | None = Field(default=None, ge=0, exclude_if=_none)
    tasks_tied: int | None = Field(default=None, ge=0, exclude_if=_none)
    # Design note 166, part 4 (B166.19, B166.20, B166.27): who decided, the lab agent's
    # reason, the line of control's own rule on the same reading ("by the rule: would adopt",
    # or "would not: <why>") with whether it would adopt, and how often the change set's
    # held-out reading was looked at. Omitted when unset.
    decided_by: DecidedBy | None = Field(default=None, exclude_if=_none)
    reason: str = Field(default="", exclude_if=_empty)
    rule: str = Field(default="", exclude_if=_empty)
    rule_adopts: bool | None = Field(default=None, exclude_if=_none)
    looks: int | None = Field(default=None, ge=1, exclude_if=_none)


class MemoryEntry(Value):
    """B159.70, B159.71: one version of one entry of a memory bank."""

    bank: Bank
    entry: str = Field(min_length=1, max_length=120)
    version: int = Field(default=1, ge=1)
    about: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    content: str = Field(min_length=1, max_length=4000)
    from_record: str | None = Field(default=None, exclude_if=_none)


class Review(Value):
    """B159.92: the diagnostic agent's review of a diagnosis or a plan, in a run that saw the
    record and the data and not its author's reasoning: the record reviewed, its kind, the
    answer, the record it duplicates when it is one, and the reasons."""

    of: str
    kind: Literal["diagnosis", "plan"]
    verdict: ReviewVerdict
    duplicate_of: str | None = Field(default=None, exclude_if=_none)
    reasons: str = ""


class Strategy(Value):
    """B159.97: one version of the lab agent's strategy: its own part (which moves in which
    order, how to rank diagnoses, how to split the budget) and, optionally, a part for each
    other agent, added to that agent's instructions."""

    version: int = Field(default=1, ge=1)
    lab: str = ""
    diagnostic: str = Field(default="", exclude_if=_empty)
    performance: str = Field(default="", exclude_if=_empty)
    tracker: str = Field(default="", exclude_if=_empty)

    def part(self, agent: StrategyPart) -> str:
        return str(getattr(self, agent))

    @property
    def text(self) -> str:
        """The strategy as one text, a heading a part, as `strategy_of` reads it."""
        return "\n\n".join(
            f"## {name}\n\n{self.part(name)}" for name in STRATEGY_PARTS if self.part(name)
        )
