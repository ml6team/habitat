"""The model frontier as an experiment of its own: its spec and the pure parts of its run
(design note 106). Pure.

`constitution/experiments/<name>.yaml` with `kind: frontier` names an agent, a department, the
agent's roles (its modules) in the order they are searched with the profile's options each may
run on, the batch of selection tasks every surviving arm plays, a budget in euros, the seeds
and the samples of the frontier probability. `load_frontier_spec` checks its structure;
`frontier_problems` what the workspace and the profile refuse (B106.1).

What a run decides on, from its log:

- **The draw.** The department's selection tasks (recorded as `validation`, note 104) in an
  order the seed fixes. Every role's search takes them from the start, a batch at a time, so
  each search plays fresh tasks batch after batch. Its digest names the split lock's digest,
  the department, the seed, the batch and the ordered ids (B106.11).
- **The arms** of a role: `baseline`, the profile's own route, then its options in the spec's
  order. An arm's model choice puts every earlier role on its pick and the searched role on the
  arm; a module it does not name runs on the profile's route (B106.10).
- **The estimate** of the next batch: its episodes times the mean spend per episode the run
  measured so far, every role counted, else the spec's prior. A batch plays only when the
  meter admits it with the budget's headroom (B106.3).
- **The stop** (B106.8): the frontier rule's, after a batch; one arm left; no task left; or the
  budget.
- **The pick's inputs** (note 106 §3): an arm's success is its Beta(1 + successes,
  1 + failures) posterior mean, its cost the mean model cost of its episodes in euros (an
  unpriced episode counts nothing; a run on unpriced roles is refused), its handoffs their mean
  per episode.
"""

import math
import statistics
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Final, Literal, Self

from pydantic import Field, ValidationError, model_validator

from .canonical import canonical_json, sha256_hex
from .domain import Value
from .draws import uniform
from .events import Envelope, FrontierArmDropped, FrontierBatchPlayed, FrontierChosen
from .frontier import SAMPLES, ArmRecord, Elimination, TaskOutcome, eliminate, should_stop
from .model_arms import ResolvedArm
from .problems import Problem, Problems
from .study_types import FrontierOutcome, FrontierStop, HRange
from .utility import ArmOutcome, ArmUtility, UtilityManifest, pick
from .workspace import AgentManifest, Identifier

# The arm of the profile's own route; no option may take its name.
BASELINE: Final = "baseline"
# The experiment's arm in the run's name (`exp-<name>-frontier-s<seed>`).
FRONTIER_ARM: Final = "frontier"
# The model layer's work on the meter: discovery (note 103 §3).
FRONTIER_WORK: Final = "frontier"
EPSILON: Final = 1e-9
Z95: Final = 1.959963984540054

StopWhy = FrontierStop
STOP_TEXT: Final[Mapping[StopWhy, str]] = {
    "settled": "no arm's frontier probability is uncertain after a batch that dropped nothing",
    "one_arm": "one arm is left",
    "tasks": "the selection tasks ran out",
    "budget": "the budget cannot hold the next batch",
}

# --- The spec -------------------------------------------------------------------------------


class FrontierRole(Value):
    """One of the agent's modules and the profile's options it may run on (note 106 §1)."""

    role: Identifier
    options: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        if len(set(self.options)) != len(self.options):
            raise ValueError(f"the role {self.role!r} names an option twice")
        if BASELINE in self.options:
            raise ValueError(f"{BASELINE!r} is the arm of the profile's own route, not an option")
        return self


class FrontierBudget(Value):
    """The run's cap in euros, every role's spend counted; work starts only when its estimate
    fits with `headroom` to spare."""

    eur: float = Field(gt=0, allow_inf_nan=False)
    usd_per_eur: float = Field(default=1.10, gt=0, allow_inf_nan=False)
    rate_date: str | None = None
    headroom: float = Field(default=0.1, ge=0, le=1)

    @property
    def usd(self) -> float:
        return self.eur * self.usd_per_eur


class FrontierPriors(Value):
    """What an episode costs in dollars, every role counted, before the run has measured one."""

    episode_usd: float = Field(default=0.08, gt=0, allow_inf_nan=False)


