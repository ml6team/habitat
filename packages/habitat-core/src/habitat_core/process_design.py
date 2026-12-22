"""Diagnosis and the process designer, part 1 (design note 113). Pure.

The diagnosis names the capacity constraint (the busiest resource), splits each activity's
waiting into unavailability (its role's calendar closed) and contention (open and busy), and
names the quality constraint (the step rework sends cases back to). Four catalogue rows fire
only on their triggers; each is a typed operator on the organisation map (note 110), checked by
the strict gate as the optimiser's change, simulated against the base on the same cases
(note 112) and accepted only if the objective improves within the counter-measures'
tolerances.
"""

from collections.abc import Mapping, Sequence
from typing import Final, Literal

from pydantic import Field

from .domain import Value
from .draws import uniform
from .organisation import Organisation, Role, Step, Unit, organisation_change_problems
from .problems import Problem, Problems
from .process_sim import ProcessMeasures, SimRun, SimSpec, open_minutes, process_measures, simulate

RowName = Literal["add_capacity", "exception_routing", "case_ownership", "parallelise"]
ROWS: Final[tuple[RowName, ...]] = (
    "add_capacity",
    "exception_routing",
    "case_ownership",
    "parallelise",
)
SATURATED: Final = 0.8
MOST_CASES: Final = 0.5
GATE_FILE: Final = "proposal"


# --- Diagnosis (B113.3, B113.4) ------------------------------------------------------------


class WaitingSplit(Value):
    activity: int
    waiting: float
    unavailability: float
    contention: float


class ResourceLine(Value):
    resource: str
    utilisation: float
    waiting: float


class Diagnosis(Value):
    capacity_constraint: str | None
    quality_constraint: str | None
    resources: tuple[ResourceLine, ...]
    waiting: tuple[WaitingSplit, ...]
    visit_share: dict[str, float]
    handoffs_mean: float
    absent_causes: tuple[str, ...] = ("batching", "prioritisation")


def diagnose(document: Organisation, run: SimRun, measures: ProcessMeasures) -> Diagnosis:
    waiting_by_role: dict[str, float] = {}
    splits: list[WaitingSplit] = []
    for index, activity in enumerate(run.activities):
        key = f"{activity.unit}.{activity.role}"
        calendar = run.resources[key].calendar
        waiting = activity.started - activity.queued
        closed = waiting - open_minutes(calendar, activity.queued, activity.started)
        splits.append(
            WaitingSplit(
                activity=index,
                waiting=waiting,
                unavailability=closed,
                contention=waiting - closed,
            )
        )
        waiting_by_role[key] = waiting_by_role.get(key, 0.0) + waiting
    lines = sorted(
        (
            ResourceLine(resource=k, utilisation=u, waiting=waiting_by_role.get(k, 0.0))
            for k, u in measures.utilisation.items()
        ),
        key=lambda line: (-line.utilisation, -line.waiting, line.resource),
    )
    returns: dict[str, int] = {}
    for activity in run.activities:
        step = next(s for s in document.units[activity.unit].steps if s.id == activity.step)
        if activity.rework and step.after is not None:
            key = f"{activity.unit}.{step.after}"
            returns[key] = returns.get(key, 0) + 1
    finished = {c.id for c in run.cases if c.finished is not None}
    visits: dict[str, set[str]] = {}
    for activity in run.activities:
        visits.setdefault(f"{activity.unit}.{activity.step}", set()).add(activity.case)
    share = {
        step: len(cases & finished) / len(finished) if finished else 0.0
        for step, cases in sorted(visits.items())
    }
    return Diagnosis(
        capacity_constraint=lines[0].resource if lines else None,
        quality_constraint=max(sorted(returns), key=lambda k: returns[k]) if returns else None,
        resources=tuple(lines),
        waiting=tuple(splits),
        visit_share=share,
        handoffs_mean=measures.handoffs_mean,
    )


# --- Operators (B113.1, B113.6) ------------------------------------------------------------


def _missing(kind: str, name: str) -> Problem:
    return Problem(code="unknown_target", message=f"no {kind} {name!r}", path=name)


