"""Design note 167: the record read as four records of evidence.

A row of evidence says where it came from: the `source` (the work the organisation receives),
an `observation` (a learning play of an agent as it is) or an `experiment` (an arm the lab
played). One reducer turns rows into a source snapshot, the current observations, the
experiment history and the evaluation register. It is a function of the set of rows: a row
delivered twice, or rows in another order, give the same records (B167.5, B167.19).

Pure: nothing here reads a store. The shell maps what it recorded to rows and gives them here.
"""

import hashlib
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Final, Literal

from pydantic import Field

from .canonical import canonical_json
from .domain import Value

Origin = Literal["source", "observation", "experiment"]
Outcome = Literal["pass", "fail"]
Part = Literal["learning", "held_out", "sealed"]
ArmName = Literal["changed", "unchanged"]
# What one observation came to: its outcome, none (`unknown`), or two that disagree.
CaseState = Literal["pass", "fail", "unknown", "conflicting"]
# A commerce survey is a fixed benchmark sample; an export is a window of a deployment.
Sampling = Literal["benchmark_sample", "export_window"]
Reading = Literal["reproduces", "vanished", "stale", "unobserved"]

# B167.6: what the lab agent can do when a plan's symptom is not in the current observations.
INSTEAD: Final = (
    "ask for a different diagnosis, for a sample that tells two causes apart, or state a "
    "replication as the purpose"
)


class WorkKey(Value):
    """The stable name of a piece of work: in a benchmark the base task family within a
    department, in an export the linked source case within the environment."""

    environment: str = ""
    department: str = ""
    family: str = Field(min_length=1)


def _work_order(work: WorkKey) -> tuple[str, str, str]:
    return (work.environment, work.department, work.family)


class ObservationKey(Value):
    """One play: two runs that reuse a local `case_id` are two observations."""

    run: str
    case_id: str = Field(min_length=1)
    episode: str = ""
    replicate: int = Field(default=0, ge=0)


class EvidenceRow(Value):
    """One row of evidence. `group` is the unit independent of the others (the work key's
    family when empty); `digest` the configuration the play was made on; `batch` the order of
    an observation's batch, a later one larger. An experiment's row names its experiment,
    purpose, candidate, arm and look."""

    origin: Origin
    key: ObservationKey
    work: WorkKey
    group: str = ""
    part: Part | None = None
    agent: str = ""
    outcome: Outcome | None = None
    symptoms: tuple[str, ...] = ()
    failure: str = ""
    digest: str = ""
    process_version: str = ""
    batch: int = Field(default=0, ge=0)
    experiment: str = ""
    purpose: str = ""
    candidate: str = ""
    arm: ArmName | None = None
    look: int | None = Field(default=None, ge=1)


class Case(Value):
    """One observation as the records hold it: every delivery of it merged."""

    key: ObservationKey
    work: WorkKey
    group: str
    part: Part | None = None
    agent: str = ""
    state: CaseState
    symptoms: tuple[str, ...] = ()
    failure: str = ""
    digest: str = ""
    process_version: str = ""
    batch: int = 0


class Tally(Value):
    """B167.13: a class counted at one grain, the observation. The four states add up to
    `selected`; failed is counted, never derived."""

    selected: int = Field(default=0, ge=0)
    passed: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    unknown: int = Field(default=0, ge=0)
    conflicting: int = Field(default=0, ge=0)

    @property
    def text(self) -> str:
        return (
            f"selected {self.selected}: {self.passed} passed, {self.failed} failed, "
            f"{self.unknown} unknown, {self.conflicting} conflicting"
        )


def tally(cases: Iterable[Case]) -> Tally:
    found: dict[CaseState, int] = {"pass": 0, "fail": 0, "unknown": 0, "conflicting": 0}
    for case in cases:
        found[case.state] += 1
    return Tally(
        selected=sum(found.values()), passed=found["pass"], failed=found["fail"],
        unknown=found["unknown"], conflicting=found["conflicting"],
    )  # fmt: skip


class VersionCount(Value):
    version: str
    cases: int
    failed: int


