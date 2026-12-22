"""The registered confirmation of an experiment run (design note 170).

Under a spec's `harness.confirm` an experiment run that ends with an adoption in effect
registers one confirmation of the configuration in effect against the experiment run's start,
after the end check, and plays it on fresh held-out groups (B170.19):

1. **Register** (B170.1, B170.3, B170.11 to B170.13): the members are the held-out groups of
   the changed agents that the membership selects from control's feature table, the fresh
   ones those no experiment in the record used, up to the cap drawn by the experiment run's
   seed. The registration is recorded before any play (`ConfirmationRegistered`); a pool
   too small to cross the registered threshold with every group won is registered as
   insufficient and plays nothing.
2. **Play** (B170.13, B170.20): both arms on every group with the same seeds, in two
   batches by the group's first arm, recorded as replays of the purpose "confirmation":
   held-out uses in the register, so the groups are no longer fresh.
3. **Read once** (B170.4, B170.14 to B170.16): the sign test over untied groups at the
   registered threshold, Tango's bound, note 166's line beside, and the slices: the end
   check's visits against the reference by Newcombe's bound, the record's past harms, and the
   plans' named risks, which no feature of the commerce environment selects (inconclusive
   coverage). The reading is recorded once (`ConfirmationRead`).

Everything is a function of the run's log and its chain's: a registration recorded is played
under its own digest and never computed again, a batch recorded is not played again, and a
reading recorded is the experiment run's one look. No agent's ask, tool or move reaches this
module: it is control's.
"""
# pyright: reportPrivateUsage=false

from collections.abc import Mapping, Sequence
from typing import Final

from habitat_core.classes import SURVEY, base_task
from habitat_core.confirmation import (
    ConfirmationReading,
    ConfirmationRegistration,
    GroupOutcome,
    confirmation_problem,
    group_outcome,
    read_confirmation,
    register_confirmation,
)
from habitat_core.events import (
    CheckPlayed,
    ConfirmationRead,
    ConfirmationRegistered,
    PlanRecorded,
    VisitsReplayed,
)
from habitat_core.evidence import EvaluationRegister
from habitat_core.evidence_rows import agent_digest, register_of
from habitat_core.lab import ConfirmSpec
from habitat_core.lab_types import LabConfig, VisitRecord, VisitTarget, VisitVerdict, lab_config_id
from habitat_core.membership import FeatureValue, Predicate, default_predicate
from habitat_core.protection import (
    SliceReading,
    not_selectable,
    required_slices,
    unpaired,
    unreadable,
)
from habitat_core.scenarios import replay_verdict

from habitat_control.shell.lab_checks import history, start_config
from habitat_control.shell.lab_decisions import in_effect
from habitat_control.shell.lab_harness import _Loop
from habitat_control.shell.lab_scenarios import _in_effect, _recorded, _scenarios

# How a confirmation's works are named: `confirm-<experiment run>-<digest>-<agent>-<first>`.
WORK: Final = "confirm"
# The plans' named risks: no feature of the commerce environment's table selects their cases.
RISK_UNSTATED: Final = "which cases a plan's named risk is about"
# The layer a confirmation's replays are recorded under: it confirms the configuration in
# effect whatever layers its adoptions changed, and the harness lab records its replays so.
LAYER: Final = "harness"


def confirm_spec(loop: _Loop) -> ConfirmSpec | None:
    harness = loop.spec.harness
    return harness.confirm if harness is not None else None


def _opened(loop: _Loop) -> int:
    """The first learning loop of the loop's experiment run."""
    from habitat_control.shell.lab_moves import _run_loops

    return min(n for n, _ in _run_loops(loop))


def _register(loop: _Loop, own: Sequence[object]) -> EvaluationRegister:
    """B170.1, B170.20: every held-out use in the record: the experiment's own replays, and
    those of other experiments' runs as the executor measured them."""
    mine = [(loop.experiment, r) for r in own if isinstance(r, VisitsReplayed)]
    others = [
        (m.experiment, r)
        for m in _scenarios(loop.runner).recorded_measurements()
        if m.experiment != loop.experiment
        for r in m.replays
    ]  # fmt: skip
    return register_of([*mine, *others])