def _unit(document: Organisation, unit: str) -> Unit | Problem:
    found = document.units.get(unit)
    return found if found is not None else _missing("unit", unit)


def _with_unit(document: Organisation, name: str, unit: Unit) -> Organisation:
    return document.model_copy(update={"units": {**document.units, name: unit}})


def set_people(document: Organisation, unit: str, role: str, people: int) -> Organisation | Problem:
    found = _unit(document, unit)
    if isinstance(found, Problem):
        return found
    capacity = found.capacity.get(role)
    if capacity is None:
        return _missing("person role with capacity", role)
    changed = {**found.capacity, role: capacity.model_copy(update={"people": people})}
    return _with_unit(document, unit, found.model_copy(update={"capacity": changed}))


def set_limit(
    document: Organisation, unit: str, role: str, limit: str, value: float
) -> Organisation | Problem:
    found = _unit(document, unit)
    if isinstance(found, Problem):
        return found
    current = found.roles.get(role)
    if current is None:
        return _missing("role", role)
    if limit not in current.limits:
        return _missing("limit", limit)
    acting = {s.role for s in found.steps}
    for control in found.controls:
        bound = control.above_eur
        performs = role in acting and (
            current.tools == "all" or any(a in current.tools for a in control.actions)
        )
        if performs and bound is not None and value > bound:
            return Problem(
                code="control_bound",
                message=f"a {limit} of {value} would let {role} act above the control's "
                f"{bound} without {control.requires}",
                path=f"units.{unit}.controls",
            )
    changed = current.model_copy(update={"limits": {**current.limits, limit: value}})
    return _with_unit(
        document, unit, found.model_copy(update={"roles": {**found.roles, role: changed}})
    )


def merge_steps(
    document: Organisation, unit: str, first: str, second: str
) -> Organisation | Problem:
    found = _unit(document, unit)
    if isinstance(found, Problem):
        return found
    by_id = {s.id: s for s in found.steps}
    for name in (first, second):
        if name not in by_id:
            return _missing("step", name)
    a, b = by_id[first], by_id[second]
    role_a, role_b = found.roles[a.role], found.roles[b.role]
    if role_a.person or role_b.person:
        return Problem(code="person_step", message="case ownership merges agent steps only")
    tools = (
        "all"
        if role_a.tools == "all" or role_b.tools == "all"
        else tuple(dict.fromkeys((*role_a.tools, *role_b.tools)))
    )
    owner = role_a.model_copy(
        update={
            "agents": tuple(sorted({*role_a.agents, *role_b.agents})),
            "tools": tools,
            "limits": {**role_b.limits, **role_a.limits},
        }
    )
    steps = tuple(
        s.model_copy(update={"role": a.role}) if s.id == second else s for s in found.steps
    )
    still_used = any(s.role == b.role for s in steps) or any(
        c.requires == b.role for c in found.controls
    )
    roles: dict[str, Role] = {**found.roles, a.role: owner}
    if not still_used:
        roles.pop(b.role)
    return _with_unit(document, unit, found.model_copy(update={"roles": roles, "steps": steps}))


def parallelise(document: Organisation, unit: str, step: str) -> Organisation | Problem:
    found = _unit(document, unit)
    if isinstance(found, Problem):
        return found
    by_id = {s.id: s for s in found.steps}
    target = by_id.get(step)
    if target is None:
        return _missing("step", step)
    if target.after is None:
        return Problem(code="no_predecessor", message=f"{step!r} follows nothing", path=step)
    before = by_id[target.after]
    steps = tuple(
        s.model_copy(update={"after": before.after}) if s.id == step else s for s in found.steps
    )
    return _with_unit(document, unit, found.model_copy(update={"steps": steps}))


# --- The catalogue (B113.5) ------------------------------------------------------------------


class Proposal(Value):
    """One row's typed change for the current diagnosis, and how it may be adopted."""

    row: RowName
    target: str
    adoption: Literal["automatic", "person"]


def _consecutive(unit: Unit) -> list[tuple[Step, Step]]:
    by_id = {s.id: s for s in unit.steps}
    return [(by_id[s.after], s) for s in unit.steps if s.after is not None and s.after in by_id]