class Demand(Value):
    """How often a class occurs on a source snapshot: the work keys and independent groups
    it failed, its tally, and its failed share of the snapshot's weighted work per 1,000."""

    name: str
    work: int
    groups: int
    tally: Tally
    per_1000: float


class SourceSnapshot(Value):
    """B167.13: a frozen window of the work received: how it was sampled, its weights (none:
    every work key equal) and its distinct cases. Its id is the digest of its content."""

    id: str
    environment: str = ""
    sampling: Sampling = "benchmark_sample"
    weights: tuple[tuple[str, float], ...] = ()
    cases: tuple[Case, ...] = ()

    @property
    def work(self) -> tuple[WorkKey, ...]:
        return tuple({_work_order(case.work): case.work for case in self.cases}.values())

    @property
    def equal_weights(self) -> bool:
        return not self.weights

    def select(self, chosen: Callable[[Case], bool]) -> tuple[Case, ...]:
        return tuple(case for case in self.cases if chosen(case))

    @property
    def versions(self) -> tuple[VersionCount, ...]:
        """B167.18: the snapshot's cases by process version."""
        found: dict[str, list[Case]] = {}
        for case in self.cases:
            found.setdefault(case.process_version, []).append(case)
        return tuple(
            VersionCount(
                version=version, cases=len(cases),
                failed=sum(1 for case in cases if case.state == "fail"),
            )
            for version, cases in sorted(found.items())
        )  # fmt: skip

    @property
    def mixed_versions(self) -> bool:
        return len(self.versions) > 1

    def demand(self, name: str, chosen: Callable[[Case], bool]) -> Demand:
        """A class's demand: each work key's weight times the share of its cases the class
        selects that failed, per 1,000 of the snapshot's weighted work."""
        weights = dict(self.weights)
        by_work: dict[tuple[str, str, str], list[Case]] = {}
        for case in self.cases:
            by_work.setdefault(_work_order(case.work), []).append(case)
        total = sum(weights.get(family, 1.0) for _, _, family in by_work)
        share = 0.0
        hit: list[Case] = []
        for (_, _, family), cases in by_work.items():
            failed = [case for case in cases if case.state == "fail" and chosen(case)]
            hit.extend(failed)
            share += weights.get(family, 1.0) * len(failed) / len(cases)
        return Demand(
            name=name, work=len({_work_order(case.work) for case in hit}),
            groups=len({case.group for case in hit}),
            tally=tally(case for case in self.cases if chosen(case)),
            per_1000=round(1000 * share / total, 1) if total else 0.0,
        )  # fmt: skip


class AgentNow(Value):
    """B167.14: one agent's current observations: the digest in effect, its learning plays
    on that digest (repeats included), and how many of its plays are of another digest."""

    agent: str
    digest: str = ""
    plays: tuple[Case, ...] = ()
    stale: int = Field(default=0, ge=0)

    @property
    def failed(self) -> tuple[Case, ...]:
        return tuple(case for case in self.plays if case.state == "fail")

    def showing(self, symptom: str) -> tuple[Case, ...]:
        return tuple(case for case in self.plays if symptom in case.symptoms)


class CurrentObservations(Value):
    agents: tuple[AgentNow, ...] = ()

    def of(self, agent: str) -> AgentNow:
        return next((a for a in self.agents if a.agent == agent), AgentNow(agent=agent))


class Replayed(Value):
    """B167.15: what the lab's own plays say of one work key: the distinct cases replayed,
    the replicates played and how many failed."""

    work: WorkKey
    cases: int
    replicates: int
    failed: int


class ArmRecord(Value):
    """One arm the lab played: its lineage and what its plays came to."""

    experiment: str
    purpose: str = ""
    candidate: str = ""
    arm: ArmName | None = None
    digest: str = ""
    tally: Tally
    work: int
    groups: int


