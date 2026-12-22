"""The environment search as values (design note 027). Pure.

A node is a variant of one train task with what its evaluation found. The budget counts
rollouts and designer calls per task. Rollouts are digested from the job API's results;
the bandit draws with an explicit generator, so a seed fixes every choice.
"""

import json
import random
from collections.abc import Iterable, Sequence
from typing import Literal

from habitat_core.domain import Message, ToolCall, ToolSpec, Value
from habitat_core.environment import EnvVariant, Scored, learnability, variant_id
from habitat_core.judging import COMPLETION, QUALITY
from habitat_core.learning import JobResult, VariantVerdict
from pydantic import Field, JsonValue

Operator = Literal["write", "revise", "planted"]
Verdict = Literal["replay", "wrapped"]
Decision = Literal["accept", "refine", "reject"]
ACTIONS_SHOWN = 8
FEEDBACK_SHOWN = 300


class RolloutDigest(Value):
    """One rollout as the designer may read it: no gold, no sealed data, train only."""

    seed: int
    passed: bool
    gradable: bool
    actions: tuple[str, ...]
    blocked: int = 0
    termination: str = ""
    touched: bool = False
    component_error: bool = False
    opening: str = ""
    # Design note 082: the judges' scores and feedback, and what the rollout cost. Read by
    # the designer; never part of the score, which stays learnability on the gate basis.
    completion: float | None = None
    quality: float | None = None
    feedback: str = ""
    tokens: int = 0
    seconds: float | None = None
    handed_off: bool = False


class Rollouts(Value):
    digests: tuple[RolloutDigest, ...] = ()

    @property
    def passes(self) -> int:
        return sum(1 for d in self.digests if d.passed and d.gradable)

    @property
    def gradable(self) -> int:
        return sum(1 for d in self.digests if d.gradable)

    @property
    def touches(self) -> int:
        return sum(1 for d in self.digests if d.touched)

    @property
    def errors(self) -> int:
        return sum(1 for d in self.digests if d.component_error)


class Node(Value):
    id: str
    variant: EnvVariant
    parent: str | None
    operator: Operator
    depth: int = Field(ge=1)
    order: int = Field(ge=0)
    verdict: VariantVerdict | None = None
    rollouts: Rollouts = Rollouts()

    @property
    def solvable(self) -> bool:
        return self.verdict is not None and self.verdict.solvable

    @property
    def scored(self) -> Scored:
        return Scored(
            candidate=self.id,
            task_id=self.variant.task_id,
            solvable=self.solvable,
            rollouts=self.rollouts.gradable,
            passes=self.rollouts.passes,
            touches=self.rollouts.touches,
            errors=self.rollouts.errors,
        )

    @property
    def score(self) -> float:
        """TreeQuest's scalar: learnability, zero for anything unusable."""
        return self.scored.score


def node(variant: EnvVariant, parent: "Node | None", operator: Operator, order: int) -> Node:
    return Node(
        id=variant_id(variant),
        variant=variant,
        parent=parent.id if parent else None,
        operator=operator,
        depth=parent.depth + 1 if parent else 1,
        order=order,
    )


class Budget(Value):
    """Per task: rollouts and designer calls (propose, refine and decide count one each)."""

    rollouts: int = Field(ge=0)
    designs: int = Field(ge=0)
    spent_rollouts: int = 0
    spent_designs: int = 0

    def can_design(self) -> bool:
        return self.spent_designs < self.designs

    def can_roll(self, k: int) -> bool:
        return self.spent_rollouts + k <= self.rollouts

    def designed(self) -> "Budget":
        return self.model_copy(update={"spent_designs": self.spent_designs + 1})

    def rolled(self, k: int) -> "Budget":
        return self.model_copy(update={"spent_rollouts": self.spent_rollouts + k})