class FrontierSpec(Value):
    """`constitution/experiments/<name>.yaml` with `kind: frontier` (design note 106 §5)."""

    version: Literal[0]
    kind: Literal["frontier"]
    agent: Identifier
    department: Identifier
    roles: tuple[FrontierRole, ...] = Field(min_length=1)
    batch: int = Field(default=6, ge=1)
    budget: FrontierBudget
    seeds: tuple[int, ...] = Field(default=(0,), min_length=1)
    samples: int = Field(default=SAMPLES, ge=1)
    priors: FrontierPriors = FrontierPriors()
    # Design note 123 (plan decision 27): the profile the file names and its arms resolved by
    # model and reasoning level (`habitat_core.model_arms`); omitted when unset, so a spec
    # built in code keeps its digest.
    profile: str | None = Field(default=None, exclude_if=lambda v: v is None)
    arms: tuple[ResolvedArm, ...] = Field(default=(), exclude_if=lambda v: not v)

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        names = [r.role for r in self.roles]
        twice = sorted({name for name in names if names.count(name) > 1})
        if twice:
            raise ValueError(f"a role is searched once; {', '.join(twice)} is named twice")
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("a seed is named once")
        return self


def load_frontier_spec(data: object, file: str) -> FrontierSpec | Problems:
    """The spec, or every structural problem naming its field."""
    try:
        return FrontierSpec.model_validate(data)
    except ValidationError as error:
        return tuple(
            Problem(
                code="invalid_experiment",
                message=item["msg"],
                file=file,
                path=".".join(str(part) for part in item["loc"]) or None,
            )
            for item in error.errors(include_input=False, include_url=False)
        )


def frontier_roles(spec: FrontierSpec, agent: AgentManifest) -> tuple[str, ...]:
    """Every role a run calls: each module on the profile's route, each searched option as
    `<role>@<option>` (note 099), and the department's customer simulator."""
    return (
        *(f"agent.{agent.id}.{module}" for module in agent.modules),
        *(f"agent.{agent.id}.{r.role}@{option}" for r in spec.roles for option in r.options),
        f"customer.{spec.department}",
    )


def frontier_problems(
    spec: FrontierSpec,
    file: str,
    *,
    agent: AgentManifest | None,
    options: Collection[str],
    unpriced: Collection[str] = (),
) -> Problems:
    """What the workspace and the profile refuse (B106.1): an agent the workspace lacks, a
    department it holds no badge for, a role that is not one of its modules, an option the
    profile does not declare, and roles the run calls without a price (`unpriced`)."""

    def problem(message: str, path: str) -> Problem:
        return Problem(code="invalid_experiment", message=message, file=file, path=path)

    found: list[Problem] = []
    if agent is None:
        found.append(problem(f"no agent {spec.agent!r} in the workspace", "agent"))
    elif spec.department not in agent.badges:
        found.append(problem(f"{agent.id} has no badge for {spec.department!r}", "department"))
    for index, role in enumerate(spec.roles):
        if agent is not None and role.role not in agent.modules:
            found.append(
                problem(
                    f"{agent.id} has no module {role.role!r}: a frontier searches the agent's own "
                    f"modules ({', '.join(agent.modules)}; design note 106)",
                    f"roles.{index}.role",
                )
            )
        missing = [option for option in role.options if option not in options]
        if missing:
            found.append(
                problem(
                    "the profile declares no model option "
                    + ", ".join(repr(option) for option in missing),
                    f"roles.{index}.options",
                )
            )
    if unpriced:
        found.append(
            problem(
                "a budget in euros needs a price for every role the run calls; these have none: "
                + ", ".join(sorted(unpriced)),
                "budget.eur",
            )
        )
    return tuple(found)


def frontier_run_name(name: str, seed: int) -> str:
    """The quarantined run of one seed, named as an experiment's arm."""
    return f"exp-{name}-{FRONTIER_ARM}-s{seed}"


# --- The draw and the arms ----------------------------------------------------------------


def selection_order(tasks: Iterable[str], *, seed: int, department: str) -> tuple[str, ...]:
    """The selection tasks in the order the seed fixes, whatever order they are listed in."""
    return tuple(
        sorted(set(tasks), key=lambda task: (uniform(seed, "frontier", department, task), task))
    )


def draw_digest(
    ordered: Sequence[str], *, lock: str, department: str, seed: int, batch: int
) -> str:
    """The digest a frontier's record names for its draw (B104.8, B106.11)."""
    body = {
        "lock": lock,
        "department": department,
        "seed": seed,
        "batch": batch,
        "tasks": list(ordered),
    }
    return "sha256:" + sha256_hex(canonical_json(body))


def arms_of(role: FrontierRole) -> tuple[str, ...]:
    """A role's arms: the profile's own route, then its options in the spec's order."""
    return (BASELINE, *role.options)