class ExperimentHistory(Value):
    arms: tuple[ArmRecord, ...] = ()
    replayed: tuple[Replayed, ...] = ()

    def reproducibility(self, chosen: Callable[[WorkKey], bool]) -> tuple[int, int, int]:
        """The distinct cases, the replicates and the failed replicates of the work keys
        `chosen` selects: the uncertainty about a failure, never its frequency."""
        mine = [r for r in self.replayed if chosen(r.work)]
        return (
            sum(r.cases for r in mine), sum(r.replicates for r in mine),
            sum(r.failed for r in mine),
        )  # fmt: skip


class Use(Value):
    experiment: str
    purpose: str = ""
    candidate: str = ""
    look: int | None = None


class GroupUse(Value):
    """B167.16: one held-out group and every use the lab made of it."""

    group: str
    uses: tuple[Use, ...] = ()

    @property
    def looks(self) -> int:
        return len({(use.experiment, use.candidate, use.look) for use in self.uses})


class EvaluationRegister(Value):
    """Control's own: per held-out group, its uses. No agent reads it."""

    groups: tuple[GroupUse, ...] = ()

    @property
    def fresh(self) -> tuple[str, ...]:
        return tuple(g.group for g in self.groups if not g.uses)

    def of(self, group: str) -> GroupUse:
        return next((g for g in self.groups if g.group == group), GroupUse(group=group))


class Evidence(Value):
    source: SourceSnapshot
    current: CurrentObservations
    history: ExperimentHistory
    evaluation: EvaluationRegister
    # B167.2: sealed rows given to the reducer, which are in no record.
    sealed_refused: int = Field(default=0, ge=0)


class SnapshotSpec(Value):
    environment: str = ""
    sampling: Sampling = "benchmark_sample"
    weights: tuple[tuple[str, float], ...] = ()


def _order(row: EvidenceRow) -> str:
    return canonical_json(row.model_dump(mode="json"))


def _state(outcomes: Collection[Outcome | None]) -> CaseState:
    seen = {o for o in outcomes if o is not None}
    if len(seen) > 1:
        return "conflicting"
    if not seen:
        return "unknown"
    return "pass" if "pass" in seen else "fail"


def _case(rows: list[EvidenceRow]) -> Case:
    """Every delivery of one observation as one case: the outcomes compared, the symptoms
    joined, every other field from the delivery that sorts first, whatever order they came."""
    first = min(rows, key=_order)
    return Case(
        key=first.key, work=first.work, group=first.group or first.work.family,
        part=first.part, agent=first.agent, state=_state([row.outcome for row in rows]),
        symptoms=tuple(sorted({s for row in rows for s in row.symptoms})),
        failure=min((row.failure for row in rows if row.failure), default=""),
        digest=first.digest, process_version=first.process_version,
        batch=max(row.batch for row in rows),
    )  # fmt: skip


def _cases(rows: Iterable[EvidenceRow]) -> tuple[Case, ...]:
    found: dict[str, list[EvidenceRow]] = {}
    for row in rows:
        found.setdefault(canonical_json(row.key.model_dump(mode="json")), []).append(row)
    return tuple(_case(found[key]) for key in sorted(found))


def _snapshot(rows: list[EvidenceRow], spec: SnapshotSpec) -> SourceSnapshot:
    cases = _cases(rows)
    body = canonical_json(
        {"spec": spec.model_dump(mode="json"), "cases": [c.model_dump(mode="json") for c in cases]}
    )
    return SourceSnapshot(
        id="sha256:" + hashlib.sha256(body.encode()).hexdigest(),
        environment=spec.environment, sampling=spec.sampling, weights=spec.weights,
        cases=cases,
    )  # fmt: skip


def _current(rows: list[EvidenceRow], incumbent: Mapping[str, str]) -> CurrentObservations:
    by_agent: dict[str, list[Case]] = {}
    for case in _cases(row for row in rows if row.part == "learning"):
        by_agent.setdefault(case.agent, []).append(case)
    found: list[AgentNow] = []
    for agent in sorted(by_agent):
        cases = by_agent[agent]
        # An agent with no digest given is read on the digest of its newest batch.
        digest = incumbent.get(agent)
        if digest is None:
            digest = max(cases, key=lambda case: (case.batch, case.digest)).digest
        plays = tuple(case for case in cases if case.digest == digest)
        found.append(
            AgentNow(agent=agent, digest=digest, plays=plays, stale=len(cases) - len(plays))
        )
    return CurrentObservations(agents=tuple(found))


