"""A learning round as events, from control's own job ledger (design notes 023 and 082), and
which candidate it puts forward for the gate. Pure."""

import math
import random
import statistics
from collections.abc import Sequence
from typing import Literal, Protocol

from habitat_core.context import AgentContext
from habitat_core.domain import Value
from habitat_core.events import CandidateEvaluated, CandidateProposed, Layer, Log, TaskScore
from habitat_core.gate import GatePolicy
from habitat_core.learning import LearnTask, ProposedContext, SelectionLimits

Split = Literal["train", "validation"]


class LedgerEntry(Protocol):
    """A job as a round records it; the shell's ledger entries fit structurally."""

    @property
    def context(self) -> str: ...
    @property
    def department(self) -> str: ...
    @property
    def task_id(self) -> str: ...
    @property
    def split(self) -> str: ...
    @property
    def proxy(self) -> float: ...
    @property
    def verified(self) -> float: ...
    @property
    def layer(self) -> Layer: ...
    @property
    def artefact(self) -> str: ...
    @property
    def tokens(self) -> int: ...
    # Design note 082: the scorecard's measures of the job's episode.
    @property
    def input_tokens(self) -> int: ...
    @property
    def cached_input_tokens(self) -> int: ...
    @property
    def output_tokens(self) -> int: ...
    @property
    def seconds(self) -> float | None: ...
    @property
    def closed(self) -> bool: ...
    @property
    def handed_off(self) -> bool: ...
    @property
    def handoff_warranted(self) -> bool | None: ...
    @property
    def completion(self) -> float | None: ...
    @property
    def quality(self) -> float | None: ...
    @property
    def judged(self) -> bool: ...
    @property
    def environment(self) -> str | None: ...


def candidate_context(
    active: AgentContext, instructions: dict[str, str], proposed: ProposedContext | None = None
) -> AgentContext:
    """A GEPA candidate as a full context: its instructions over the active ones and the
    sections it searched (design note 107 §7). Lessons and digests are always the starting
    context's: no learner writes them."""
    sections = (
        {}
        if proposed is None
        else {
            field: value
            for field, value in (
                ("tool_guides", proposed.tool_guides),
                ("playbook", proposed.playbook),
                ("exemplars", proposed.exemplars),
            )
            if value is not None
        }
    )
    return active.model_copy(
        update={"instructions": {**active.instructions, **instructions}, **sections}
    )


def _mean(values: Sequence[float]) -> float | None:
    return statistics.fmean(values) if values else None


def measures(jobs: Sequence[LedgerEntry]) -> dict[str, float | int | None]:
    """The scorecard's measures over these jobs (B082.9): token means, seconds (unset when
    any is unknown), closure and handoff shares, unwarranted handoffs (unset when any
    handoff's warrant is unknown), the judges' means over what they scored, and how many
    judged episodes a rubric left unscored."""
    seconds = [j.seconds for j in jobs]
    unknown_warrant = any(j.handed_off and j.handoff_warranted is None for j in jobs)
    unjudged = sum(1 for j in jobs if j.judged and (j.completion is None or j.quality is None))
    return {
        "input_tokens": _mean([j.input_tokens for j in jobs]),
        "cached_input_tokens": _mean([j.cached_input_tokens for j in jobs]),
        "output_tokens": _mean([j.output_tokens for j in jobs]),
        "seconds": None if any(s is None for s in seconds) else _mean([s or 0.0 for s in seconds]),
        "closure": _mean([1.0 if j.closed else 0.0 for j in jobs]),
        "handoffs": _mean([1.0 if j.handed_off else 0.0 for j in jobs]),
        "unwarranted_handoffs": None
        if unknown_warrant
        else _mean([1.0 if j.handed_off and j.handoff_warranted is False else 0.0 for j in jobs]),
        "completion": _mean([j.completion for j in jobs if j.completion is not None]),
        "quality": _mean([j.quality for j in jobs if j.quality is not None]),
        "unjudged": unjudged or None,
    }