def _table(
    loop: _Loop, agents: Sequence[str]
) -> tuple[dict[str, dict[str, FeatureValue]], dict[str, VisitTarget]]:
    """Control's feature table of the changed agents' held-out groups, and each group's
    target. The commerce environment states the department, the agent and the family (the
    base task); it states no `requires` or `ending` for a group before it is played."""
    executor = _scenarios(loop.runner)
    features: dict[str, dict[str, FeatureValue]] = {}
    targets: dict[str, VisitTarget] = {}
    for agent in agents:
        store = loop.plan.stores[agent]
        for task, part in sorted(executor.partitions(agent, store).items()):
            group = base_task(task)
            if part != "held_out" or group in features:
                continue
            features[group] = {"department": store, "agent": agent, "family": group}
            targets[group] = VisitTarget(
                scenario=SURVEY, journey="", visit=0, store=store, task=task, run="",
                episode="", agent=agent,
            )  # fmt: skip
    return features, targets


def _risks(loop: _Loop, found: Sequence[object]) -> tuple[str, ...]:
    """The named risks of the plans whose adoptions are in effect."""
    effective = set(in_effect(loop, found))
    return tuple(
        sorted(
            {
                p.plan.at_risk.strip() for p in found
                if isinstance(p, PlanRecorded) and p.loop in effective and p.plan.at_risk.strip()
            }
        )
    )  # fmt: skip


def _slices(
    loop: _Loop, found: Sequence[object], checks: Sequence[CheckPlayed], tolerance: float
) -> tuple[SliceReading, ...]:
    """B170.15, B170.16: the slices required of the confirmation, read: each visit of the
    processes from the latest end check against the reference (Newcombe), a past harm the
    same way, and a plan's named risk as inconclusive coverage."""
    ends = [
        c for c in found
        if isinstance(c, CheckPlayed) and c.kind in ("end", "repeat")
        and c.experiment_run == loop.experiment_run
    ] or list(checks)  # fmt: skip
    verdicts: dict[str, VisitVerdict] = {v.visit: v for v in ends[-1].verdicts} if ends else {}
    harms = tuple(
        sorted(
            {
                v.visit for c in found
                if isinstance(c, CheckPlayed) and c.experiment_run != loop.experiment_run
                for v in c.broken
            }
        )
    )  # fmt: skip
    wanted = required_slices(
        tools=(), visits=tuple(sorted(verdicts)), past_harms=harms, risks=_risks(loop, found),
        tolerance=tolerance,
    )  # fmt: skip
    read: list[SliceReading] = []
    for item in wanted:
        verdict = verdicts.get(item.name)
        if item.source in ("process", "past harm") and verdict is not None and verdict.readable:
            read.append(
                unpaired(
                    item, verdict.after, verdict.after_plays, verdict.before,
                    verdict.before_plays,
                )
            )  # fmt: skip
        elif item.source in ("process", "past harm"):
            read.append(unreadable(item))
        else:
            read.append(not_selectable(item, RISK_UNSTATED))
    return tuple(read)


def _batches(
    registration: ConfirmationRegistration, targets: Mapping[str, VisitTarget]
) -> list[tuple[str, str, tuple[str, ...]]]:
    """The registration's groups in batches of one agent and one first arm, in a fixed
    order: (agent, first arm, groups)."""
    found: dict[tuple[str, str], list[str]] = {}
    for seeds in registration.seeds:
        found.setdefault((targets[seeds.group].agent, seeds.first), []).append(seeds.group)
    return [(agent, first, tuple(groups)) for (agent, first), groups in sorted(found.items())]