def _arm_key(row: EvidenceRow) -> tuple[str, str, str, str, str]:
    return (row.experiment, row.purpose, row.candidate, row.arm or "", row.digest)


def _history(rows: list[EvidenceRow]) -> ExperimentHistory:
    arms: dict[tuple[str, str, str, str, str], list[EvidenceRow]] = {}
    for row in rows:
        arms.setdefault(_arm_key(row), []).append(row)
    records: list[ArmRecord] = []
    for key in sorted(arms):
        cases = _cases(arms[key])
        records.append(
            ArmRecord(
                experiment=key[0], purpose=key[1], candidate=key[2],
                arm=arms[key][0].arm, digest=key[4], tally=tally(cases),
                work=len({_work_order(case.work) for case in cases}),
                groups=len({case.group for case in cases}),
            )
        )  # fmt: skip
    by_work: dict[tuple[str, str, str], list[Case]] = {}
    # A play is one replicate whichever arm or experiment it belongs to.
    plays: dict[str, list[EvidenceRow]] = {}
    for row in rows:
        play = canonical_json([*_arm_key(row), row.key.model_dump(mode="json")])
        plays.setdefault(play, []).append(row)
    for key in sorted(plays):
        case = _case(plays[key])
        by_work.setdefault(_work_order(case.work), []).append(case)
    replayed = tuple(
        Replayed(
            work=cases[0].work, cases=len({case.key.case_id for case in cases}),
            replicates=len(cases), failed=sum(1 for case in cases if case.state == "fail"),
        )
        for _, cases in sorted(by_work.items())
    )  # fmt: skip
    return ExperimentHistory(arms=tuple(records), replayed=replayed)


def _register(rows: list[EvidenceRow]) -> EvaluationRegister:
    uses: dict[str, set[Use]] = {}
    for row in rows:
        if row.part != "held_out":
            continue
        found = uses.setdefault(row.group or row.work.family, set())
        if row.origin == "experiment":
            found.add(
                Use(
                    experiment=row.experiment,
                    purpose=row.purpose,
                    candidate=row.candidate,
                    look=row.look,
                )
            )
    return EvaluationRegister(
        groups=tuple(
            GroupUse(
                group=group,
                uses=tuple(
                    sorted(
                        uses[group],
                        key=lambda u: (u.experiment, u.purpose, u.candidate, u.look or 0),
                    )
                ),
            )
            for group in sorted(uses)
        )
    )


def reduce_evidence(
    rows: Iterable[EvidenceRow],
    *,
    spec: SnapshotSpec | None = None,
    incumbent: Mapping[str, str] | None = None,
) -> Evidence:
    """The four records of `rows`. `incumbent` names each agent's digest in effect.

    B167.1: only rows of origin `source` reach the source snapshot. B167.2: a sealed row
    reaches no record. B167.14: a learning play of the source or of an observation is a
    current observation when it was played on the agent's digest in effect."""
    given = list(rows)
    open_rows = [row for row in given if row.part != "sealed"]
    return Evidence(
        source=_snapshot(
            [row for row in open_rows if row.origin == "source"], spec or SnapshotSpec()
        ),
        current=_current(
            [row for row in open_rows if row.origin in ("source", "observation")],
            incumbent or {},
        ),
        history=_history([row for row in open_rows if row.origin == "experiment"]),
        evaluation=_register(open_rows),
        sealed_refused=len(
            {canonical_json(row.model_dump(mode="json")) for row in given if row.part == "sealed"}
        ),
    )  # fmt: skip


class LearnerView(Value):
    """B167.2: what an agent may read of the source: its learning cases, and the held-out
    partition as a count."""

    cases: tuple[Case, ...] = ()
    held_out: int = Field(default=0, ge=0)


def learner_view(evidence: Evidence) -> LearnerView:
    cases = evidence.source.cases
    return LearnerView(
        cases=tuple(case for case in cases if case.part == "learning"),
        held_out=sum(1 for case in cases if case.part == "held_out"),
    )