def evaluations(
    jobs: Sequence[LedgerEntry], agent: str, round_id: str, improver_config: str | None = None
) -> tuple[CandidateEvaluated, ...]:
    """One evaluation per evaluated artefact and split, with proxy, verified, tokens and the
    scorecard's measures from the same episodes; the layer is the one the jobs evaluated
    (notes 023 and 040), and the improver config the round ran under (note 048). A task and
    its variant are scored apart (V6, note 082)."""
    found: list[CandidateEvaluated] = []
    artefacts: list[tuple[Layer, str]] = list(
        dict.fromkeys((j.layer, j.artefact or j.context) for j in jobs)
    )
    for layer, artefact in artefacts:
        for split in ("train", "validation"):
            mine = [
                j
                for j in jobs
                if (j.layer, j.artefact or j.context) == (layer, artefact) and j.split == split
            ]
            if not mine:
                continue
            tasks = list(dict.fromkeys((j.department, j.task_id, j.environment) for j in mine))
            scores = tuple(
                TaskScore(
                    department=d,
                    task_id=t,
                    proxy=statistics.fmean(
                        j.proxy
                        for j in mine
                        if (j.department, j.task_id, j.environment) == (d, t, e)
                    ),
                    verified=statistics.fmean(
                        j.verified
                        for j in mine
                        if (j.department, j.task_id, j.environment) == (d, t, e)
                    ),
                    episodes=sum(
                        1 for j in mine if (j.department, j.task_id, j.environment) == (d, t, e)
                    ),
                    environment=e,
                )
                for d, t, e in tasks
            )
            found.append(
                CandidateEvaluated(
                    agent=agent,
                    layer=layer,
                    candidate=artefact,
                    split=split,  # type: ignore[arg-type]
                    tasks=scores,
                    proxy=statistics.fmean(j.proxy for j in mine),
                    verified=statistics.fmean(j.verified for j in mine),
                    episodes=len(mine),
                    round=round_id,
                    tokens=statistics.fmean(j.tokens for j in mine),
                    improver_config=improver_config,
                    **measures(mine),  # type: ignore[arg-type]
                )
            )
    return tuple(found)


# --- What a round puts forward (design note 082) ---------------------------------------------


class Selection(Value):
    """The candidate a round puts forward for the gate, or none, and why."""

    best: str | None
    lines: tuple[str, ...] = ()


def selection_limits(policy: GatePolicy) -> SelectionLimits:
    """The gate's limits a round's validation is held to, as `decide` reads the file (note 082,
    amended 10 Oct 2026). Version 0: tokens per episode and all handoffs. Version 1: tokens
    and seconds per resolved task (or tokens per episode, on that basis) and unwarranted
    handoffs; a limit the file leaves out is no check, as the gate skips its rule."""
    if policy.version == 0:
        return SelectionLimits(
            basis="per_episode",
            tokens=policy.cost.max_increase,
            handoffs=policy.guards.handoff_rate.max_increase,
        )
    unwarranted = policy.guards.unwarranted_handoffs
    guard = unwarranted.max_increase if unwarranted is not None else None
    if policy.cost.basis == "per_episode":
        return SelectionLimits(
            basis="per_episode", tokens=policy.cost.max_increase, unwarranted_handoffs=guard
        )
    tokens, seconds = policy.cost.tokens, policy.cost.seconds
    return SelectionLimits(
        basis="per_resolved_task",
        tokens=tokens.max_increase if tokens is not None else None,
        seconds=seconds.max_increase if seconds is not None else None,
        unwarranted_handoffs=guard,
    )


class Check(Value):
    """One of the gate's checks on a candidate's validation evaluation."""

    measure: str
    verdict: Literal["pass", "fail", "skip"]
    text: str


def _resolved(evaluated: CandidateEvaluated) -> int:
    """The evaluation's verified passes: its verified rate is a mean of ones and zeros."""
    return round(evaluated.verified * evaluated.episodes)


