"""The layer experiment's scorecard (design note 098): one run's report folded from its log,
learnings from the numbers alone, the text and Markdown renderings, and a campaign's pooled
report. Pure."""

import math
import statistics
from collections.abc import Mapping, Sequence

from pydantic import Field, JsonValue

from .domain import Value
from .events import (
    AttemptProposed,
    EpisodeCompleted,
    ExperimentStarted,
    LabStepped,
    Log,
    LoopPlanned,
    PhaseDiagnosed,
    PhaseFinished,
    ScreenRan,
)
from .gate import t_quantile
from .lab import (
    PROMOTED,
    add_spend,
    arm_stats,
    config_key,
    confirmation_text,
    cost_ratio,
    lab_state,
    stop_text,
)
from .lab_types import (
    LAB_LAYERS,
    SPEND_FAMILIES,
    Analysis,
    ArmStats,
    Carried,
    ChangeSurface,
    CombinedPart,
    DiagnosedCluster,
    EarlyStop,
    Innovation,
    LabConfig,
    LabLayer,
    LeftOut,
    LocatedTurn,
    MeterSource,
    OptionSettings,
    PanelRun,
    PointAnswers,
    ScreenPoint,
    ScreenVerdict,
    SkippedLayer,
    SpendTotal,
    StepOutcome,
    StopReason,
)
from .phases import CombinationNote, loop_name, loop_record, note_lines, option_label
from .scenarios_report import ScenariosReport, render_scenarios, scenarios_report
from .sequential import stop_text as early_text

# --- The scorecard ---------------------------------------------------------------------------


# The profile a run on the synthetic world records (note 098): never publishable.
SYNTHETIC = "synthetic"


# Design note 102 (B102.16): every report and plan of note 098's runner says this.
EXPLORATORY = (
    "Exploratory (note 098's runner): the panel selects and scores, the probe order is fixed "
    "and the incumbent's episodes are reused, so no gain here is a finding (review of 15 Oct "
    "2026)."
)


# Design note 103 (B103.3): a run without the usage stream says so in every report.
METER_PARTIAL = (
    "The meter is partial: failed episodes and interrupted reflection are missing (no usage "
    "stream, design note 103)."
)
METER_STREAM = "The meter: the gateway's usage stream, every model call (design note 103)."


def meter_lines(meter: MeterSource | None, refused: int) -> tuple[str, ...]:
    """What the run's spend was read from, and the calls the gateway refused without a tag."""
    found: list[str] = []
    if meter == "archives":
        found.append(METER_PARTIAL)
    elif meter == "usage_stream":
        found.append(METER_STREAM)
    if refused:
        found.append(
            f"{refused} refused unattributed call{'s' if refused != 1 else ''} during the run "
            "(the gateway refused them; no account paid)"
        )
    return tuple(found)


def plan_header(
    experiment: str,
    agent: str,
    departments: Sequence[str],
    profile: str,
    *,
    publishable: bool,
) -> tuple[str, ...]:
    """The first lines of a run's plan (`habitat experiment --plan`)."""
    return (
        f"Layer experiment {experiment}: {agent} on {', '.join(departments)}, profile {profile} "
        f"({'may reach the post' if publishable else 'offline: not for the post'})",
        EXPLORATORY,
    )


class LayerLine(Value):
    layer: LabLayer
    steps: int
    promotions: int
    regressions: int
    spend_usd: float
    spend_share: float | None
    gain: float
    gain_share: float | None
    points_per_eur: float | None
    best_rejected: float | None
    cost_change: float | None
    stopped: StopReason | None
    # The paired gain of the layer's first step that played the panel, and the mean over every
    # step of the layer that played the panel. Learners select on the panel's pool, so neither
    # is a finding (design note 102).
    first_gain: float | None = None
    first_cost_change: float | None = None
    mean_gain: float | None = None


class Behaviour(Value):
    """Design note 135: a configuration's behaviour on panel episodes, per episode: how often
    it handed the customer to a person, the messages exchanged and the agent's tool calls,
    over the episodes that recorded each."""

    episodes: int = Field(ge=0)
    handoff_rate: float | None = None
    turns: float | None = None
    tool_calls: float | None = None


def behaviour(runs: Sequence[PanelRun], done: Mapping[str, EpisodeCompleted]) -> Behaviour | None:
    """The behaviour of `runs`' episodes, from their completions; none when none recorded."""
    found = [done[r.episode_id] for r in runs if r.episode_id in done]
    if not found:
        return None

    def mean(values: Sequence[float]) -> float | None:
        return sum(values) / len(values) if values else None

    return Behaviour(
        episodes=len(found),
        handoff_rate=mean(
            [1.0 if d.handed_off else 0.0 for d in found if d.handed_off is not None]
        ),
        turns=mean([float(d.turns) for d in found if d.turns is not None]),
        tool_calls=mean([float(d.tool_calls) for d in found if d.tool_calls is not None]),
    )


def noise_lines(step: LabStepped) -> tuple[str, ...]:
    """Design note 137: what a step reused for its start, whether its promotion held on fresh
    customers, and where its panel stopped."""
    lines: list[str] = []
    if step.reused_from is not None:
        lines.append(f"{step.reused} panel items reused from {step.reused_from}")
    if step.confirmation is not None:
        lines.append(confirmation_text(step.confirmation))
    if step.early is not None:
        lines.append(early_text(step.early))
    if step.curtailed is not None:
        found = step.curtailed
        lines.append(
            f"stopped after {found.played} of {found.of} panel items: the best case was a gain "
            f"of {found.bound * 100:+.0f} pts"
        )
    return tuple(lines)


class ItemLine(Value):
    """Design note 138 §7: one panel item a step played, both arms' outcome and episode
    (`not played`: the arm has no episode of it)."""

    department: str
    task_id: str
    seed: int
    candidate: str
    incumbent: str
    candidate_episode: str = ""
    incumbent_episode: str = ""


class ConfirmationLine(Value):
    """A promotion's confirmation on fresh customers (note 137 §1): pairs won and lost."""

    wins: int
    losses: int
    pairs: int
    held: bool