def model_choice(
    spec: FrontierSpec, index: int, arm: str, picks: Mapping[str, str]
) -> dict[str, str]:
    """The model choice of `arm` of the role at `index`: every earlier role on its pick, the
    role on the arm, every other module on the profile's route, which the map leaves out
    (B106.10)."""
    earlier = {
        role.role: picks[role.role]
        for role in spec.roles[:index]
        if picks.get(role.role, BASELINE) != BASELINE
    }
    mine = {} if arm == BASELINE else {spec.roles[index].role: arm}
    return {**earlier, **mine}


# --- The run's log ------------------------------------------------------------------------


class RoleRun(Value):
    """One role's search as the run's log holds it: its batches in order, its drops, its pick."""

    role: str
    batches: tuple[FrontierBatchPlayed, ...] = ()
    drops: tuple[FrontierArmDropped, ...] = ()
    chosen: FrontierChosen | None = None

    @property
    def dropped(self) -> frozenset[str]:
        return frozenset(drop.arm for drop in self.drops)

    def played(self) -> tuple[str, ...]:
        """The selection tasks the search played, in order."""
        return tuple(dict.fromkeys(o.task_id for b in self.batches for o in b.outcomes))

    def outcomes(self, arm: str) -> tuple[FrontierOutcome, ...]:
        return tuple(o for b in self.batches for o in b.outcomes if o.arm == arm)

    def records(self, arms: Sequence[str]) -> tuple[ArmRecord, ...]:
        return tuple(
            ArmRecord(
                arm=arm,
                outcomes=tuple(
                    TaskOutcome(task=o.task_id, passed=o.passed, cost=o.cost_usd or 0.0)
                    for o in self.outcomes(arm)
                ),
            )
            for arm in arms
        )


def role_runs(log: Iterable[Envelope]) -> dict[str, RoleRun]:
    """Each searched role's record in the run's log, in the order the roles were searched."""
    batches: dict[str, list[FrontierBatchPlayed]] = {}
    drops: dict[str, list[FrontierArmDropped]] = {}
    chosen: dict[str, FrontierChosen] = {}
    for envelope in log:
        match envelope.payload:
            case FrontierBatchPlayed() as played:
                batches.setdefault(played.role, []).append(played)
            case FrontierArmDropped() as dropped:
                drops.setdefault(dropped.role, []).append(dropped)
            case FrontierChosen() as picked:
                chosen[picked.role] = picked
            case _:
                pass
    roles = dict.fromkeys((*batches, *drops, *chosen))
    return {
        role: RoleRun(
            role=role,
            batches=tuple(batches.get(role, ())),
            drops=tuple(drops.get(role, ())),
            chosen=chosen.get(role),
        )
        for role in roles
    }


def batch_seed(seed: int, role: str, batch: int) -> int:
    """The frontier probability's seed after one batch of one role's search."""
    return int(uniform(seed, "frontier-elimination", role, batch) * 2**32)


def last_elimination(run: RoleRun, *, seed: int, samples: int) -> Elimination | None:
    """The elimination after the search's last batch, among the arms that played it; none
    before a batch. Deterministic, so a resumed run reads what the first attempt decided."""
    if not run.batches:
        return None
    last = run.batches[-1]
    arms = tuple(dict.fromkeys(o.arm for o in last.outcomes))
    return eliminate(
        run.records(arms), seed=batch_seed(seed, run.role, last.batch), samples=samples
    )


def drop_events(role: str, batch: int, elimination: Elimination) -> tuple[FrontierArmDropped, ...]:
    """Every drop of a batch, once per reason, with the dominating arm and its e-values when
    the reason is domination (B106.7)."""
    return tuple(
        FrontierArmDropped(
            role=role,
            batch=batch,
            arm=drop.arm,
            reason=reason,
            by=by.by if by is not None else None,
            probability=drop.probability,
            e_success=by.success if by is not None else None,
            e_cost=by.cost if by is not None else None,
        )
        for drop in elimination.drops
        for reason in drop.reasons
        for by in ((drop.dominated_by if reason == "dominated" else None),)
    )


def next_stop(*, survivors: int, last: Elimination | None, remaining: int) -> StopWhy | None:
    """Why the search stops before its next batch, or none: one arm left or the frontier rule
    (B106.8) after a batch, or no selection task left. The budget is the meter's."""
    if last is not None:
        if survivors <= 1:
            return "one_arm"
        probabilities = (last.probabilities[arm] for arm in last.survivors)
        if should_stop(probabilities, dropped_last_batch=bool(last.drops)):
            return "settled"
    if remaining <= 0:
        return "tasks"
    return None


