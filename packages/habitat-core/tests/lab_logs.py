"""Builders for layer experiment runs (design note 098) used across the tests."""

from datetime import UTC, datetime, timedelta

from habitat_core.events import (
    Actor,
    AgentRef,
    DepartmentRef,
    ExperimentStarted,
    LabMeasured,
    LabPlanned,
    LabStepped,
    LabStopped,
    Log,
    Payload,
    RunStarted,
    append,
)
from habitat_core.gate import ArmSummary, PairedSummary, SealedEvidence
from habitat_core.lab import pair
from habitat_core.lab_types import (
    Estimates,
    LabConfig,
    LabLayer,
    PanelItem,
    PanelRun,
    SpendTotal,
    StepOutcome,
)
from habitat_core.town import default_layout

RUN = "exp-layers-test-layers-s0"
T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="control")
BASELINE = LabConfig(context="sha256:" + "c" * 64)
ITEMS = tuple(PanelItem(department="retail", task_id=str(i), seed=0) for i in range(10))


def add(log: Log, payload: Payload, minutes: int = 1) -> Log:
    return append(
        log, run=RUN, at=T0 + timedelta(minutes=minutes * len(log)), actor=SYSTEM, payload=payload
    )


def runs(passes: int, usd: float = 0.1, tokens: int = 100_000) -> tuple[PanelRun, ...]:
    """Ten panel runs, the first `passes` of them passing."""
    return tuple(
        PanelRun(
            department=i.department,
            task_id=i.task_id,
            seed=i.seed,
            passed=index < passes,
            spend_usd=usd,
            tokens=tokens,
            seconds=60.0,
            episode_id=f"e{index}",
        )
        for index, i in enumerate(ITEMS)
    )


def spend(usd: float, family: str = "episodes") -> SpendTotal:
    return SpendTotal(usd=usd, tokens=int(usd * 1_000_000), by_family={family: usd})  # type: ignore[dict-item]


def planned(
    profile: str = "fast", layers: tuple[LabLayer, ...] = ("prompt", "harness")
) -> LabPlanned:
    return LabPlanned(
        experiment="layers-test",
        seed=0,
        agent="ava",
        departments=("retail",),
        profile=profile,
        publishable=profile == "fast",
        budget_eur=8.0,
        budget_usd=8.8,
        budget_tokens=None,
        usd_per_eur=1.10,
        rate_date="2026-10-10",
        layers=layers,
        panel=ITEMS,
        baseline=BASELINE,
        estimates=Estimates(
            episode_usd=0.1, episode_tokens=100_000, round_usd=0.05, measurement_usd=2.0
        ),
        models={"agent.ava.resolve": "gemini-3.5-flash-lite"},
        options={},
        prices="2026-10-09",
        commit="abc1234",
        policy={},
    )


def step(
    index: int,
    layer: str,
    candidate: LabConfig,
    incumbent: LabConfig,
    mine: tuple[PanelRun, ...],
    theirs: tuple[PanelRun, ...] | None,
    outcome: StepOutcome,
    usd: float,
) -> LabStepped:
    return LabStepped(
        step=index,
        layer=layer,  # type: ignore[arg-type]
        phase="baseline" if layer == "baseline" else "probe",
        incumbent=incumbent,
        candidate=candidate,
        runs=mine,
        paired=pair(mine, theirs) if theirs is not None else None,
        outcome=outcome,
        reasons=("test",),
        spend=spend(usd),
        seconds=600.0,
        round=None,
        episodes=len(mine),
    )


def sealed(final: float, baseline: float, n: int = 10) -> SealedEvidence:
    def arm(rate: float) -> ArmSummary:
        return ArmSummary(rate=rate, handoff_rate=0.0, tokens=0, episodes=n, alarms=0)

    return SealedEvidence(
        pooled=PairedSummary(
            n=n,
            repeats=1,
            confidence=0.95,
            candidate=arm(final),
            incumbent=arm(baseline),
            diff=final - baseline,
            low=final - baseline - 0.2,
            high=final - baseline + 0.2,
            excluded=0,
        ),
        departments=(),
        sampled=n,
    )


def run_started(profile: str = "fast") -> RunStarted:
    return RunStarted(
        run_id=RUN,
        workspace="commerce-demo",
        profile=profile,
        seed=0,
        departments=(DepartmentRef(id="retail", name="Web shop", domain="retail"),),
        agents=(AgentRef(id="ava", name="Ava", badges=("retail", "airline")),),
        layout=default_layout(("retail",)),
    )


def finished_run(profile: str = "fast") -> Log:
    """Baseline 4 of 10; prompt promoted at 7 of 10; harness regressed at 4 of 10 (from 7);
    a sealed measurement; the run's stop with the meter's total."""
    prompted = BASELINE.model_copy(update={"context": "sha256:" + "d" * 64})
    harnessed = prompted.model_copy(update={"harness": "sha256:" + "e" * 64})
    base, better, worse = runs(4), runs(7), runs(4)
    log: Log = ()
    log = add(log, run_started(profile))
    log = add(
        log,
        ExperimentStarted(
            experiment="layers-test", arm="layers", seed=0, spec="sha256:" + "f" * 64, overrides={}
        ),
    )
    log = add(log, planned(profile))
    log = add(log, step(0, "baseline", BASELINE, BASELINE, base, None, "measured", 1.0))
    log = add(log, step(1, "prompt", prompted, BASELINE, better, base, "promoted", 2.5))
    log = add(log, step(2, "harness", harnessed, prompted, worse, better, "regressed", 2.0))
    log = add(log, LabStopped(layer="harness", reason="no_learning", step=2, text="regressed"))
    log = add(
        log,
        LabMeasured(
            final=prompted,
            baseline=BASELINE,
            sealed=sealed(0.6, 0.4),
            spend=spend(2.0, "measurement"),
        ),
    )
    total = SpendTotal(usd=7.5, tokens=7_500_000, by_family={"episodes": 5.5, "measurement": 2.0})
    return add(
        log, LabStopped(layer=None, reason="done", step=2, text="every layer stopped", spend=total)
    )