def _per_resolved(total: float | None, evaluated: CandidateEvaluated) -> float | None:
    """A total over the evaluation's resolved tasks, infinite without one: the division the
    gate makes (note 059), so a round and its gate agree on the same episodes."""
    if total is None:
        return None
    passes = _resolved(evaluated)
    return math.inf if passes == 0 else total / passes


def _total_tokens(evaluated: CandidateEvaluated) -> int | None:
    """The evaluation's tokens summed: its mean of whole numbers times its episodes; none for
    an evaluation recorded before tokens were (note 040)."""
    return None if evaluated.tokens is None else round(evaluated.tokens * evaluated.episodes)


def _total_seconds(evaluated: CandidateEvaluated) -> float | None:
    """The evaluation's seconds summed, from their mean: the one measure whose total the
    round can recover only to the last binary digit (note 082, amended)."""
    return None if evaluated.seconds is None else evaluated.seconds * evaluated.episodes


def _ratio_check(
    name: str, candidate: float | None, incumbent: float | None, limit: float
) -> Check:
    if candidate is None or incumbent is None:
        return Check(measure=name, verdict="skip", text=f"{name}: skipped, not known for both")
    if math.isinf(candidate) and math.isinf(incumbent):
        return Check(measure=name, verdict="skip", text=f"{name}: skipped, no resolved task")
    if math.isinf(candidate):
        return Check(measure=name, verdict="fail", text=f"{name}: no resolved task")
    if math.isinf(incumbent):
        return Check(
            measure=name, verdict="pass", text=f"{name} {candidate:,.1f} against none resolved"
        )
    if incumbent == 0:
        return Check(measure=name, verdict="skip", text=f"{name}: skipped, nothing to compare")
    ratio = candidate / incumbent
    text = f"{name} {candidate:,.1f} against {incumbent:,.1f} ({ratio - 1:+.0%})"
    if ratio > 1 + limit:
        return Check(
            measure=name, verdict="fail", text=f"{text}; above the gate's limit +{limit:.0%}"
        )
    return Check(measure=name, verdict="pass", text=text)


def _rise_check(
    name: str, candidate: float | None, incumbent: float | None, limit: float, unknown: str
) -> Check:
    if candidate is None or incumbent is None:
        return Check(measure=name, verdict="skip", text=f"{name}: skipped, {unknown}")
    text = f"{name} {candidate:.0%} against {incumbent:.0%}"
    if candidate - incumbent > limit:
        return Check(
            measure=name, verdict="fail", text=f"{text}; rose by more than the gate's {limit:.0%}"
        )
    return Check(measure=name, verdict="pass", text=text)


def gate_checks(
    found: CandidateEvaluated, incumbent: CandidateEvaluated, limits: SelectionLimits
) -> tuple[Check, ...]:
    """The gate's cost and handoff checks on a round's validation evaluations (B082.2)."""
    checks: list[Check] = []
    if limits.basis == "per_episode":
        if limits.tokens is not None:
            checks.append(
                _ratio_check("tokens per episode", found.tokens, incumbent.tokens, limits.tokens)
            )
    else:
        if limits.tokens is not None:
            checks.append(
                _ratio_check(
                    "tokens per resolved task",
                    _per_resolved(_total_tokens(found), found),
                    _per_resolved(_total_tokens(incumbent), incumbent),
                    limits.tokens,
                )
            )
        if limits.seconds is not None:
            checks.append(
                _ratio_check(
                    "seconds per resolved task",
                    _per_resolved(_total_seconds(found), found),
                    _per_resolved(_total_seconds(incumbent), incumbent),
                    limits.seconds,
                )
            )
    if limits.handoffs is not None:
        checks.append(
            _rise_check(
                "handoffs", found.handoffs, incumbent.handoffs, limits.handoffs,
                "not known for both",
            )
        )  # fmt: skip
    if limits.unwarranted_handoffs is not None:
        checks.append(
            _rise_check(
                "unwarranted handoffs",
                found.unwarranted_handoffs,
                incumbent.unwarranted_handoffs,
                limits.unwarranted_handoffs,
                "the grader has not reported whether each handoff was warranted",
            )
        )
    return tuple(checks)