# --- The residual test (B167.6, B167.17) ---------------------------------------------------------


class Residual(Value):
    """A symptom on the survey a plan was made from and on the agent's current observations:
    cases showing it of cases played, before and now; the failures now by kind; and the plays
    of an older digest."""

    agent: str
    symptom: str
    reading: Reading
    before: tuple[int, int]
    now: tuple[int, int]
    failed_now: int = Field(default=0, ge=0)
    kinds: tuple[tuple[str, int], ...] = ()
    stale: int = Field(default=0, ge=0)

    @property
    def kinds_text(self) -> str:
        return ", ".join(f"{kind} {count}" for kind, count in self.kinds)

    @property
    def text(self) -> str:
        said = (
            f'the symptom "{self.symptom}" was in {self.before[0]} of {self.before[1]} cases '
            f"of the survey the plan was made from"
        )
        if self.reading == "reproduces":
            return f"{said} and is in {self.now[0]} of {self.now[1]} current plays"
        if self.reading == "vanished":
            left = (
                f"{self.failed_now} failed otherwise ({self.kinds_text})"
                if self.failed_now
                else "none failed"
            )
            return f"{said} and in 0 of {self.now[1]} current plays; {left}"
        if self.reading == "stale":
            return (
                f"{said}; the {self.stale} plays in hand are of an earlier configuration and "
                "none is of the one in effect"
            )
        return f"{said}; the agent has no current play"


def residual(evidence: Evidence, agent: str, symptom: str) -> Residual:
    """B167.17: whether `symptom` still occurs for `agent`. Before is the source snapshot's
    learning cases of the agent, the baseline, which stays as it was."""
    baseline = [
        case for case in evidence.source.cases
        if case.agent == agent and case.part == "learning"
    ]  # fmt: skip
    now = evidence.current.of(agent)
    showing = len(now.showing(symptom))
    kinds: dict[str, int] = {}
    for case in now.failed:
        kinds[case.failure or "unlocated"] = kinds.get(case.failure or "unlocated", 0) + 1
    if not now.plays:
        reading: Reading = "stale" if now.stale else "unobserved"
    else:
        reading = "reproduces" if showing else "vanished"
    return Residual(
        agent=agent, symptom=symptom, reading=reading,
        before=(sum(1 for case in baseline if symptom in case.symptoms), len(baseline)),
        now=(showing, len(now.plays)), failed_now=len(now.failed),
        kinds=tuple(sorted(kinds.items(), key=lambda item: (-item[1], item[0]))),
        stale=now.stale,
    )  # fmt: skip


def continue_problem(found: Residual) -> str | None:
    """B167.6: why a plan with this residual may not be continued; none when its symptom
    reproduces."""
    if found.reading == "reproduces":
        return None
    return f"{found.reading}: {found.text}. To go on, {INSTEAD}"


# --- Conclusions and what they rest on (B167.18) -------------------------------------------------


class Conclusion(Value):
    """Something concluded from the records: its kind, what it is about, and the snapshot and
    the digests it rests on."""

    kind: str
    about: str
    snapshot: str
    digests: tuple[str, ...] = ()


class Standing(Value):
    conclusion: Conclusion
    stands: bool
    why: str = ""


def standing(
    conclusions: Iterable[Conclusion], snapshot: str, digests: Collection[str]
) -> tuple[Standing, ...]:
    """Each conclusion with whether it stands on the snapshot and the digests now in effect.
    One that does not is invalidated with the reason, and stays listed."""
    found: list[Standing] = []
    for conclusion in conclusions:
        gone = [d for d in conclusion.digests if d not in digests]
        if conclusion.snapshot != snapshot:
            found.append(
                Standing(conclusion=conclusion, stands=False, why="the source snapshot changed")
            )
        elif gone:
            found.append(
                Standing(
                    conclusion=conclusion, stands=False,
                    why=f"no longer in effect: {', '.join(gone)}",
                )
            )  # fmt: skip
        else:
            found.append(Standing(conclusion=conclusion, stands=True))
    return tuple(found)