def _reads_limit_of(step: Step) -> bool:
    return step.when is not None and "limits." in step.when


def fired_rows(document: Organisation, diagnosis: Diagnosis) -> tuple[Proposal, ...]:
    """The rows whose triggers hold on the diagnosis, each with its target."""
    found: list[Proposal] = []
    constraint = diagnosis.capacity_constraint
    line = next((r for r in diagnosis.resources if r.resource == constraint), None)
    if constraint is not None and line is not None:
        unit_name, role = constraint.split(".", 1)
        unit = document.units[unit_name]
        if unit.roles[role].person and line.utilisation > SATURATED:
            found.append(Proposal(row="add_capacity", target=constraint, adoption="person"))
        person_steps = [s for s in unit.steps if s.role == role and unit.roles[role].person]
        if any(
            diagnosis.visit_share.get(f"{unit_name}.{s.id}", 0) > MOST_CASES for s in person_steps
        ):
            found.append(Proposal(row="exception_routing", target=constraint, adoption="automatic"))
    for unit_name, unit in sorted(document.units.items()):
        for before, step in _consecutive(unit):
            if before.role == step.role:
                continue
            agents = not unit.roles[before.role].person and not unit.roles[step.role].person
            if agents and diagnosis.handoffs_mean > 1:
                found.append(
                    Proposal(
                        row="case_ownership",
                        target=f"{unit_name}.{step.id}",
                        adoption="automatic",
                    )
                )
            if not _reads_limit_of(step):
                found.append(
                    Proposal(
                        row="parallelise",
                        target=f"{unit_name}.{step.id}",
                        adoption="automatic",
                    )
                )
    return tuple(found)


def apply_row(
    document: Organisation, proposal: Proposal, *, raise_to: float | None = None
) -> Organisation | Problem:
    """The row's operator on its target with its default argument."""
    unit_name, rest = proposal.target.split(".", 1)
    unit = document.units.get(unit_name)
    if unit is None:
        return _missing("unit", unit_name)
    match proposal.row:
        case "add_capacity":
            capacity = unit.capacity.get(rest)
            if capacity is None:
                return _missing("person role with capacity", rest)
            return set_people(document, unit_name, rest, capacity.people + 1)
        case "exception_routing":
            step = next((s for s in unit.steps if s.role == rest and s.after), None)
            if step is None or step.after is None:
                return _missing("person step", rest)
            before = next(s for s in unit.steps if s.id == step.after)
            role = unit.roles[before.role]
            if not role.limits:
                return _missing("limit on", before.role)
            limit, value = sorted(role.limits.items())[0]
            return set_limit(document, unit_name, before.role, limit, raise_to or value * 2)
        case "case_ownership":
            step = next(s for s in unit.steps if s.id == rest)
            return merge_steps(document, unit_name, step.after or "", rest)
        case "parallelise":
            return parallelise(document, unit_name, rest)


# --- Evaluation (B113.2, B113.7, B113.8) ---------------------------------------------------

Measure = Literal[
    "lead_mean", "waiting_mean", "touch_mean", "approval_delay_mean", "person_share",
    "sla_attainment", "handoffs_mean",
]  # fmt: skip
LOWER_IS_BETTER: Final = frozenset(
    {"lead_mean", "waiting_mean", "touch_mean", "approval_delay_mean", "handoffs_mean"}
)


class Tolerance(Value):
    measure: Measure
    relative: float = Field(ge=0)


class AcceptRule(Value):
    objective: Measure
    tolerances: tuple[Tolerance, ...] = ()


class Evaluation(Value):
    verdict: Literal["accepted", "rejected", "refused", "for_a_person"]
    reasons: tuple[str, ...] = ()
    base: ProcessMeasures | None = None
    candidate: ProcessMeasures | None = None
    same_cases: bool = False


def _worse(measure: Measure, before: float, after: float) -> float:
    """How much `after` is worse than `before`, relative (0 when not worse)."""
    change = after - before if measure in LOWER_IS_BETTER else before - after
    return max(0.0, change) / abs(before) if before else (1.0 if change > 0 else 0.0)