def put_forward(
    evaluated: Sequence[CandidateEvaluated],
    *,
    active: str,
    best: str | None,
    limits: SelectionLimits,
) -> Selection:
    """The learner's best by validation, if it passes the gate's checks against the active
    artefact's validation evaluation in the same round; else the next candidate that beats
    the active one on validation and passes; else none (B082.2, B082.3)."""
    if best is None or best == active:
        return Selection(best=None)
    validation = {e.candidate: e for e in evaluated if e.split == "validation"}
    incumbent = validation.get(active)
    if incumbent is None or best not in validation:
        return Selection(
            best=best,
            lines=("the gate's checks skipped: no validation evaluation of both in the round",),
        )
    others = sorted(
        (
            e
            for e in validation.values()
            if e.candidate not in (active, best)
            and (e.verified, e.proxy) > (incumbent.verified, incumbent.proxy)
        ),
        key=lambda e: (-e.verified, -e.proxy, e.candidate),
    )
    lines: list[str] = []
    for found in (validation[best], *others):
        short = found.candidate.removeprefix("sha256:")[:12]
        checks = gate_checks(found, incumbent, limits)
        lines.extend(f"{short}: {check.text}" for check in checks)
        failed = [check.measure for check in checks if check.verdict == "fail"]
        if not failed:
            return Selection(best=found.candidate, lines=(*lines, f"{short}: put forward"))
        lines.append(f"{short}: not put forward ({'; '.join(failed)})")
    return Selection(best=None, lines=tuple(lines))


def validation_subset(
    tasks: Sequence[LearnTask], limit: int | None, seed: int
) -> tuple[LearnTask, ...]:
    """A seeded subset of the validation tasks, so a small budget can still select (note 023)."""
    if limit is None or limit >= len(tasks):
        return tuple(tasks)
    chosen = random.Random(f"{seed}:validation-subset").sample(list(tasks), limit)
    return tuple(sorted(chosen, key=lambda t: (t.department, t.task_id)))


def round_tasks(
    train: Sequence[tuple[str, str]],
    validation: Sequence[tuple[str, str]],
    items: tuple[LearnTask, ...],
    limit: int | None,
    seed: int,
    *,
    split: Literal["validation", "train"] = "validation",
) -> tuple[tuple[LearnTask, ...], tuple[LearnTask, ...]]:
    """A round's minibatch items and its validation tasks. From the validation split, as
    note 023 has it; from the train pool (note 132 §9), a seeded subset of the base train
    tasks, which then leave the items (their variants too), so the round never selects on a
    task it reflected on and never on the panel's (B132.8)."""
    if split == "validation":
        chosen = [LearnTask(department=d, task_id=t, split="validation") for d, t in validation]
        return items, validation_subset(chosen, limit, seed)
    pool = [LearnTask(department=d, task_id=t, split="train") for d, t in train]
    selected = validation_subset(pool, limit, seed)
    held = {(t.department, t.task_id) for t in selected}
    left = tuple(i for i in items if (i.department, i.task_id) not in held)
    return left, selected


def recorded_parts(log: Log, round_id: str) -> tuple[frozenset[str], frozenset[tuple[str, str]]]:
    """What the log already holds of a round (note 072, B072.8): its proposed candidates, and
    its evaluations by candidate and split, so a round recorded wholly or in part is completed
    without recording anything twice."""
    proposed = frozenset(
        e.payload.candidate
        for e in log
        if isinstance(e.payload, CandidateProposed) and e.payload.round == round_id
    )
    evaluated = frozenset(
        (e.payload.candidate, str(e.payload.split))
        for e in log
        if isinstance(e.payload, CandidateEvaluated) and e.payload.round == round_id
    )
    return proposed, evaluated


def exposure(played: Sequence[str | None], variants: Sequence[str]) -> dict[str, int]:
    """B102.13: each curriculum variant's graded episodes, zero for one never played, counted
    from the variant control recorded on each of the round's jobs."""
    return {v: sum(1 for p in played if p == v) for v in variants}