def _play(
    loop: _Loop,
    registration: ConfirmationRegistration,
    targets: Mapping[str, VisitTarget],
    change: LabConfig,
    start: LabConfig,
) -> tuple[list[GroupOutcome], list[VisitRecord]]:
    """B170.13: each batch played once with both arms, the first arm first, the same seeds
    in both; a batch recorded is read and not played again."""
    runner = loop.runner
    recorded = {
        r.cohort: r for r in _recorded(runner, VisitsReplayed) if r.purpose == "confirmation"
    }
    outcomes: list[GroupOutcome] = []
    played: list[VisitRecord] = []
    tag = registration.digest.removeprefix("sha256:")[:12]
    for agent, first, groups in _batches(registration, targets):
        work = f"{WORK}-{registration.experiment_run}-{tag}-{agent}-{first}"
        replayed = recorded.get(work)
        batch = tuple(targets[g] for g in groups)
        if replayed is None:
            configs = (change, start) if first == "change" else (start, change)
            arms = _scenarios(runner).replay_visits(configs, batch, registration.plays, work, 1)
            changed, unchanged = (arms[0], arms[1]) if first == "change" else (arms[1], arms[0])
            flat_changed = [v for t in changed for v in t]
            flat_unchanged = [v for t in unchanged for v in t]
            replayed = VisitsReplayed(
                step=loop.number, layer=LAYER, agent=agent, candidate=change, targets=batch,
                changed=changed, unchanged=unchanged,
                verdict=replay_verdict(
                    flat_changed, flat_unchanged, "quality", margin=0.0, by_task=True
                ),
                purpose="confirmation",
                assigned=tuple(tuple(range(1, registration.plays + 1)) for _ in batch),
                cohort=work,
            )  # fmt: skip
            runner.append(replayed)
            played += [*flat_changed, *flat_unchanged]
        for group, with_change, without in zip(
            groups, replayed.changed, replayed.unchanged, strict=True
        ):
            outcomes.append(
                group_outcome(group, [v.outcome for v in with_change], [v.outcome for v in without])
            )
    return outcomes, played


def confirm(loop: _Loop, checks: Sequence[CheckPlayed]) -> ConfirmationRead | None:
    """B170.19: the experiment run's registered confirmation, after its end check; none
    without `harness.confirm` (B170.9) or without an adoption in effect. Its reading once
    recorded is returned and nothing is played again (B170.4)."""
    spec = confirm_spec(loop)
    if spec is None:
        return None
    runner, number = loop.runner, loop.experiment_run
    read = next(
        (r for r in _recorded(runner, ConfirmationRead) if r.experiment_run == number), None
    )
    if read is not None:
        return read
    found = history(loop)
    change = _in_effect(runner, loop.start)
    start = start_config(loop, _opened(loop))
    harness = loop.spec.harness
    assert harness is not None
    agents = tuple(a for a in harness.agents if agent_digest(change, a) != agent_digest(start, a))
    if not agents:
        runner.progress(
            f"learning loop {loop.number}: experiment run {number} ends with no adoption in "
            "effect: nothing to confirm"
        )
        return None
    recorded = [r for r in _recorded(runner, ConfirmationRegistered) if r.experiment_run == number]
    features, targets = _table(loop, agents)
    if recorded:
        # A registration recorded is the one played: it is never computed again, since its own
        # plays have since made its groups used.
        registration = recorded[-1].registration
        asked = registration.model_copy(update={"candidate": lab_config_id(change)})
        problem = confirmation_problem(asked, [r.registration for r in recorded], ())
        if problem is not None or recorded[-1].digest != registration.digest:
            runner.progress(
                f"learning loop {loop.number}: the confirmation of experiment run {number} is "
                f"refused: {problem or 'its registration has changed since it was recorded'}"
            )
            return None
    else:
        predicate = (
            Predicate(clauses=spec.predicate) if spec.predicate else default_predicate(agents)
        )
        registration = register_confirmation(
            experiment=loop.experiment, experiment_run=number, parent=lab_config_id(start),
            candidate=lab_config_id(change), agents=agents,
            departments=tuple(sorted({loop.plan.stores[a] for a in agents})),
            predicate=predicate, features=features, register=_register(loop, found),
            cap=spec.groups, plays=spec.plays, effect_win=spec.effect,
        )  # fmt: skip
        runner.append(
            ConfirmationRegistered(
                loop=loop.number,
                experiment_run=number,
                registration=registration,
                digest=registration.digest,
            )
        )
        runner.progress(
            f"learning loop {loop.number}: confirmation of experiment run {number} registered "
            f"on {len(registration.manifest)} of {registration.fresh} fresh held-out groups: "
            f"{registration.design.text}"
        )
    began = runner.clock()
    if registration.insufficient:
        reading: ConfirmationReading = read_confirmation(registration, [])
        played: list[VisitRecord] = []
    else:
        outcomes, played = _play(loop, registration, targets, change, start)
        reading = read_confirmation(
            registration, outcomes, slices=_slices(loop, found, checks, spec.tolerance)
        )
    done = ConfirmationRead(
        loop=loop.number, experiment_run=number, registration=registration.digest,
        reading=reading, seconds=round(max(0.0, runner.clock() - began), 3),
        tokens=sum(v.tokens for v in played),
    )  # fmt: skip
    runner.append(done)
    runner.progress(f"learning loop {loop.number}, the confirmation: {reading.text}")
    return done