def evaluate_change(
    base: Organisation,
    candidate: Organisation,
    spec: SimSpec,
    rule: AcceptRule,
    *,
    grants: Mapping[str, Sequence[str]],
    badges: Mapping[str, Sequence[str]],
) -> Evaluation:
    gate = organisation_change_problems(
        base, candidate, by="optimiser", grants=grants, badges=badges, file=GATE_FILE
    )
    if gate:
        owners = [p for p in gate if p.code == "owner"]
        verdict: Literal["refused", "for_a_person"] = (
            "for_a_person" if owners and len(owners) == len(gate) else "refused"
        )
        return Evaluation(verdict=verdict, reasons=tuple(f"{p.path}: {p.message}" for p in gate))
    first, second = simulate(base, spec), simulate(candidate, spec)
    if isinstance(first, tuple) or isinstance(second, tuple):
        problems = (first if isinstance(first, tuple) else ()) + (
            second if isinstance(second, tuple) else ()
        )
        return Evaluation(verdict="refused", reasons=tuple(p.message for p in problems))
    mine, theirs = process_measures(first, spec), process_measures(second, spec)
    same = [(c.id, c.arrived) for c in first.cases] == [(c.id, c.arrived) for c in second.cases]
    reasons: list[str] = []
    objective_before = getattr(mine, rule.objective)
    objective_after = getattr(theirs, rule.objective)
    if (
        _worse(rule.objective, objective_before, objective_after) > 0
        or objective_after == objective_before
    ):
        reasons.append(
            f"{rule.objective} did not improve ({objective_before:.3f} to {objective_after:.3f})"
        )
    for tolerance in rule.tolerances:
        before, after = getattr(mine, tolerance.measure), getattr(theirs, tolerance.measure)
        worse = _worse(tolerance.measure, before, after)
        if worse > tolerance.relative:
            reasons.append(
                f"{tolerance.measure} worsened by {worse:.0%}, beyond its tolerance of "
                f"{tolerance.relative:.0%}"
            )
    return Evaluation(
        verdict="rejected" if reasons else "accepted",
        reasons=tuple(reasons),
        base=mine,
        candidate=theirs,
        same_cases=same,
    )


def random_change(document: Organisation, seed: int) -> tuple[RowName, Organisation] | None:
    """A baseline at equal budget: a catalogue row picked by a seeded draw among those whose
    operator applies somewhere, regardless of its trigger."""
    options: list[tuple[RowName, Organisation]] = []
    for unit_name, unit in sorted(document.units.items()):
        targets: list[Proposal] = [
            *(
                Proposal(row="add_capacity", target=f"{unit_name}.{r}", adoption="person")
                for r in sorted(unit.capacity)
            ),
            *(
                Proposal(
                    row="exception_routing", target=f"{unit_name}.{s.role}", adoption="automatic"
                )
                for s in unit.steps
                if unit.roles[s.role].person and s.after
            ),
            *(
                Proposal(row=row, target=f"{unit_name}.{s.id}", adoption="automatic")
                for _, s in _consecutive(unit)
                for row in ("case_ownership", "parallelise")
            ),
        ]
        for proposal in targets:
            found = apply_row(document, proposal)
            if isinstance(found, Organisation):
                options.append((proposal.row, found))
    if not options:
        return None
    return options[int(uniform(seed, "random-change") * len(options))]


class Arm(Value):
    name: str
    lead_mean: float
    person_share: float
    approval_delay_mean: float
    same_cases: bool


def evaluate_arms(arms: Mapping[str, Organisation], spec: SimSpec) -> tuple[Arm, ...] | Problems:
    """B113.8: every arm simulated on the spec's seed and reported side by side."""
    found: list[Arm] = []
    reference: list[tuple[str, float]] | None = None
    for name, document in arms.items():
        run = simulate(document, spec)
        if isinstance(run, tuple):
            return run
        cases = [(c.id, c.arrived) for c in run.cases]
        reference = reference if reference is not None else cases
        measures = process_measures(run, spec)
        found.append(
            Arm(
                name=name,
                lead_mean=measures.lead_mean,
                person_share=measures.person_share,
                approval_delay_mean=measures.approval_delay_mean,
                same_cases=cases == reference,
            )
        )
    return tuple(found)