def digest(result: JobResult, seed: int, verdict: Verdict) -> RolloutDigest:
    """A job's result as the search reads it; `wrapped` is principle 2's exposed arm."""
    record = result.archive.record
    if verdict == "wrapped":
        passed, gradable = result.wrapped_pass, result.outcome != "ungradable"
    else:
        passed, gradable = result.outcome == "pass", result.outcome in ("pass", "fail")
    calls = [e for e in record.calls if e.call.side == "agent"]
    opening = next(
        (t.content for t in record.transcript if isinstance(t, Message) and t.role == "customer"),
        "",
    )
    scores = {s.rubric: s for s in result.judges}
    completion, quality = scores.get(COMPLETION), scores.get(QUALITY)
    return RolloutDigest(
        seed=seed,
        passed=passed,
        gradable=gradable,
        actions=tuple(e.call.name for e in calls[:ACTIONS_SHOWN]),
        blocked=sum(1 for e in calls if e.effect == "blocked"),
        termination=record.termination,
        touched=bool(record.touches),
        component_error=bool(record.component_errors),
        opening=opening[:300],
        completion=completion.score if completion else None,
        quality=quality.score if quality else None,
        feedback=(completion.feedback if completion else "")[:FEEDBACK_SHOWN],
        tokens=result.tokens,
        seconds=result.measures.seconds if result.measures else None,
        handed_off=result.handed_off,
    )


def judges_label(found: RolloutDigest) -> str:
    """The judges' scores of a rollout in a few words, or none when no judge scored it."""
    parts = [
        f"{name} {value:g}"
        for name, value in (("completion", found.completion), ("quality", found.quality))
        if value is not None
    ]
    return ", ".join(parts)


def judges_summary(rollouts: Rollouts) -> str:
    """What the judges said about each rollout, for the designer's task description (B082.8)."""
    lines = [
        f"seed {d.seed}: {judges_label(d)}" + (f": {d.feedback}" if d.feedback else "")
        for d in rollouts.digests
        if judges_label(d)
    ]
    return "\n".join(lines)


def candidate_variant(
    department: str,
    task_id: str,
    rules: str,
    actions: Sequence[tuple[str, str]],
    tools: Iterable[ToolSpec],
) -> EnvVariant | str:
    """A designer's candidate as a variant, or why it is not one (B027.11). Setup actions
    come as (tool name, JSON-encoded arguments), EnvHarness's `kwargs_json`."""
    known = {tool.name for tool in tools if tool.side == "agent"}
    setup: list[ToolCall] = []
    for index, (name, encoded) in enumerate(actions):
        if name not in known:
            return f"setup action {index} names no agent tool of the department: {name!r}"
        try:
            arguments: JsonValue = json.loads(encoded or "{}")
        except ValueError:
            return f"setup action {index} has arguments that are not JSON"
        if not isinstance(arguments, dict):
            return f"setup action {index} has arguments that are not an object"
        setup.append(ToolCall(id=f"s{index}", name=name, arguments=arguments))
    if not setup and not rules.strip():
        return "the candidate changes nothing"
    return EnvVariant(department=department, task_id=task_id, setup=tuple(setup), rules=rules)


def bandit_pick(nodes: Sequence[Node], rng: random.Random) -> Node | None:
    """Thompson sampling on sampled p(1-p) over solvable, untouched variants (SFL)."""
    best: tuple[float, str] | None = None
    chosen: Node | None = None
    for item in sorted(nodes, key=lambda n: n.id):
        if item.verdict is not None and not item.solvable:
            continue
        if item.rollouts.touches or item.rollouts.errors:
            continue
        sampled = rng.betavariate(
            1 + item.rollouts.passes, 1 + item.rollouts.gradable - item.rollouts.passes
        )
        value = (sampled * (1 - sampled), item.id)
        if best is None or value > best:
            best, chosen = value, item
    return chosen


def summary(nodes: Iterable[Node]) -> tuple[Scored, ...]:
    return tuple(n.scored for n in nodes if n.verdict is not None)


def mean_learnability(nodes: Iterable[Node]) -> float:
    found = [learnability(n.rollouts.passes, n.rollouts.gradable) for n in nodes if n.scored.usable]
    return sum(found) / len(found) if found else 0.0