# --- The budget -------------------------------------------------------------------------------


def episode_estimate(runs: Iterable[RoleRun], prior: float) -> float:
    """Dollars per episode: the run's recorded spend over its recorded episodes, every role and
    batch counted, else the prior."""
    batches = [b for run in runs for b in run.batches]
    episodes = sum(len(b.outcomes) for b in batches)
    return sum(b.spend.usd for b in batches) / episodes if episodes else prior


def fits(spent: float, estimate: float, budget: FrontierBudget) -> bool:
    """Whether work estimated at `estimate` dollars fits the budget after `spent`, with its
    headroom, as the meter admits it (note 103)."""
    return (spent + estimate) * (1 + budget.headroom) <= budget.usd + EPSILON


# --- The pick -------------------------------------------------------------------------------


def arm_outcomes(
    run: RoleRun, arms: Sequence[str], *, usd_per_eur: float
) -> tuple[ArmOutcome, ...]:
    """Each arm's estimates per case for the utility: its posterior mean success, its mean
    model cost in euros and its mean handoffs."""

    def one(arm: str) -> ArmOutcome:
        found = run.outcomes(arm)
        passed = sum(o.passed for o in found)
        return ArmOutcome(
            arm=arm,
            success=(1 + passed) / (2 + len(found)),
            cost=statistics.fmean(o.cost_usd or 0.0 for o in found) / usd_per_eur,
            handoffs=statistics.fmean(o.handoffs for o in found),
        )

    return tuple(one(arm) for arm in arms)


def choose(
    run: RoleRun,
    survivors: Sequence[str],
    utility: UtilityManifest,
    *,
    usd_per_eur: float,
    last: Elimination | None,
    lock: str,
    draw: str,
    stopped: StopWhy | None = None,
) -> FrontierChosen:
    """The role's pick: the surviving arm with the least expected cost per case, each survivor's
    U and h-range, the last batch's frontier probabilities, and the digests (B106.9, B106.11)."""
    found = pick(arm_outcomes(run, survivors, usd_per_eur=usd_per_eur), utility)
    return FrontierChosen(
        role=run.role,
        pick=found.arm,
        utility={a.arm: round(a.expected, 9) for a in found.arms},
        h_ranges={a.arm: a.h_range for a in found.arms if a.h_range is not None},
        probabilities=dict(last.probabilities) if last is not None else {},
        lock=lock,
        draw=draw,
        stopped=stopped,
    )


# --- The plan and the report ----------------------------------------------------------------


def plan_lines(
    spec: FrontierSpec,
    name: str,
    *,
    profile: str,
    models: Mapping[str, Mapping[str, str]],
    tasks: int,
) -> tuple[str, ...]:
    """What a run would play and what a batch is estimated to cost, from the spec's prior;
    `models` names each role's arms' models, `tasks` counts the selection tasks."""
    budget = spec.budget
    prior = spec.priors.episode_usd
    rate = f", rate of {budget.rate_date}" if budget.rate_date else ""
    lines = [
        f"Model frontier `{name}` on the `{profile}` profile: agent {spec.agent}, department "
        f"{spec.department}",
        f"Budget per run: €{budget.eur:.2f} (${budget.usd:.2f} at {budget.usd_per_eur} dollars "
        f"per euro{rate}), {budget.headroom:.0%} headroom; seeds {list(spec.seeds)}",
        f"Selection tasks: {tasks} in a seeded order, batches of {spec.batch}; each role's "
        "search takes them from the start",
    ]
    first = min(spec.batch, tasks)
    total = 0.0
    for index, role in enumerate(spec.roles):
        arms = arms_of(role)
        named = models.get(role.role, {})
        lines.append(
            f"Role {role.role} ({index + 1} of {len(spec.roles)}): {len(arms)} arms: "
            + ", ".join(f"{arm} {named.get(arm, '?')}" for arm in arms)
        )
        episodes = len(arms) * first
        cost = episodes * prior
        total += cost
        verdict = "fits" if fits(0.0, cost, budget) else "does NOT fit"
        lines.append(
            f"  a batch: {episodes} episodes, about ${cost:.2f} at ${prior:.3f} per episode "
            f"(the spec's prior until measured): {verdict} the budget"
        )
    verdict = "fits" if fits(0.0, total, budget) else "does NOT fit"
    lines.append(f"One batch of every role: about ${total:.2f}: {verdict} the budget")
    return tuple(lines)