class StepLine(Value):
    step: int
    layer: str
    phase: str
    outcome: StepOutcome
    gain: float | None
    p_better: float | None
    spend_usd: float
    minutes: float
    reasons: tuple[str, ...]
    chosen_by: str
    # Design note 135 (B135.2): the candidate's and the incumbent's panel statistics from the
    # step's paired evidence (the baseline step: its own panel as the candidate); omitted when
    # absent, so reports read as before.
    candidate: ArmStats | None = Field(default=None, exclude_if=lambda v: v is None)
    incumbent: ArmStats | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 135: what the step tried, in a line (a model switch, a round's name, a
    # promotion's title), and the promotion's details; omitted when empty.
    change: str = Field(default="", exclude_if=lambda v: not v)
    details: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 135: how the agents behaved on the step's panel episodes, both arms.
    candidate_behaviour: Behaviour | None = Field(default=None, exclude_if=lambda v: v is None)
    incumbent_behaviour: Behaviour | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 135: the panel episodes each arm played, so an agent's view links its traces.
    episodes: tuple[str, ...] = Field(default_factory=tuple[str, ...], exclude_if=lambda v: not v)
    incumbent_episodes: tuple[str, ...] = Field(
        default_factory=tuple[str, ...], exclude_if=lambda v: not v
    )
    # Design notes 136 and 138: what the step played and what it built on, so its page shows
    # the diff, the candidate in full and every item both arms played; its attempt, label,
    # analysis and aim; why its panel stopped early; why it was refused before its panel.
    candidate_config: LabConfig | None = Field(default=None, exclude_if=lambda v: v is None)
    incumbent_config: LabConfig | None = Field(default=None, exclude_if=lambda v: v is None)
    attempt: int | None = Field(default=None, exclude_if=lambda v: v is None)
    label: str | None = Field(default=None, exclude_if=lambda v: v is None)
    early: EarlyStop | None = Field(default=None, exclude_if=lambda v: v is None)
    analysis: Analysis | None = Field(default=None, exclude_if=lambda v: v is None)
    aim: str | None = Field(default=None, exclude_if=lambda v: v is None)
    surface: ChangeSurface | None = Field(default=None, exclude_if=lambda v: v is None)
    refused: str = Field(default="", exclude_if=lambda v: not v)
    lines: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)
    items: tuple[ItemLine, ...] = Field(default=(), exclude_if=lambda v: not v)
    truncated: int = Field(default=0, exclude_if=lambda v: v == 0)
    # Design note 138 §6: the gain's 95% interval, the confirmation's pairs, and the run the
    # step reused its episodes from.
    low: float | None = Field(default=None, exclude_if=lambda v: v is None)
    high: float | None = Field(default=None, exclude_if=lambda v: v is None)
    confirmed: ConfirmationLine | None = Field(default=None, exclude_if=lambda v: v is None)
    reused_from: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 139 §4: a confirmation's branch, a validation's combined steps, each part's
    # source and what it left out with why; omitted when unset.
    confirms: int | None = Field(default=None, exclude_if=lambda v: v is None)
    combines: tuple[int, ...] = Field(default=(), exclude_if=lambda v: not v)
    parts: tuple[CombinedPart, ...] = Field(default=(), exclude_if=lambda v: not v)
    left_out: tuple[LeftOut, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 141 §2 (B141.10): the attempt's variants' screens; omitted when none ran.
    screens: tuple["ScreenLine", ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 143: the agent the step changed and the screen that measured its
    # intervention; both omitted when unset.
    agent: str | None = Field(default=None, exclude_if=lambda v: v is None)
    screen: ScreenVerdict | None = Field(default=None, exclude_if=lambda v: v is None)


class ScreenLine(Value):
    """B141.10: one variant's replay screen as its step page shows it: the variant, its
    candidate, its points with each arm's right answers, the fixes and breaks, and whether it
    was screened out or chosen."""

    variant: int
    candidate: LabConfig
    points: tuple[ScreenPoint, ...]
    answers: tuple[PointAnswers, ...]
    fixes: int
    breaks: int
    screened_out: bool
    chosen: bool
    tokens: int = 0
    minutes: float = 0.0
    reason: str = ""


class PlanLine(Value):
    """Design note 138 §3: the loop's plan as the page shows it."""

    loop: int
    phase: LabLayer | None
    attempts: int
    options: tuple[str, ...] = ()
    skipped: tuple[SkippedLayer, ...] = ()
    summary: str
    focus: str = ""
    hypotheses: tuple[str, ...] = ()
    avoid: tuple[str, ...] = ()
    source: str
    discarded: str = ""
    dossier: tuple[str, ...] = ()
    expected_minutes: float | None = None
    # Design note 143: the agent a loop changes and its store.
    agent: str | None = Field(default=None, exclude_if=lambda v: v is None)
    store: str | None = Field(default=None, exclude_if=lambda v: v is None)


class DiagnosisLine(Value):
    """Design note 138 §4: the phase's diagnosis: its train episodes and failure clusters."""

    layer: LabLayer
    episodes: tuple[str, ...]
    passes: int
    graded: int
    clusters: tuple[DiagnosedCluster, ...] = ()
    minutes: float = 0.0
    # Design note 141 §1 (B141.9): each failed or passed episode's located turn; omitted when
    # none was located.
    turns: dict[str, LocatedTurn] = Field(
        default_factory=dict[str, LocatedTurn], exclude_if=lambda v: not v
    )


class PhaseLine(Value):
    """Design note 138 §6: a phase's end, as `PhaseFinished` records it; design note 139 §4:
    the loop's name, its positive branches, the step whose measurement adopted its change (or
    a failed validation's: `measured_by`), and an unconfirmed combination's note."""

    loop: int
    layer: LabLayer
    steps: tuple[int, ...]
    adopted: int | None
    finding: str
    gain: float | None
    low: float | None
    high: float | None
    detectable: float | None
    settled: bool
    settled_reason: str
    minutes: float
    episodes: int
    name: str = ""
    positive: tuple[int, ...] = Field(default=(), exclude_if=lambda v: not v)
    adopted_by: int | None = Field(default=None, exclude_if=lambda v: v is None)
    unconfirmed: int | None = Field(default=None, exclude_if=lambda v: v is None)
    measured_by: int | None = Field(default=None, exclude_if=lambda v: v is None)
    note: CombinationNote | None = Field(default=None, exclude_if=lambda v: v is None)


def _outcome(run: PanelRun | None) -> str:
    if run is None:
        return "not played"
    if not run.graded:
        return "ungraded"
    return "pass" if run.passed else "fail"


def item_lines(mine: Sequence[PanelRun], theirs: Sequence[PanelRun]) -> tuple[ItemLine, ...]:
    """Every item either arm played, in panel order (task, then seed)."""
    a = {r.item: r for r in mine}
    b = {r.item: r for r in theirs}
    keys = sorted(
        a.keys() | b.keys(),
        key=lambda i: (
            i.department,
            int(i.task_id) if i.task_id.isdigit() else 0,
            i.task_id,
            i.seed,
        ),
    )
    return tuple(
        ItemLine(
            department=i.department,
            task_id=i.task_id,
            seed=i.seed,
            candidate=_outcome(a.get(i)),
            incumbent=_outcome(b.get(i)),
            candidate_episode=a[i].episode_id if i in a else "",
            incumbent_episode=b[i].episode_id if i in b else "",
        )
        for i in keys
    )


def team_arm(arm: ArmStats | None) -> ArmStats | None:
    """B138.28: the arm's tokens an episode are the team's when every run recorded them."""
    if arm is None or arm.team_tokens_per_episode is None:
        return arm
    return arm.model_copy(
        update={
            "tokens_per_episode": arm.team_tokens_per_episode,
            "tokens": round(arm.team_tokens_per_episode * arm.episodes),
        }
    )


def _route(config: LabConfig) -> str:
    return config.option or "the profile's route"


def step_change(step: LabStepped) -> str:
    """Design note 135: what a step tried, in one line."""
    if step.layer == "baseline":
        return f"baseline on {_route(step.incumbent)}"
    if step.innovation is not None:
        return step.innovation.title
    candidate = step.candidate
    if candidate is None:
        return f"{step.layer}: nothing proposed"
    if step.layer == "model":
        return f"model {_route(step.incumbent)} -> {_route(candidate)}"
    if step.layer == "environment":
        return f"curriculum of {len(candidate.curriculum)} variants" + (
            f" (round {step.round})" if step.round else ""
        )
    learner = "GEPA" if step.layer == "prompt" else "optimize_anything"
    return f"{step.layer} candidate from {learner}" + (
        f" (round {step.round})" if step.round else ""
    )


class SealedLine(Value):
    n: int
    repeats: int
    sampled: int | None
    final: float
    baseline: float
    gain: float
    low: float
    high: float
    spend_usd: float


class LabReport(Value):
    # Design note 102: the runner is exploratory, and its JSON report says so.
    exploratory: str = EXPLORATORY
    experiment: str
    seed: int
    agent: str
    departments: tuple[str, ...]
    profile: str
    publishable: bool
    synthetic: bool
    commit: str | None
    prices: str | None
    models: dict[str, str]
    options: dict[str, str]
    usd_per_eur: float
    rate_date: str | None
    budget_eur: float | None
    budget_usd: float | None
    budget_tokens: int | None
    spent: SpendTotal
    stop: StopReason | None
    stop_text: str
    baseline: ArmStats | None
    final: ArmStats | None
    final_config: LabConfig | None
    baseline_config: LabConfig | None
    panel_gain: float
    sealed: SealedLine | None
    layers: tuple[LayerLine, ...]
    steps: tuple[StepLine, ...]
    innovations: tuple[Innovation, ...]
    learnings: tuple[str, ...]
    minutes: float
    # Design note 103: what the spend was read from, and the refused unattributed calls.
    meter: MeterSource | None = None
    refused_unattributed: int = 0
    # Design note 131: the cost axis the decisions read (dollars, or seconds on an unpriced
    # run), and what a chained iteration took from the one before it.
    cost_axis: str = "dollars"
    carried: Carried | None = None
    # Design note 138: the schedule, each model option's settings (note 136 §2), the loop's
    # plan, its phase's diagnosis and the phase's end.
    schedule: str = "thompson"
    option_settings: dict[str, OptionSettings] = Field(default_factory=dict[str, OptionSettings])
    # B138.23: each option and the start's model in words.
    option_labels: dict[str, str] = Field(default_factory=dict[str, str])
    start_label: str | None = None
    plan: PlanLine | None = None
    diagnosis: DiagnosisLine | None = None
    phases: tuple[PhaseLine, ...] = ()
    # Design note 139 §3: a failed validation's combination diagnosed; omitted when none.
    combination_diagnosis: DiagnosisLine | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    # Design note 142 (B142.8): the lab runner model that wrote the run's changes and its
    # model (none: the profile's own learner routes); omitted when unset.
    lab_runner: str | None = Field(default=None, exclude_if=lambda v: v is None)
    lab_runner_model: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Design note 140 §1 (B140.9): the step rule the run decided by, as its plan recorded it,
    # so a page states the rule a step met or missed in numbers; omitted when empty.
    policy: dict[str, JsonValue] = Field(
        default_factory=dict[str, JsonValue], exclude_if=lambda v: not v
    )
    # Design note 143: a learning loop over the environment's processes; omitted otherwise.
    scenarios: ScenariosReport | None = Field(default=None, exclude_if=lambda v: v is None)


class LabView(Value):
    """`/api/lab`: the served run's layer experiment scorecard; none when the run is not one."""

    report: LabReport | None


def lab_view(log: Log) -> LabView:
    return LabView(report=lab_report(log))


def _chosen_by(step: LabStepped) -> str:
    if step.phase == "baseline":
        return "the baseline"
    if step.phase == "probe":
        return "probe: cheapest unmeasured layer"
    if step.phase == "adopt":
        return "adopt: the probe sweep's largest frontier gain"
    mine = next((d for d in step.draws if d.layer == step.layer), None)
    if mine is None:
        return "thompson"
    return (
        f"thompson: drew {mine.theta * 100:+.1f} pts for ${mine.cost_usd:.2f} "
        f"(posterior {mine.mean * 100:+.1f} ± {mine.sd * 100:.1f})"
    )


def _cost_change(steps: Sequence[LabStepped]) -> float | None:
    factor = 1.0
    seen = False
    for step in steps:
        if step.paired is None:
            continue
        ratio = cost_ratio(
            step.paired.candidate.usd_per_resolved, step.paired.incumbent.usd_per_resolved
        )
        if ratio is None:
            return None
        factor *= ratio
        seen = True
    return factor - 1 if seen else None


def lab_report(log: Log) -> LabReport | None:
    """The scorecard of one run, folded from its log alone (B098.11); none before it is planned."""
    state = lab_state(log)
    planned = state.planned
    if planned is None:
        return None
    synthetic = planned.profile == SYNTHETIC
    innovations = tuple(s.innovation for s in state.steps if s.innovation is not None)
    done = {
        e.payload.episode_id: e.payload
        for e in log
        if isinstance(e.payload, EpisodeCompleted) and e.payload.episode_id
    }
    started = next((e.payload for e in log if isinstance(e.payload, ExperimentStarted)), None)
    times = [e.at for e in log]
    minutes = (max(times) - min(times)).total_seconds() / 60 if times else 0.0
    baseline_step = next((s for s in state.steps if s.layer == "baseline"), None)
    baseline = arm_stats(baseline_step.runs) if baseline_step is not None else None
    final_config = state.incumbent
    final_runs = state.runs.get(config_key(final_config)) if final_config is not None else None
    final = arm_stats(final_runs) if final_runs else baseline
    step_spend = add_spend(*(s.spend for s in state.steps))
    measured_spend = state.measured.spend if state.measured is not None else SpendTotal()
    spent = (
        state.finished.spend
        if state.finished is not None and state.finished.spend is not None
        else add_spend(step_spend, measured_spend)
    )
    eur = planned.usd_per_eur
    attempts = {e.payload.step: e.payload for e in log if isinstance(e.payload, AttemptProposed)}
    screens = _screens(log)
    by_step = _screens(log, by_step=True)
    adoptions = [s for s in state.steps if s.layer != "baseline"]
    # Design note 131: an adoption is a promotion of the layer, not a step of it.
    layer_steps = [s for s in adoptions if s.phase != "adopt"]
    promoted_gain = {
        layer: sum(
            s.paired.gain
            for s in adoptions
            if s.layer == layer and s.outcome in PROMOTED and s.paired is not None
        )
        for layer in planned.layers
    }
    total_gain = sum(promoted_gain.values())
    lines: list[LayerLine] = []
    for layer in planned.layers:
        mine = [s for s in layer_steps if s.layer == layer]
        kept = [s for s in adoptions if s.layer == layer and s.outcome in PROMOTED]
        spend = sum(s.spend.usd for s in mine)
        rejected = [
            s.paired.gain
            for s in mine
            if s.outcome not in PROMOTED and s.outcome != "eligible" and s.paired
        ]
        played = [s.paired for s in mine if s.paired is not None and s.paired.n > 0]
        gain = promoted_gain[layer]
        lines.append(
            LayerLine(
                layer=layer,
                steps=len(mine),
                promotions=len(kept),
                regressions=sum(s.outcome == "regressed" for s in mine),
                spend_usd=round(spend, 6),
                spend_share=spend / spent.usd if spent.usd > 0 else None,
                gain=gain,
                gain_share=gain / total_gain if total_gain > 0 else None,
                points_per_eur=(gain * 100 / (spend / eur) if spend > 0 and kept else None),
                best_rejected=max(rejected) if rejected else None,
                cost_change=_cost_change(kept),
                stopped=state.layers[layer].stopped if layer in state.layers else None,
                first_gain=played[0].gain if played else None,
                first_cost_change=_cost_change([s for s in mine if s.paired is not None][:1]),
                mean_gain=statistics.fmean(p.gain for p in played) if played else None,
            )
        )
    steps = tuple(
        StepLine(
            step=s.step,
            layer=s.layer,
            phase=s.phase,
            outcome=s.outcome,
            gain=s.paired.gain if s.paired is not None else None,
            p_better=s.paired.p_better if s.paired is not None else None,
            spend_usd=s.spend.usd,
            minutes=s.seconds / 60,
            reasons=s.reasons,
            chosen_by=_chosen_by(s),
            candidate=team_arm(
                s.paired.candidate
                if s.paired is not None
                else arm_stats(s.runs)
                if s.layer == "baseline" and s.runs
                else None
            ),
            incumbent=team_arm(s.paired.incumbent if s.paired is not None else None),
            change=step_change(s),
            details=(*(s.innovation.lines if s.innovation is not None else ()), *noise_lines(s)),
            candidate_behaviour=behaviour(s.runs, done),
            episodes=tuple(r.episode_id for r in s.runs if r.episode_id),
            incumbent_episodes=(
                tuple(
                    r.episode_id
                    for r in state.runs.get(config_key(s.incumbent), ())
                    if r.episode_id
                )
                if s.paired is not None
                else ()
            ),
            incumbent_behaviour=(
                behaviour(state.runs.get(config_key(s.incumbent), ()), done)
                if s.paired is not None
                else None
            ),
            candidate_config=s.candidate,
            incumbent_config=s.incumbent,
            attempt=s.attempt,
            label=s.label,
            early=s.early,
            analysis=_attempt(attempts, s.step).analysis,
            aim=_attempt(attempts, s.step).aim,
            surface=_attempt(attempts, s.step).surface,
            refused=_attempt(attempts, s.step).refused,
            lines=_attempt(attempts, s.step).lines,
            truncated=_attempt(attempts, s.step).truncated,
            items=(
                item_lines(s.runs, state.runs.get(config_key(s.incumbent), ()))
                if s.paired is not None
                else ()
            ),
            low=s.paired.low if s.paired is not None else None,
            high=s.paired.high if s.paired is not None else None,
            confirmed=(
                ConfirmationLine(
                    wins=s.confirmation.wins,
                    losses=s.confirmation.losses,
                    pairs=len(s.confirmation.candidate),
                    held=s.confirmation.held,
                )
                if s.confirmation is not None
                else None
            ),
            reused_from=s.reused_from,
            confirms=s.confirms,
            combines=s.combines,
            parts=s.parts,
            left_out=s.left_out,
            screens=(
                by_step.get(s.step, ())
                if s.agent is not None
                else screens.get(s.attempt or -1, ())
                if s.phase == "planned"
                else ()
            ),
            agent=s.agent,
            screen=s.screen,
        )
        for s in state.steps
    )
    sealed: SealedLine | None = None
    if state.measured is not None:
        pooled = state.measured.sealed.pooled
        sealed = SealedLine(
            n=pooled.n,
            repeats=pooled.repeats,
            sampled=state.measured.sealed.sampled,
            final=pooled.candidate.rate,
            baseline=pooled.incumbent.rate,
            gain=pooled.diff,
            low=pooled.low,
            high=pooled.high,
            spend_usd=state.measured.spend.usd,
        )
    stop = state.finished.reason if state.finished is not None else None
    report = LabReport(
        experiment=started.experiment if started is not None else planned.experiment,
        seed=planned.seed,
        agent=planned.agent,
        departments=planned.departments,
        profile=planned.profile,
        publishable=planned.publishable and not synthetic,
        synthetic=synthetic,
        commit=planned.commit,
        prices=planned.prices,
        models=planned.models,
        options=planned.options,
        usd_per_eur=eur,
        rate_date=planned.rate_date,
        budget_eur=planned.budget_eur,
        budget_usd=planned.budget_usd,
        budget_tokens=planned.budget_tokens,
        spent=spent,
        stop=stop,
        stop_text=state.finished.text if state.finished is not None else "the run has not finished",
        baseline=team_arm(baseline),
        final=team_arm(final),
        final_config=final_config,
        baseline_config=planned.baseline,
        panel_gain=total_gain,
        sealed=sealed,
        layers=tuple(lines),
        steps=steps,
        innovations=tuple(innovations),
        learnings=(),
        minutes=round(minutes, 2),
        meter=planned.meter,
        refused_unattributed=(
            (state.finished.refused_unattributed or 0) if state.finished is not None else 0
        ),
        cost_axis=(
            "seconds"
            if baseline is not None and baseline.episodes and baseline.spend_usd is None
            else "dollars"
        ),
        carried=planned.carried,
        schedule=planned.schedule or "thompson",
        option_settings=dict(planned.option_settings),
        option_labels={
            name: option_label(found) for name, found in planned.option_settings.items()
        },
        start_label=planned.start_label,
        plan=_plan_line(log),
        diagnosis=_diagnosis_line(log),
        phases=tuple(
            _phase_line(e.payload, log) for e in log if isinstance(e.payload, PhaseFinished)
        ),
        combination_diagnosis=_diagnosis_line(log, combination=True),
        policy=dict(planned.policy),
        lab_runner=planned.lab_runner,
        lab_runner_model=planned.lab_runner_model,
        scenarios=scenarios_report(log, planned.coverage)
        if planned.subject == "scenarios"
        else None,
    )
    return report.model_copy(update={"learnings": learnings(report)})


class _Attempt(Value):
    """A step's attempt as its line shows it; every field empty for a step with none."""

    analysis: Analysis | None = None
    aim: str | None = None
    surface: ChangeSurface | None = None
    refused: str = ""
    lines: tuple[str, ...] = ()
    truncated: int = 0


def _attempt(attempts: Mapping[int, AttemptProposed], step: int) -> _Attempt:
    found = attempts.get(step)
    if found is None:
        return _Attempt()
    return _Attempt(
        analysis=found.analysis,
        aim=found.aim,
        surface=found.surface,
        refused=found.refused,
        lines=found.lines,
        truncated=found.truncated,
    )


def _plan_line(log: Log) -> PlanLine | None:
    found = next((e.payload for e in log if isinstance(e.payload, LoopPlanned)), None)
    if found is None:
        return None
    return PlanLine.model_validate(found.model_dump(exclude={"type", "tokens"}))


def _screens(log: Log, *, by_step: bool = False) -> dict[int, tuple[ScreenLine, ...]]:
    """B141.10: every attempt's screens by its attempt number (design note 143: by its step),
    in the order they ran."""
    found: dict[int, list[ScreenLine]] = {}
    for envelope in log:
        if isinstance(envelope.payload, ScreenRan):
            e = envelope.payload
            found.setdefault(e.step if by_step else e.attempt, []).append(
                ScreenLine(
                    variant=e.variant, candidate=e.candidate, points=e.points, answers=e.answers,
                    fixes=e.fixes, breaks=e.breaks, screened_out=e.screened_out, chosen=e.chosen,
                    tokens=e.tokens, minutes=round(e.seconds / 60, 2), reason=e.reason,
                )
            )  # fmt: skip
    return {k: tuple(v) for k, v in found.items()}


def _phase_line(found: PhaseFinished, log: Log) -> PhaseLine:
    """Design note 139: a loop's end with its name, the measurement behind its figures, and an
    unconfirmed combination's note derived from its records."""
    line = PhaseLine.model_validate(found.model_dump(exclude={"type"}))
    note = None
    if found.unconfirmed is not None:
        record = loop_record("", log)
        note = record.note if record is not None else None
    return line.model_copy(
        update={
            "name": loop_name(found.loop, found.layer),
            "measured_by": found.adopted_by if found.adopted_by is not None else found.unconfirmed,
            "note": note,
        }
    )


def _diagnosis_line(log: Log, *, combination: bool = False) -> DiagnosisLine | None:
    """The loop's diagnosis of its start, or (`combination`) of a failed validation's
    combination."""
    found = next(
        (
            e.payload
            for e in log
            if isinstance(e.payload, PhaseDiagnosed)
            and (e.payload.of_step is not None) == combination
        ),
        None,
    )
    if found is None:
        return None
    graded = [r for r in found.runs if r.graded]
    return DiagnosisLine(
        layer=found.layer,
        episodes=tuple(r.episode_id for r in found.runs if r.episode_id),
        passes=sum(r.passed for r in graded),
        graded=len(graded),
        clusters=found.clusters,
        minutes=round(found.seconds / 60, 2),
        turns=dict(found.turns),
    )


# Design note 131 (B131.6): what an unpriced run's report says about its cost axis.
TIME_AXIS = (
    "Cost axis: time to resolution (seconds per episode), and tokens per episode on the "
    "frontier; the run is unpriced (design notes 129 and 131). Seconds depend on the "
    "machine's load."
)


def carried_lines(carried: Carried | None) -> tuple[str, ...]:
    """What a chained iteration took from the one before it, and why (design note 131)."""
    if carried is None:
        return ()
    lines = [
        f"Iteration {carried.iteration}, learning from {carried.previous}: "
        f"optimism {carried.optimism:.2f} ({carried.optimism_reason})."
    ]
    for piece in carried.pieces:
        lines.append(f"- {piece.piece}: {piece.reason}")
    if not carried.pieces:
        lines.append("- nothing changed in the previous iteration: the same start")
    lines.append(
        "- priors: "
        + ", ".join(
            f"{layer} {prior.mean * 100:+.1f} ± {prior.sd * 100:.1f} pts"
            for layer, prior in sorted(
                carried.priors.items(), key=lambda kv: LAB_LAYERS.index(kv[0])
            )
        )
    )
    if carried.settled:
        lines.append(
            "- settled model options (not tried again against the same context, harness and "
            "curriculum): " + ", ".join(sorted({o.option for o in carried.settled}))
        )
    if carried.failing:
        lines.append(
            "- failing train tasks the environment prefers: "
            + ", ".join(f"{r.task_id} ({r.passes}/{r.graded})" for r in carried.failing)
        )
    return tuple(lines)


LAYER_NAMES: dict[str, str] = {
    "model": "Model",
    "prompt": "Prompt",
    "harness": "Harness",
    "environment": "Environment",
    "baseline": "Baseline",
}


def _eur(usd: float, rate: float) -> str:
    """Euros to the cent; to a tenth of a cent below ten cents, where episodes' costs sit."""
    eur = usd / rate
    return f"€{eur:.3f}" if 0 < abs(eur) < 0.1 else f"€{eur:.2f}"


def learnings(report: LabReport) -> tuple[str, ...]:
    """One sentence per layer, then the run's, from the numbers alone (note 098)."""
    rate = report.usd_per_eur
    said: list[str] = []
    phased = report.schedule == "phases"
    if phased:
        # Design note 140 §2: a loop's learning is its finding; nothing pooled over its steps.
        said.extend(f"{p.name or loop_name(p.loop, p.layer)}: {p.finding}" for p in report.phases)
    for line in () if phased else report.layers:
        name = LAYER_NAMES[line.layer]
        if line.steps == 0:
            said.append(f"{name}: never stepped ({_stop_phrase(line.stopped)}).")
            continue
        spend = _eur(line.spend_usd, rate)
        if line.promotions:
            per = (
                f", {line.points_per_eur:.1f} pts per euro"
                if line.points_per_eur is not None
                else ""
            )
            cost = (
                f"; cost per resolved task {line.cost_change * 100:+.0f}%"
                if line.cost_change is not None
                else ""
            )
            said.append(
                f"{name}: {line.promotions} of {_steps(line.steps)} promoted, "
                f"{line.gain * 100:+.0f} pts on the panel for {spend}{per}{cost}."
            )
        elif line.best_rejected is not None and line.best_rejected > 0:
            said.append(
                f"{name}: no promotion in {_steps(line.steps)} for {spend}; the best candidate "
                f"gained {line.best_rejected * 100:+.0f} pts, short of the rule."
            )
        else:
            said.append(f"{name}: no gain in {_steps(line.steps)} for {spend}.")
        if line.regressions:
            said.append(
                f"{name}: {line.regressions} "
                f"{'candidate' if line.regressions == 1 else 'candidates'} regressed, not kept."
            )
        if line.stopped is not None:
            said.append(f"{name} stopped: {stop_text(line.stopped)}.")
    if report.sealed is not None:
        s = report.sealed
        said.append(
            f"On the sealed sample ({s.n} tasks x {s.repeats}), the final configuration scored "
            f"{s.final:.0%} against the baseline's {s.baseline:.0%} ({s.gain * 100:+.0f} pts, "
            f"95% interval {s.low * 100:+.0f} to {s.high * 100:+.0f}); the panel showed "
            f"{report.panel_gain * 100:+.0f} pts."
        )
    elif report.stop is not None:
        promoted = any(line.promotions for line in report.layers)
        said.append(
            "No sealed measurement ran: the spec skips it."
            if promoted
            else "Nothing was promoted, so no sealed measurement ran."
        )
    if (
        not phased
        and report.baseline
        and report.final
        and report.baseline.usd_per_resolved
        and report.final.usd_per_resolved
    ):
        change = report.final.usd_per_resolved / report.baseline.usd_per_resolved - 1
        said.append(
            f"Cost per resolved task on the panel: {_eur(report.baseline.usd_per_resolved, rate)} "
            f"→ {_eur(report.final.usd_per_resolved, rate)} ({change * 100:+.0f}%)."
        )
    if report.budget_usd:
        said.append(
            f"Spent {_eur(report.spent.usd, rate)} of {_eur(report.budget_usd, rate)} "
            f"({report.spent.usd / report.budget_usd:.0%}); {report.stop_text}."
        )
    return tuple(said)


def _families(spent: SpendTotal) -> list[tuple[str, float]]:
    """Spend by family in a fixed order: the log's canonical JSON sorts keys."""
    return [(f, spent.by_family[f]) for f in SPEND_FAMILIES if f in spent.by_family]


def _steps(n: int) -> str:
    return "1 step" if n == 1 else f"{n} steps"


def _stop_phrase(reason: StopReason | None) -> str:
    return stop_text(reason) if reason is not None else "the run ended first"


# --- Rendering -------------------------------------------------------------------------------


def _signed_pts(value: float | None) -> str:
    return f"{value * 100:+.0f}" if value is not None else "-"


def _share(value: float | None) -> str:
    return f"{value:.0%}" if value is not None else "-"


def _money(usd: float | None, rate: float) -> str:
    return _eur(usd, rate) if usd is not None else "-"


def _arm_line(label: str, arm: ArmStats | None, rate: float) -> str:
    if arm is None:
        return f"{label}: not measured"
    return (
        f"{label}: {arm.rate:.0%} of {arm.episodes} episodes, "
        f"{_money(arm.usd_per_episode, rate)} per episode, "
        f"{_money(arm.usd_per_resolved, rate)} per resolved task, "
        f"{(arm.tokens_per_episode or 0) / 1000:.0f}k tokens per episode"
    )


def render_text(report: LabReport) -> str:
    if report.scenarios is not None:
        # Design note 143: a loop over the environment's processes reads as its own record.
        return render_scenarios(report.scenarios)
    return _render_text(report)


def _render_text(report: LabReport) -> str:
    """The scorecard printed at the end of a run."""
    rate = report.usd_per_eur
    label = (
        "synthetic: never for the post"
        if report.synthetic
        else ("may reach the post" if report.publishable else "offline: not for the post")
    )
    budget: list[str] = []
    if report.budget_eur is not None:
        budget.append(f"€{report.budget_eur:.2f}")
    if report.budget_tokens is not None:
        budget.append(f"{report.budget_tokens / 1e6:.1f}M tokens")
    out = [
        f"Layer experiment {report.experiment}, seed {report.seed}: {report.agent} on "
        f"{', '.join(report.departments)}, profile {report.profile} ({label})",
        report.exploratory,
        f"Budget {' and '.join(budget)}; spent {_eur(report.spent.usd, rate)} "
        f"(${report.spent.usd:.2f}), {report.spent.tokens / 1e6:.2f}M tokens, "
        f"{report.minutes:.0f} min. Stopped: {report.stop_text}.",
        *meter_lines(report.meter, report.refused_unattributed),
        "",
        *(
            measured_lines(report)
            if report.schedule == "phases"
            else (
                _arm_line("Baseline on the panel", report.baseline, rate),
                _arm_line("Final on the panel   ", report.final, rate),
            )
        ),
        *((TIME_AXIS,) if report.cost_axis == "seconds" else ()),
        *carried_lines(report.carried),
    ]
    if report.sealed is not None:
        s = report.sealed
        out.append(
            f"Sealed sample ({s.n} tasks x {s.repeats}): final {s.final:.0%} against baseline "
            f"{s.baseline:.0%}, {s.gain * 100:+.0f} pts (95% {s.low * 100:+.0f} to "
            f"{s.high * 100:+.0f})"
        )
    if report.schedule != "phases":
        out += [
            "",
            f"{'Layer':<12}{'Steps':>6}{'First':>7}{'Promoted':>9}{'Spend':>9}{'Share':>7}"
            f"{'Kept':>6}{'Pts/€':>7}{'Cost/res':>9}  Stopped",
        ]
    for line in () if report.schedule == "phases" else report.layers:
        out.append(
            f"{LAYER_NAMES[line.layer]:<12}{line.steps:>6}{_signed_pts(line.first_gain):>7}"
            f"{line.promotions:>9}{_eur(line.spend_usd, rate):>9}{_share(line.spend_share):>7}"
            f"{_signed_pts(line.gain):>6}"
            f"{(f'{line.points_per_eur:.1f}' if line.points_per_eur is not None else '-'):>7}"
            f"{(f'{line.cost_change * 100:+.0f}%' if line.cost_change is not None else '-'):>9}"
            f"  {line.stopped or '-'}"
        )
    families = ", ".join(f"{family} {_eur(usd, rate)}" for family, usd in _families(report.spent))
    if families:
        out.append(f"Spend by family: {families}")
    if report.innovations:
        out += ["", "Innovations"]
        for found in report.innovations:
            out.append(f"- step {found.step}, {LAYER_NAMES[found.layer].lower()}: {found.title}")
            out.extend(f"    {line}" for line in found.lines[:6])
    out += phase_lines(report)
    out += ["", "Learnings", *(f"- {line}" for line in report.learnings)]
    return "\n".join(out)


# Design note 140 §4: one word per outcome, everywhere.
OUTCOME_WORDS: dict[str, str] = {
    "positive": "positive",
    "promoted": "adopted",
    "promoted_efficiency": "adopted (as good, cheaper)",
    "not_confirmed": "not confirmed",
    "no_gain": "no gain",
    "regressed": "worse",
    "nothing_proposed": "refused before its panel",
    "failed": "failed",
    "stopped": "stopped",
    "measured": "measured",
    "eligible": "eligible",
}


def outcome_words(step: StepLine) -> str:
    """A step's outcome in the page's words: a branch ahead but short of the rule is
    inconclusive (25 Oct 2026)."""
    if step.outcome == "no_gain" and (step.gain or 0.0) > 0.005:
        return "inconclusive"
    return OUTCOME_WORDS.get(step.outcome, step.outcome.replace("_", " "))


def _gain_text(step: StepLine) -> str:
    if step.gain is None:
        return ""
    interval = (
        f" (95% interval {step.low * 100:+.0f} to {step.high * 100:+.0f})"
        if step.low is not None and step.high is not None
        else ""
    )
    return f", {step.gain * 100:+.0f} pts{interval}"


def measured_lines(report: LabReport) -> tuple[str, ...]:
    """B140.1, B140.6: a loop's figures, from the measurement that decided its adoption only,
    start against adopted; or that nothing was adopted."""
    phase = report.phases[0] if report.phases else None
    if phase is None:
        return ("The loop has not finished: it has no figures yet.",)
    step = next((s for s in report.steps if s.step == phase.measured_by), None)
    if step is None or step.candidate is None or step.incumbent is None:
        return ("Nothing adopted; the configuration in effect is unchanged.",)
    label = "adopted" if phase.adopted_by is not None else "not adopted"
    what = "the validation" if step.phase == "validate" else "the confirmed branch"
    rate = report.usd_per_eur
    return (
        f"Measured by {what} (step {step.step}, {label}), on {step.candidate.episodes} items:",
        _arm_line("  Start   ", step.incumbent, rate),
        _arm_line(f"  {label.capitalize():<8}", step.candidate, rate),
        "  The start was played earlier, at another load: time figures carry that difference.",
    )


def phase_lines(report: LabReport) -> list[str]:
    """Design notes 138 and 139: a loop's plan, each branch, its confirmation or validation,
    and the finding."""
    plan = report.plan
    if plan is None:
        return []
    source = "the planner's plan" if plan.source == "planner" else "the fixed plan"
    out = ["", f"{loop_name(plan.loop, plan.phase)} ({source}). {plan.summary}"]
    if plan.discarded:
        out.append(f"  the planner's answer was discarded: {plan.discarded}")
    noun = "option" if plan.phase == "model" else "intervention"
    for step in report.steps:
        if step.layer == "baseline":
            continue
        what = step.label or step.change
        if step.phase == "confirm":
            pairs = (
                f" on {step.confirmed.pairs} fresh pairs (won {step.confirmed.wins}, lost "
                f"{step.confirmed.losses})"
                if step.confirmed is not None
                else ""
            )
            out.append(f"  confirmation of {noun} {step.attempt}{pairs}: {outcome_words(step)}")
            continue
        if step.phase == "validate":
            out.append(f"  validation of {what}: {outcome_words(step)}{_gain_text(step)}")
            out.extend(f"    took {p.piece} from step {p.step}" for p in step.parts[:12])
            out.extend(f"    left out step {o.step}: {o.why}" for o in step.left_out)
            continue
        number = step.attempt or step.step
        out.append(
            f"  {noun} {number}: {what}: {outcome_words(step)}{_gain_text(step)}"
            + (" (a branch, against the start's panel)" if step.gain is not None else "")
        )
        if step.refused:
            out.append(f"    refused before its panel: {step.refused}")
        if step.aim:
            out.append(f"    aim: {step.aim}")
        for screen in step.screens:
            mark = (
                "chosen"
                if screen.chosen
                else "screened out"
                if screen.screened_out
                else "not chosen"
            )
            out.append(
                f"    screen of variant {screen.variant}: {screen.fixes} fixes, {screen.breaks} "
                f"breaks ({mark})"
            )
    for p in report.phases:
        out.append(f"Finding: {p.finding} ({p.minutes:.0f} min, {p.episodes} episodes)")
        if p.note is not None:
            out.extend(note_lines(p.note))
    return out


def render_markdown(report: LabReport, reproduce: Sequence[str] = ()) -> str:
    if report.scenarios is not None:
        return f"# {report.experiment}, seed {report.seed}\n\n" + render_scenarios(
            report.scenarios
        ).replace("\n", "\n\n")
    return _render_markdown(report, reproduce)


def _render_markdown(report: LabReport, reproduce: Sequence[str] = ()) -> str:
    """The run's report, `<run>/lab/report.md`."""
    rate = report.usd_per_eur
    label = (
        "Synthetic world: never for the post."
        if report.synthetic
        else (
            "Profile `fast`: may reach the post."
            if report.publishable
            else f"Profile `{report.profile}`: offline, not for the post."
        )
    )
    md = [
        f"# Layer experiment `{report.experiment}`, seed {report.seed}",
        "",
        f"{report.agent} on {', '.join(report.departments)}. {label}",
        "",
        f"> {report.exploratory}",
        "",
        *(f"{line}\n" for line in meter_lines(report.meter, report.refused_unattributed)),
        "## Budget",
        "",
        "| | Value |",
        "|---|---|",
        f"| Cap | {f'€{report.budget_eur:.2f}' if report.budget_eur else '-'}"
        f"{f' and {report.budget_tokens:,} tokens' if report.budget_tokens else ''} |",
        f"| Spent | {_eur(report.spent.usd, rate)} (${report.spent.usd:.2f}), "
        f"{report.spent.tokens:,} tokens |",
        *(
            f"| {family.capitalize()} | {_eur(usd, rate)} |"
            for family, usd in _families(report.spent)
        ),
        f"| Exchange rate | {report.usd_per_eur} dollars per euro"
        f"{f' ({report.rate_date})' if report.rate_date else ''} |",
        f"| Prices retrieved | {report.prices or '-'} |",
        f"| Wall-clock | {report.minutes:.0f} minutes |",
        f"| Stopped | {report.stop_text} |",
        "",
        "## Outcome",
        "",
        "| Configuration | Success | Per episode | Per resolved task | Tokens per episode |",
        "|---|---|---|---|---|",
    ]
    arms = (("Baseline (panel)", report.baseline), ("Final (panel)", report.final))
    # Design note 140 §2: a phased loop's figures are its adopting measurement's, below.
    for name, arm in () if report.schedule == "phases" else arms:
        if arm is not None:
            md.append(
                f"| {name} | {arm.rate:.0%} of {arm.episodes} "
                f"| {_money(arm.usd_per_episode, rate)} "
                f"| {_money(arm.usd_per_resolved, rate)} | {(arm.tokens_per_episode or 0):,.0f} |"
            )
    if report.sealed is not None:
        s = report.sealed
        md += [
            "",
            f"Sealed sample ({s.n} tasks x {s.repeats} repeats, fresh seeds): final {s.final:.0%} "
            f"against baseline {s.baseline:.0%}, gain {s.gain * 100:+.0f} pts, 95% interval "
            f"{s.low * 100:+.0f} to {s.high * 100:+.0f}. The panel showed "
            f"{report.panel_gain * 100:+.0f} pts.",
        ]
    if report.cost_axis == "seconds":
        md += ["", TIME_AXIS]
    if report.carried is not None:
        md += ["", "## Carried from the previous iteration", "", *carried_lines(report.carried)]
    phased = report.schedule == "phases"
    md += [] if not phased else ["", "## The loop's figures", "", *measured_lines(report)]
    md += (
        []
        if phased
        else [
            "",
            "## Per layer",
            "",
            "The first step is the layer's first candidate against its incumbent on the panel. "
            "Learners select on the panel's pool and the probe order is fixed, so it is not a "
            "finding. Kept gains are the promoted steps', stepwise on the validation panel in the "
            "order they happened: the panel selects and scores them, so they are in sample. The "
            "sealed sample above checks the total out of sample.",
            "",
            "| Layer | Steps | First step (pts) | Mean step (pts) | Promoted | Spend "
            "| Share of spend | Kept gain (pts) | Share of gain | Pts per € "
            "| Cost per resolved task | Regressions | Stopped |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
    )
    for line in () if phased else report.layers:
        md.append(
            f"| {LAYER_NAMES[line.layer]} | {line.steps} | {_signed_pts(line.first_gain)} "
            f"| {_signed_pts(line.mean_gain)} | {line.promotions} "
            f"| {_eur(line.spend_usd, rate)} | {_share(line.spend_share)} "
            f"| {_signed_pts(line.gain)} | {_share(line.gain_share)} "
            f"| {f'{line.points_per_eur:.1f}' if line.points_per_eur is not None else '-'} "
            f"| {f'{line.cost_change * 100:+.0f}%' if line.cost_change is not None else '-'} "
            f"| {line.regressions} | {line.stopped or '-'} |"
        )
    md += ["", "## Innovations", ""]
    if report.innovations:
        for found in report.innovations:
            md.append(f"**Step {found.step}, {found.layer}:** {found.title}")
            md.append("")
            if found.lines:
                md.append("```")
                md.extend(found.lines)
                md.append("```")
                md.append("")
    else:
        md += ["Nothing was promoted.", ""]
    phase = phase_lines(report)
    if phase:
        md += ["## The loop", "", *phase[1:], ""]
    md += ["## Learnings", "", *(f"- {line}" for line in report.learnings), ""]
    md += [
        "## Steps",
        "",
        "| Step | Layer | Chosen by | Outcome | Gain (pts) | P(better) | Spend | Minutes |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for step in report.steps:
        md.append(
            f"| {step.step} | {step.layer} | {step.chosen_by} | {step.outcome} "
            f"| {_signed_pts(step.gain)} "
            f"| {f'{step.p_better:.2f}' if step.p_better is not None else '-'} "
            f"| {_eur(step.spend_usd, rate)} | {step.minutes:.1f} |"
        )
    md += ["", "## Models", "", "| Role | Model |", "|---|---|"]
    md += [f"| `{role}` | `{model}` |" for role, model in sorted(report.models.items())]
    if report.options:
        md += [f"| option `{o}` | `{m}` |" for o, m in sorted(report.options.items())]
    if report.final_config is not None:
        md += [
            "",
            "## Configurations",
            "",
            "- Baseline: `"
            + (report.baseline_config.model_dump_json() if report.baseline_config else "-")
            + "`",
            f"- Final: `{report.final_config.model_dump_json()}`",
        ]
    md += ["", "## Reproduce", "", f"- Code: `{report.commit or 'unknown'}`", *reproduce, ""]
    return "\n".join(md)


# --- Campaigns -------------------------------------------------------------------------------


class PooledLayer(Value):
    """A layer over a campaign's runs: its first steps' paired gains (one per run that
    stepped it), what it kept (promoted gain), what that cost."""

    layer: LabLayer
    runs: int
    promoted_in: int
    gain_mean: float | None
    gain_low: float | None
    gain_high: float | None
    points_per_eur: float | None
    spend_usd: float
    stops: dict[str, int]
    first_mean: float | None = None
    first_low: float | None = None
    first_high: float | None = None
    first_cost_change: float | None = None


class CampaignReport(Value):
    exploratory: str = EXPLORATORY
    runs: int
    spent_usd: float
    cap_usd: float | None
    usd_per_eur: float
    layers: tuple[PooledLayer, ...]
    sealed_mean: float | None
    sealed_low: float | None
    sealed_high: float | None
    publishable: bool
    stopped: str | None = None


def _t_interval(values: Sequence[float]) -> tuple[float | None, float | None, float | None]:
    if not values:
        return None, None, None
    mean = statistics.fmean(values)
    if len(values) < 2:
        return mean, None, None
    half = t_quantile(0.975, len(values) - 1) * statistics.stdev(values) / math.sqrt(len(values))
    return mean, mean - half, mean + half


def campaign_report(
    reports: Sequence[LabReport], *, cap_usd: float | None = None, stopped: str | None = None
) -> CampaignReport:
    """Pooled over runs (B098.14): a layer that never stepped in a run is no run for it."""
    rate = reports[0].usd_per_eur if reports else 1.10
    pooled: list[PooledLayer] = []
    for layer in LAB_LAYERS:
        lines = [line for r in reports for line in r.layers if line.layer == layer and line.steps]
        if not lines and not any(line.layer == layer for r in reports for line in r.layers):
            continue
        mean, low, high = _t_interval([line.gain for line in lines])
        first = [line.first_gain for line in lines if line.first_gain is not None]
        f_mean, f_low, f_high = _t_interval(first)
        costs = [line.first_cost_change for line in lines if line.first_cost_change is not None]
        spend = sum(line.spend_usd for line in lines)
        gain_total = sum(line.gain for line in lines)
        stops: dict[str, int] = {}
        for line in lines:
            key = line.stopped or "running"
            stops[key] = stops.get(key, 0) + 1
        pooled.append(
            PooledLayer(
                layer=layer,
                runs=len(lines),
                promoted_in=sum(line.promotions > 0 for line in lines),
                gain_mean=mean,
                gain_low=low,
                gain_high=high,
                points_per_eur=gain_total * 100 / (spend / rate) if spend > 0 else None,
                spend_usd=round(spend, 6),
                stops=stops,
                first_mean=f_mean,
                first_low=f_low,
                first_high=f_high,
                first_cost_change=statistics.fmean(costs) if costs else None,
            )
        )
    sealed = [r.sealed.gain for r in reports if r.sealed is not None]
    s_mean, s_low, s_high = _t_interval(sealed)
    return CampaignReport(
        runs=len(reports),
        spent_usd=round(sum(r.spent.usd for r in reports), 6),
        cap_usd=cap_usd,
        usd_per_eur=rate,
        layers=tuple(pooled),
        sealed_mean=s_mean,
        sealed_low=s_low,
        sealed_high=s_high,
        publishable=bool(reports) and all(r.publishable for r in reports),
        stopped=stopped,
    )


def _interval(low: float | None, high: float | None) -> str:
    if low is None or high is None:
        return "-"
    return f"{low * 100:+.0f} to {high * 100:+.0f}"


def render_campaign(report: CampaignReport) -> str:
    """A campaign's runs pooled per layer: first steps' gains with their interval over runs
    (what one step of the layer buys), then what the runs kept and at what cost."""
    rate = report.usd_per_eur
    out = [
        f"Campaign: {report.runs} runs, spent {_eur(report.spent_usd, rate)}"
        + (f" of {_eur(report.cap_usd, rate)}" if report.cap_usd else "")
        + ("" if report.publishable else " (not every run may reach the post)"),
        report.exploratory,
    ]
    if report.stopped:
        out.append(f"Stopped: {report.stopped}")
    out += [
        "",
        f"{'Layer':<12}{'Runs':>5}{'First step':>11}{'95% interval':>15}{'Kept':>6}"
        f"{'Promoted':>9}{'Pts/€':>7}{'Cost/res':>9}{'Spend':>9}  Stops",
    ]
    for p in report.layers:
        cost = f"{p.first_cost_change * 100:+.0f}%" if p.first_cost_change is not None else "-"
        out.append(
            f"{LAYER_NAMES[p.layer]:<12}{p.runs:>5}{_signed_pts(p.first_mean):>11}"
            f"{_interval(p.first_low, p.first_high):>15}{_signed_pts(p.gain_mean):>6}"
            f"{p.promoted_in:>9}"
            f"{(f'{p.points_per_eur:.1f}' if p.points_per_eur is not None else '-'):>7}"
            f"{cost:>9}{_eur(p.spend_usd, rate):>9}  "
            + ", ".join(f"{k} {v}" for k, v in sorted(p.stops.items()))
        )
    if report.sealed_mean is not None:
        out.append(
            f"\nSealed gain of the final configurations, mean over runs: "
            f"{report.sealed_mean * 100:+.0f} pts "
            f"(95% {_interval(report.sealed_low, report.sealed_high)})"
        )
    out.append(
        "\nFirst step: each run's first candidate of the layer against its incumbent on the "
        "panel (the learner chose it, the panel did not). Kept: the mean promoted gain per run, "
        "stepwise and in sample."
    )
    return "\n".join(out)


def render_campaign_markdown(report: CampaignReport) -> str:
    rate = report.usd_per_eur
    md = [
        f"> {report.exploratory}",
        "",
        "| Layer | Runs | First step (pts) | 95% interval | Kept (pts) | Promoted in | Pts per € "
        "| Cost per resolved task, first step | Spend |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for p in report.layers:
        cost = f"{p.first_cost_change * 100:+.0f}%" if p.first_cost_change is not None else "-"
        md.append(
            f"| {LAYER_NAMES[p.layer]} | {p.runs} | {_signed_pts(p.first_mean)} "
            f"| {_interval(p.first_low, p.first_high)} | {_signed_pts(p.gain_mean)} "
            f"| {p.promoted_in} of {p.runs} "
            f"| {f'{p.points_per_eur:.1f}' if p.points_per_eur is not None else '-'} "
            f"| {cost} | {_eur(p.spend_usd, rate)} |"
        )
    return "\n".join(md)


# --- Chains (design note 131) ----------------------------------------------------------------


class IterationLine(Value):
    """One iteration of a chain: its start and end on the panel, what it carried and adopted,
    its sealed gain."""

    iteration: int = Field(ge=1)
    seed: int
    start: float | None
    end: float | None
    carried: tuple[str, ...]
    adopted: tuple[str, ...]
    sealed_gain: float | None
    stop: StopReason | None
    tokens: int


class ChainReport(Value):
    experiment: str
    iterations: tuple[IterationLine, ...]
    start: float | None
    end: float | None
    # Design note 143: a chain of loops over the environment's processes, one line a loop;
    # omitted otherwise.
    scenarios: tuple[str, ...] = Field(default=(), exclude_if=lambda v: not v)


def _adopted(report: LabReport) -> tuple[str, ...]:
    return tuple(
        f"{s.layer} (step {s.step}, {_signed_pts(s.gain)} pts)"
        for s in report.steps
        if s.outcome in PROMOTED and s.layer != "baseline"
    )


def chain_report(reports: Sequence[LabReport]) -> ChainReport | None:
    """B131.18: the chain's iterations in order, and the trajectory from the start of the
    first to the end of the last on the panel; none without a report."""
    if not reports:
        return None
    lines = tuple(
        IterationLine(
            iteration=index + 1,
            seed=r.seed,
            start=r.baseline.rate if r.baseline is not None else None,
            end=r.final.rate if r.final is not None else None,
            carried=tuple(
                f"{p.piece} ({p.discounted:+.2f})"
                for p in (r.carried.pieces if r.carried else ())
                if p.carried
            ),
            adopted=_adopted(r),
            sealed_gain=r.sealed.gain if r.sealed is not None else None,
            stop=r.stop,
            tokens=r.spent.tokens,
        )
        for index, r in enumerate(reports)
    )
    return ChainReport(
        experiment=reports[0].experiment,
        iterations=lines,
        start=lines[0].start,
        end=lines[-1].end,
        scenarios=_scenario_chain(reports),
    )


def _scenario_chain(reports: Sequence[LabReport]) -> tuple[str, ...]:
    """Design note 143: each loop's agent, what it adopted, and the processes before and
    after, in counts."""
    found = [r.scenarios for r in reports if r.scenarios is not None]
    if not found:
        return ()
    return scenario_chain_lines(reports[0].experiment, found)


def scenario_chain_lines(experiment: str, found: Sequence[ScenariosReport]) -> tuple[str, ...]:
    """Design note 143: the chain's summary from its loops' records, a line a loop. Design note
    174 (B174.5): it counts the learning loops played; the run that recorded the chain's stop
    is a line of the stop and what it played after it, and the seed jobs the stop ended
    (B144.34) are one line together, never a loop each."""
    skipped = [loop for loop in found if loop.not_played]
    loops = [loop for loop in found if not loop.not_played and not _after_stop(loop)]
    lines = [f"# Chain `{experiment}`: {len(loops)} learning loops", ""]
    for loop in found:
        if loop.not_played:
            continue
        if _after_stop(loop):
            assert loop.chain is not None
            then = "; ".join(p.text for p in loop.played)
            lines.append(
                f"- {loop.chain.text}" + (f"; then {then}" if then else "")
                + f"; {loop.minutes:.0f} min"
            )  # fmt: skip
            continue
        if loop.stopped:
            lines.append(f"- the chain stopped: {loop.stopped}")
            continue
        before = f"{loop.start.passed} of 3" if loop.start is not None else "-"
        final = loop.repeat or loop.after
        after = f"{final.passed} of 3" if final is not None else "not played again"
        adopted = ", ".join(s.label for s in loop.steps if s.adopted) or "nothing"
        lines.append(
            f"- {loop.name}: adopted {adopted}; journeys passed {before} before, {after} "
            f"after; {loop.minutes:.0f} min"
        )
    if skipped:
        lines.append(f"- {len(skipped)} seed jobs not played: {skipped[0].not_played}")
    return tuple(lines)


def _after_stop(loop: ScenariosReport) -> bool:
    """B144.34, B174.5: the run that recorded the chain's stop: it holds the stop and played no
    learning loop of its own (it has no name)."""
    return loop.chain is not None and loop.name is None and not loop.stopped


def _rate(value: float | None) -> str:
    return f"{value:.0%}" if value is not None else "-"


def render_chain(report: ChainReport) -> str:
    if report.scenarios:
        return "\n".join(report.scenarios) + "\n"
    return _render_chain(report)


def _render_chain(report: ChainReport) -> str:
    """The chain's trajectory as Markdown: one row per iteration."""
    md = [
        f"# Chain `{report.experiment}`: {len(report.iterations)} iteration(s)",
        "",
        f"Panel pass rate from the start of iteration 1 to the end of iteration "
        f"{len(report.iterations)}: {_rate(report.start)} → {_rate(report.end)}. Panel rates "
        "are in sample; each iteration's sealed gain is out of sample (design note 131).",
        "",
        "| Iteration | Seed | Start | End | Carried | Adopted | Sealed gain (pts) | Tokens "
        "| Stopped |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for line in report.iterations:
        md.append(
            f"| {line.iteration} | {line.seed} | {_rate(line.start)} | {_rate(line.end)} "
            f"| {', '.join(line.carried) or '-'} | {', '.join(line.adopted) or '-'} "
            f"| {_signed_pts(line.sealed_gain)} | {line.tokens / 1e6:.1f}M | {line.stop or '-'} |"
        )
    return "\n".join(md) + "\n"


StepLine.model_rebuild()