def _wilson(successes: int, n: int) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    rate, z2 = successes / n, Z95**2
    centre = (rate + z2 / (2 * n)) / (1 + z2 / n)
    half = Z95 * math.sqrt(rate * (1 - rate) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def _cost_text(costs: Sequence[float]) -> str:
    mean = statistics.fmean(costs)
    if len(costs) < 2:
        return f"${mean:.4f}"
    half = Z95 * statistics.stdev(costs) / math.sqrt(len(costs))
    return f"${mean:.4f} [{max(0.0, mean - half):.4f}, {mean + half:.4f}]"


def _range_text(found: HRange | None) -> str:
    if found is None:
        return "none"
    high = "inf" if found.high is None else f"{found.high:.3g}"
    return f"[{found.low:.3g}, {high})"


def _arm_line(run: RoleRun, arm: str, probability: float | None, utility: ArmUtility | None) -> str:
    found = run.outcomes(arm)
    passed = sum(o.passed for o in found)
    low, high = _wilson(passed, len(found))
    costs = [o.cost_usd or 0.0 for o in found]
    per_resolved = f"${sum(costs) / passed:.4f}" if passed else "-"
    head = (
        f"  {arm:<14} {passed}/{len(found)} {passed / max(len(found), 1):.2f} "
        f"[{low:.2f}, {high:.2f}]  {_cost_text(costs) if costs else '-'}  "
        f"per resolved {per_resolved}  P(frontier) "
        + ("-" if probability is None else f"{probability:.2f}")
    )
    drops = [d for d in run.drops if d.arm == arm]
    if drops:
        why = "; ".join(
            d.reason
            if d.by is None
            else f"dominated by {d.by} (e {d.e_success:.0f}, {d.e_cost:.0f})"
            for d in drops
        )
        return f"{head}  dropped after batch {drops[0].batch}: {why}"
    if utility is None:
        return head
    return (
        f"{head}  U €{utility.expected:.3f} (h low/high €{utility.at_h_low:.3f}/"
        f"{utility.at_h_high:.3f}, w low/high €{utility.at_w_low:.3f}/{utility.at_w_high:.3f})"
        f"  h-range {_range_text(utility.h_range)}"
    )


def render_frontier(
    spec: FrontierSpec,
    runs: Mapping[str, RoleRun],
    utility: UtilityManifest,
    *,
    seed: int,
    stops: Mapping[str, StopWhy] | None = None,
) -> str:
    """Each role's frontier (note 106 §4): every arm's success and cost per episode with 95%
    intervals (Wilson; the mean's normal interval), cost per resolved task, its frontier
    probability after the last batch, and a survivor's U at (h, w) and at the sensitivity
    values, with its h-range."""
    h, w = utility.h, utility.w
    lines = [
        f"Utility: h €{h.eur:.2f} per failed case (€{h.low:.2f} to €{h.high:.2f}), w "
        f"€{w.eur:.3f} per person-minute (€{w.low:.3f} to €{w.high:.3f}), "
        f"{utility.handoff_minutes:g} minutes per handoff",
        "Selection results choose the model layer's candidate; they are never findings "
        "(design note 104). Cost per resolved task is for comparison with published "
        "leaderboards and is unstable at low success.",
    ]
    for role in spec.roles:
        run = runs.get(role.role, RoleRun(role=role.role))
        why = (stops or {}).get(role.role) or (run.chosen.stopped if run.chosen else None)
        stopped = f"; stopped: {STOP_TEXT[why]}" if why is not None else ""
        if not run.batches:
            lines.append(f"Role {role.role}: not searched{stopped}")
            continue
        survivors = [a for a in arms_of(role) if a not in run.dropped and run.outcomes(a)]
        rate = spec.budget.usd_per_eur
        found = pick(arm_outcomes(run, survivors, usd_per_eur=rate), utility) if survivors else None
        chosen = run.chosen.pick if run.chosen is not None else "none yet"
        lines.append(
            f"Role {role.role}: pick {chosen}; {len(run.batches)} "
            f"batch{'' if len(run.batches) == 1 else 'es'}, {len(run.played())} tasks{stopped}"
        )
        last = last_elimination(run, seed=seed, samples=spec.samples)
        probabilities = last.probabilities if last is not None else {}
        by_arm = {a.arm: a for a in found.arms} if found is not None else {}
        lines.extend(
            _arm_line(run, arm, probabilities.get(arm), by_arm.get(arm))
            for arm in arms_of(role)
            if run.outcomes(arm)
        )
    return "\n".join(lines)
