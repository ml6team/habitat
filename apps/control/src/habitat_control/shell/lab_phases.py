"""The phased schedule's learning loop (design notes 138 and 139): the loop's plan, its branches,
its adoption at the end, and its finding, recorded so a person can follow it.

A loop measures its start (the runner's step 0), runs one layer (the spec's `loops`, else the
layers it configures in the order model, prompt, harness, environment), diagnoses the start on
train tasks when the layer writes changes, asks its planner, and plays every intervention as a
branch of the start: every model option, or at most the layer's attempts, each an analysis, one
change and the panel. Every panel is looked at as it plays and stops both ways
(`habitat_core.sequential`); a stop aborts the episodes in flight. A branch the step rule passes
is positive, not adopted: at the loop's end a lone positive branch (or a models or environment
loop's best) is confirmed on fresh pairs, and two or more are combined and validated together
against the start's outcomes (note 139 §3). A combination that does not hold is diagnosed and
passed to later loops as a note.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from habitat_core.events import (
    AttemptProposed,
    LabStepped,
    LabStepStarted,
    Log,
    LoopPlanned,
    PhaseDiagnosed,
    PhaseFinished,
    ScreenRan,
    Variant,
)
from habitat_core.lab import (
    PROMOTED,
    StepDecision,
    add_spend,
    config_key,
    confirmation_text,
    decide_step,
    discordant,
    loop_layers,
    pair,
)
from habitat_core.lab_learning import frontier_gain, frontier_text
from habitat_core.lab_types import (
    Confirmation,
    EarlyStop,
    LabConfig,
    LabLayer,
    PanelRun,
    SkippedLayer,
    SpendTotal,
    StepOutcome,
)
from habitat_core.learning import PlanResult
from habitat_core.phases import (
    LAYER_WORDS,
    LoopRecord,
    branch_name,
    branches_label,
    combination_note,
    detectable_gain,
    dossier,
    fixed_plan,
    loop_finding,
    loop_name,
    loop_record,
    model_settled,
    note_lines,
    option_label,
    rank_branches,
    settled_layers,
    signed,
)
from habitat_core.screen import (
    ScreenScore,
    chosen_variant,
    screen_score,
    screenable,
    screened_points,
)
from habitat_core.sequential import early_stop, look, stop_text, stratified_order

from habitat_control.shell.lab import (
    AttemptAsk,
    Attempted,
    CombineAsk,
    Combined,
    Diagnosed,
    LoopAsk,
    Plan,
    Played,
    ScreenAsk,
    StepFailedError,
    StepStoppedError,
    costing,
    lab_run_name,
    played_spend,
)

if TYPE_CHECKING:
    from habitat_control.shell.lab import LabRunner

# A plan's estimate: a candidate's panel stops early about 40% of the way (design note 138 §2's
# simulation), so it plays about 0.6 of the panel's time; 20 episodes run at once at the knee.
EARLY_SHARE = 0.6
EFFECTIVE_SLOTS = 20
NEVER_SETTLED = (
    "a {layer} loop can always try something new, so its layer can be run again by a later "
    "loop the spec lists"
)


class Looker:
    """The stop rule of a panel (B138.16): the look at every finished item, once every task has
    one; sticky once it stops, and memoised by the items finished, because the pacing asks it
    whenever a slot frees. The efficiency route reads the cost the candidate's layer is read on
    (B139.17)."""

    def __init__(self, incumbent: Sequence[PanelRun], runner: "LabRunner", layer: LabLayer) -> None:
        self.incumbent = tuple(incumbent)
        self.policy = runner.spec.policy
        self.layer = layer
        self.found: EarlyStop | None = None
        self._seen = -1

    def __call__(self, done: tuple[PanelRun, ...]) -> bool:
        if self.found is not None:
            return True
        if len(done) == self._seen:
            return False
        self._seen = len(done)
        seen = look(self.incumbent, done, self.policy, self.layer)
        if seen is None:
            return False
        self.found = early_stop(seen, done, self.incumbent, self.policy)
        return self.found is not None


def _first[T](log: Log, kind: type[T]) -> tuple[T, datetime] | None:
    for envelope in log:
        if isinstance(envelope.payload, kind):
            return envelope.payload, envelope.at
    return None


def loop_number(runner: "LabRunner") -> int:
    seeds = runner.spec.seeds
    return seeds.index(runner.seed) + 1 if runner.seed in seeds else 1


def loop_layer(runner: "LabRunner", number: int) -> LabLayer | None:
    """B139.6, B139.7: the layer loop `number` runs; none past the last loop."""
    layers = loop_layers(runner.spec)
    return layers[number - 1] if 0 < number <= len(layers) else None


def run_loop(runner: "LabRunner", plan: Plan) -> None:
    """B138.11, B139.8 to B139.13: the loop's plan, its branches, its adoption and its finding,
    in that order; a loop run again resumes after what it recorded."""
    log = runner.store.read()
    if _first(log, PhaseFinished) is not None:
        return
    number = loop_number(runner)
    history = runner.executor.history()
    planned = _first(log, LoopPlanned)
    layer = planned[0].phase if planned is not None else loop_layer(runner, number)
    state = runner.state()
    start = state.incumbent or plan.baseline
    diagnosed: Diagnosed | None = None
    if layer in ("prompt", "harness", "environment"):
        diagnosed = _diagnose(runner, layer, start, number)
    if planned is None:
        found = _plan(runner, plan, number, layer, history, diagnosed)
        runner.append(found)
        planned_loop = found
    else:
        planned_loop = planned[0]
    if layer is None:
        runner.progress(f"learning loop {number}: the spec lists no layer for it; nothing to run")
        return
    runner.progress(f"{loop_name(number, layer)}. {planned_loop.summary}")
    try:
        if layer == "model":
            _model_branches(runner, plan, planned_loop)
        else:
            _attempt_branches(runner, plan, layer, planned_loop, diagnosed, history, number)
        _adopt(runner, plan, layer, number)
    except StepStoppedError:
        # Design note 103: the meter stopped a step for the budget; the stop is recorded and
        # the loop's finding says what it did before it.
        pass
    _finish_loop(runner, plan, layer, number, start)


# --- The diagnosis and the plan ---------------------------------------------------------------


def _diagnose(
    runner: "LabRunner",
    layer: LabLayer,
    config: LabConfig,
    number: int,
    of_step: int | None = None,
) -> Diagnosed:
    """B138.14: `config` (the loop's start, or a failed validation's combination, `of_step`)
    on the diagnosis's train tasks, recorded once."""
    policy = runner.spec.policy
    recorded = next(
        (
            e.payload
            for e in runner.store.read()
            if isinstance(e.payload, PhaseDiagnosed) and e.payload.of_step == of_step
        ),
        None,
    )
    what = "the combination" if of_step is not None else "the start"
    if recorded is None:
        runner.progress(
            f"{loop_name(number, layer)}: diagnosing {what} on {policy.diagnose} train tasks"
        )
        # B140.10: what is running now, before the loop's steps (or after its validation).
        runner.append(
            LabStepStarted(
                step=len(runner.state().steps), layer=layer, items=policy.diagnose,
                label=f"diagnosing {what} on {policy.diagnose} train tasks",
            )
        )  # fmt: skip
    began = runner.clock()
    found = runner.executor.diagnose(config, policy.diagnose, number)
    if recorded is None:
        graded = [r for r in found.runs if r.graded]
        runner.progress(
            f"diagnosis: {sum(r.passed for r in graded)} of {len(graded)} train episodes passed; "
            f"{len(found.clusters)} failure clusters"
        )
        runner.append(
            PhaseDiagnosed(
                layer=layer,
                config=config,
                runs=found.runs,
                clusters=found.clusters,
                reused=found.reused,
                seconds=round(runner.clock() - began, 3),
                spend=found.spend,
                of_step=of_step,
                turns=dict(found.turns),
            )
        )
    return found


def _start(runner: "LabRunner") -> tuple[str | None, tuple[PanelRun, ...]] | None:
    """The loop's start: the run its panel was reused from (none: played) and its runs."""
    state = runner.state()
    start = next((s for s in state.steps if s.layer == "baseline"), None)
    if start is None:
        return None
    return (start.reused_from, start.runs)


def _expected_minutes(runner: "LabRunner", plan: Plan, panels: float, diagnose: bool) -> float:
    """A rough estimate for the plan: each panel at the start's seconds an episode."""
    state = runner.state()
    start = state.incumbent or plan.baseline
    theirs = state.runs.get(config_key(start), ())
    seconds = sum(r.seconds for r in theirs) / len(theirs) if theirs else 900.0
    per_panel = seconds * len(plan.panel) / EFFECTIVE_SLOTS / 60 * EARLY_SHARE
    return round(panels * per_panel + (seconds / 60 if diagnose else 0.0), 1)


def _plan(
    runner: "LabRunner",
    plan: Plan,
    number: int,
    layer: LabLayer | None,
    history: Sequence[LoopRecord],
    diagnosed: Diagnosed | None,
) -> LoopPlanned:
    """B138.2, B138.19, B139.16: the planner's answer on the dossier, or the fixed plan and why;
    a loop of a layer an earlier loop's combination did not hold for plans its first
    intervention from that note's leads."""
    spec, policy = runner.spec, runner.spec.policy
    state = runner.state()
    start = state.incumbent or plan.baseline
    options: tuple[str, ...] = ()
    if layer == "model" and spec.layers.model is not None:
        # B139.7: a models loop plays every option but the start's own, a listed repeat of a
        # settled layer included (note 131's settled options do not skip it).
        options = tuple(o for o in spec.layers.model.options if o != start.option)
    attempts = len(options) if layer == "model" else _attempts(runner, layer)
    labels = tuple(_option_word(plan, option) for option in options)
    diagnosis = _first(runner.store.read(), PhaseDiagnosed)
    lines = dossier(
        _start(runner),
        history,
        settled_layers(history, policy),
        layer,
        diagnosis[0] if diagnosis is not None else None,
    )
    if labels:
        lines = (*lines, _options_line(labels))
    ask = LoopAsk(loop=number, phase=layer, attempts=attempts, dossier=lines, step=len(state.steps))
    runner.append(
        LabStepStarted(
            step=len(state.steps), layer=layer or "baseline", items=0,
            label="the planner writes the plan",
        )
    )  # fmt: skip
    try:
        answer = runner.executor.plan_loop(ask)
    except StepFailedError as failed:
        answer = PlanResult(discarded=f"the planner failed: {failed.text}")
    fixed = fixed_plan(layer, diagnosed.clusters if diagnosed else (), history, attempts)
    discarded = answer.discarded or ("" if answer.summary else "the planner gave no summary")
    use_fixed = bool(discarded)
    hypotheses = (fixed.hypotheses if use_fixed else answer.hypotheses)[: max(attempts, 0)]
    leads = [
        f"from learning loop {r.loop}'s unconfirmed combination: {r.note.leads[0]}"
        for r in history
        if r.note is not None and r.phase == layer and r.note.leads
    ]
    if leads and attempts > 0:
        hypotheses = (leads[-1], *hypotheses)[:attempts]
    if labels:
        # B139.20: a models loop tries its options in the spec's order, whatever the planner
        # wrote for them; its summary and focus stay its own.
        hypotheses = labels
    settled = settled_layers(history, policy)
    summary = fixed.summary if use_fixed else answer.summary
    if layer is not None and layer in settled:
        summary = (
            f"{summary} (The {LAYER_WORDS[layer]} layer was settled by learning loop "
            f"{settled[layer].loop}; this loop runs it because the spec lists it again.)"
        )
    expected = (
        _expected_minutes(runner, plan, float(attempts), layer not in (None, "model"))
        if layer is not None
        else None
    )
    skipped: tuple[SkippedLayer, ...] = ()
    return LoopPlanned(
        loop=number,
        phase=layer,
        attempts=attempts,
        options=options,
        skipped=skipped,
        summary=summary,
        focus=fixed.focus if use_fixed else answer.focus,
        hypotheses=hypotheses,
        avoid=fixed.avoid if use_fixed else answer.avoid,
        source="fixed" if use_fixed else "planner",
        discarded=discarded,
        dossier=lines,
        expected_minutes=expected,
        tokens=sum(u.input_tokens + u.output_tokens for u in answer.usage),
    )


def _attempts(runner: "LabRunner", layer: LabLayer | None) -> int:
    layers = runner.spec.layers
    found = (
        layers.prompt
        if layer == "prompt"
        else layers.harness
        if layer == "harness"
        else layers.environment
        if layer == "environment"
        else None
    )
    return found.attempts if found is not None else 0


# --- A branch ------------------------------------------------------------------------------------


def _decided(
    runner: "LabRunner",
    paired_runs: Played,
    theirs: tuple[PanelRun, ...],
    rule: Looker,
    layer: LabLayer,
) -> tuple[StepDecision, EarlyStop | None]:
    policy = runner.spec.policy
    paired = pair(paired_runs.runs, theirs)
    early = (
        rule.found.model_copy(update={"aborted": paired_runs.aborted})
        if rule.found is not None
        else None
    )
    if early is not None and early.rule == "futility":
        said = (
            f"gain {paired.gain * 100:+.0f} pts on {paired.n} finished items "
            f"({paired.candidate.rate:.0%} against {paired.incumbent.rate:.0%})"
        )
        outcome: StepOutcome = "regressed" if paired.gain <= -policy.min_gain else "no_gain"
        return StepDecision(outcome=outcome, reasons=(said, stop_text(early))), early
    decision = decide_step(paired, policy, layer)
    if early is not None:
        return decision.model_copy(update={"reasons": (*decision.reasons, stop_text(early))}), early
    return decision, None


def _panel(
    runner: "LabRunner",
    plan: Plan,
    layer: LabLayer,
    candidate: LabConfig,
    theirs: tuple[PanelRun, ...],
) -> tuple[Played, Looker]:
    """B138.16, B139.8, B139.12: a configuration's panel against the start's existing outcomes,
    the start's longest items first, looked at as it plays and stopped both ways; a panel the
    run already played is reused."""
    rule = Looker(theirs, runner, layer)
    state = runner.state()
    known = state.runs.get(config_key(candidate))
    if known is not None:
        return Played(runs=known, reused=frozenset(r.episode_id for r in known)), rule
    played = runner.executor.panel(
        candidate,
        plan.panel,
        order=stratified_order(
            plan.panel,
            runner.spec.panel_seed(runner.seed),
            {(r.department, r.task_id, r.seed): r.seconds for r in theirs},
        ),
        stop=rule,
        abort=True,
    )
    return played, rule


def branch_step(
    runner: "LabRunner",
    plan: Plan,
    *,
    layer: LabLayer,
    candidate: LabConfig,
    attempt: int,
    of: int,
    label: str,
    proposal: Attempted | None = None,
) -> LabStepped:
    """B139.2, B139.8, B139.9: one branch's panel against the start's outcomes, looked at as it
    plays and stopped both ways, and the step rule's decision. A branch the rule passes is
    `positive`: nothing is adopted until the loop's end decides."""
    spec, policy = runner.spec, runner.spec.policy
    state = runner.state()
    index = len(state.steps)
    start = state.incumbent or plan.baseline
    runner.arm(costing(spec, plan, state, runner.spent(state)))
    runner.append(
        LabStepStarted(
            step=index, layer=layer, label=label, items=len(plan.panel), attempt=attempt, of=of,
            option=candidate.option if layer == "model" else None,
        )
    )  # fmt: skip
    runner.progress(f"step {index}: {branch_word(layer)} {attempt} of {of}: {label}")
    began = runner.clock()
    theirs = state.runs.get(config_key(start))
    assert theirs is not None, "the start was played on the panel"
    spent_before = proposal.spend if proposal is not None else SpendTotal()
    try:
        played, rule = _panel(runner, plan, layer, candidate, theirs)
        paired = pair(played.runs, theirs)
        decision, early = _decided(runner, played, theirs, rule, layer)
        outcome = decision.outcome
        reasons = decision.reasons
        frontier = frontier_gain(paired, policy, outcome) if paired.n else None
        if outcome in PROMOTED and frontier is not None and not frontier.eligible:
            outcome, reasons = "no_gain", (*reasons, f"dominated: {frontier_text(frontier)}")
        if outcome in PROMOTED:
            route = "as good and cheaper" if outcome == "promoted_efficiency" else "better"
            reasons = (*reasons, f"positive ({route}): the loop's end decides its adoption")
            outcome = "positive"
    except StepFailedError as failed:
        runner.append(
            LabStepped(
                step=index, layer=layer, phase="planned", incumbent=start, candidate=None,
                paired=None, outcome="failed", reasons=(failed.text,),
                spend=add_spend(spent_before, failed.spend),
                seconds=round(runner.clock() - began, 3), attempt=attempt, label=label,
                round=proposal.round if proposal is not None else failed.round_id,
            )
        )  # fmt: skip
        runner.interrupt("defect", index, failed.text)
    except StepStoppedError as stopped:
        runner.append(
            LabStepped(
                step=index, layer=layer, phase="planned", incumbent=start, candidate=None,
                paired=None, outcome="stopped", reasons=(stopped.text,),
                spend=add_spend(spent_before, stopped.spend),
                seconds=round(runner.clock() - began, 3), attempt=attempt, label=label,
            )
        )  # fmt: skip
        runner.stopped_step(stopped, plan, index, layer)
        raise
    stepped = LabStepped(
        step=index,
        layer=layer,
        phase="planned",
        incumbent=start,
        candidate=candidate,
        runs=played.runs,
        paired=paired,
        outcome=outcome,
        reasons=reasons,
        spend=add_spend(spent_before, played_spend(played)),
        seconds=round(runner.clock() - began, 3),
        round=proposal.round if proposal is not None else None,
        episodes=(proposal.episodes if proposal else 0) + len(played.fresh()),
        reused=len(played.reused),
        frontier=frontier,
        attempt=attempt,
        label=label,
        early=early,
    )
    runner.append(stepped)
    runner.progress(f"step {index}: {label}: {outcome}; " + "; ".join(reasons))
    return stepped


def branch_word(layer: LabLayer) -> str:
    return "option" if layer == "model" else "intervention"


# --- The branches --------------------------------------------------------------------------------


def _options_line(labels: Sequence[str]) -> str:
    """B139.20: the dossier's line naming a models loop's options, in the order they play."""
    listed = "; ".join(f"{n}. {label}" for n, label in enumerate(labels, start=1))
    return (
        f"It plays these model options, one branch each, in this order, and writes no change: "
        f"{listed}."
    )


def _option_word(plan: Plan, option: str) -> str:
    """B138.23: an option by its label, "Gemma 4 E4B, low reasoning", or its id."""
    settings = plan.option_settings.get(option)
    return option_label(settings) if settings is not None else option


def _model_branches(runner: "LabRunner", plan: Plan, planned: LoopPlanned) -> None:
    """B138.13, B139.9: every option the plan names, one after another, each a branch."""
    for number, option in enumerate(planned.options, start=1):
        state = runner.state()
        if any(
            s.layer == "model" and s.phase == "planned" and s.candidate is not None
            and s.candidate.option == option
            for s in state.steps
        ):  # fmt: skip
            continue
        start = state.incumbent or plan.baseline
        label = _option_word(plan, option)
        branch_step(
            runner, plan, layer="model", candidate=start.model_copy(update={"option": option}),
            attempt=number, of=len(planned.options), label=label,
        )  # fmt: skip


def earlier_lines(records: Sequence[LoopRecord]) -> tuple[str, ...]:
    """B138.19 (B136.5 as amended): earlier attempts' patterns and aims beside their measured
    outcomes (B138.31); design note 139 §3: an unconfirmed combination's note after its loop's
    attempts, which a later loop's analyses read (B139.16)."""
    lines: list[str] = []
    for record in records:
        for attempt in record.attempts:
            step = next((s for s in record.steps if s.step == attempt.step), None)
            outcome = step.outcome.replace("_", " ") if step is not None else "not played"
            gain = (
                f", gain {signed(step.paired.gain)} pts (95% interval "
                f"{signed(step.paired.low)} to {signed(step.paired.high)} pts)"
                if step is not None and step.paired is not None
                else ""
            )
            refused = f" (refused: {attempt.refused})" if attempt.refused else ""
            # B138.31: the pattern first, which the learn service reads to address another.
            pattern = (
                f"pattern: {attempt.analysis.pattern}; " if attempt.analysis is not None else ""
            )
            lines.append(
                f"loop {record.loop}, {record.phase} attempt {attempt.attempt} "
                f"({attempt.surface}): {pattern}aim: {attempt.aim or 'none recorded'}; "
                f"{outcome}{gain}{refused}"
            )
        if record.note is not None:
            lines.extend(note_lines(record.note))
    return tuple(lines)


def attempt_label(found: Attempted) -> str:
    """What an attempt plays, in words (B140.7: its loop and number are said around it); a
    curriculum outside the band of learnability says so (B144.32)."""
    label = {
        "resolve": "new resolve instructions",
        "triage": "new triage instructions",
        "playbook": "a new playbook",
        "settings": "new harness settings",
        "code": "a plugin the model wrote",
        "curriculum": "a reshaped curriculum and its instructions",
    }[found.surface]
    return f"{label}, {OUTSIDE_BAND}" if found.outside_band else label


OUTSIDE_BAND = "outside the band of learnability"


def _attempt_branches(
    runner: "LabRunner",
    plan: Plan,
    layer: LabLayer,
    planned: LoopPlanned,
    diagnosed: Diagnosed | None,
    history: Sequence[LoopRecord],
    number: int,
) -> None:
    """B138.14 (amended), B138.15, B139.9: at most the layer's attempts, each an analysis, one
    change and its branch's panel; a positive branch does not end the loop. An environment
    search that finds no variant ends the loop's attempts."""
    of = planned.attempts
    screening = runner.spec.screening()
    for attempt in range(1, of + 1):
        state = runner.state()
        mine = [s for s in state.steps if s.layer == layer and s.phase == "planned"]
        if any(s.attempt == attempt for s in mine):
            continue
        log = runner.store.read()
        if any(
            isinstance(e.payload, AttemptProposed) and e.payload.attempt < attempt
            and e.payload.refused and "no variant" in e.payload.refused
            for e in log
        ):  # fmt: skip
            return
        index = len(state.steps)
        start = state.incumbent or plan.baseline
        runner.append(
            LabStepStarted(
                step=index, layer=layer, items=0, attempt=attempt, of=of,
                label="analysing the diagnosis",
            )
        )  # fmt: skip
        current = loop_record(
            lab_run_name(runner.loaded.name, runner.seed, simulated=runner.synthetic), log
        )
        records = (*history, *((current,) if current is not None else ()))
        ask = AttemptAsk(
            layer=layer,
            step=index,
            attempt=attempt,
            of=of,
            incumbent=start,
            diagnosed=diagnosed,
            loop=number,
            focus=planned.focus,
            hypothesis=planned.hypotheses[attempt - 1]
            if len(planned.hypotheses) >= attempt
            else "",
            avoid=planned.avoid,
            earlier=earlier_lines(records),
            variants=screening.variants if screening is not None else 1,
        )
        began = runner.clock()
        try:
            found = runner.executor.attempt(ask)
        except StepFailedError as failed:
            runner.append(
                LabStepped(
                    step=index, layer=layer, phase="planned", incumbent=start,
                    candidate=None, paired=None, outcome="failed", reasons=(failed.text,),
                    spend=failed.spend, seconds=round(runner.clock() - began, 3),
                    attempt=attempt, round=failed.round_id,
                )
            )  # fmt: skip
            runner.interrupt("defect", index, failed.text)
        chosen, lines, screened = found.candidate, found.lines, ""
        if found.candidate is not None and screening is not None:
            chosen, lines, screened = _screen(
                runner, layer, found, index, attempt, of, start, diagnosed
            )
        runner.append(
            AttemptProposed(
                step=index, layer=layer, attempt=attempt, surface=found.surface,
                analysis=found.analysis, parent=start, candidate=chosen,
                refused=found.refused or screened, lines=lines, truncated=found.truncated,
                tokens=found.tokens, variants=_variants(found),
            )
        )  # fmt: skip
        label = attempt_label(found)
        if chosen is None and screened:
            # B141.8: every variant screened out: the attempt ends without a panel.
            runner.append(
                LabStepped(
                    step=index, layer=layer, phase="planned", incumbent=start,
                    candidate=None, paired=None, outcome="nothing_proposed",
                    reasons=(f"screened out before its panel: {screened}",), spend=found.spend,
                    seconds=round(runner.clock() - began, 3), round=found.round,
                    episodes=found.episodes, attempt=attempt, label=label,
                )
            )  # fmt: skip
            runner.progress(f"step {index}: {label}: screened out before its panel: {screened}")
            continue
        if chosen is None:
            runner.append(
                LabStepped(
                    step=index, layer=layer, phase="planned", incumbent=start,
                    candidate=None, paired=None, outcome="nothing_proposed",
                    reasons=(f"refused before its panel: {found.refused}",), spend=found.spend,
                    seconds=round(runner.clock() - began, 3), round=found.round,
                    episodes=found.episodes, attempt=attempt, label=label,
                )
            )  # fmt: skip
            runner.progress(f"step {index}: {label}: refused before its panel: {found.refused}")
            if found.ends_phase:
                return
            continue
        branch_step(
            runner, plan, layer=layer, candidate=chosen, attempt=attempt, of=of,
            label=label, proposal=found,
        )  # fmt: skip


# --- The replay screen (design note 141 §2) ------------------------------------------------------


def _variants(found: Attempted) -> tuple[Variant, ...]:
    """The attempt's variants as its record keeps them, its first change first."""
    if not found.variants:
        return ()
    return (
        Variant(variant=1, candidate=found.candidate, lines=found.lines, refused=found.refused),
        *(
            Variant(variant=n, candidate=v.candidate, lines=v.lines, refused=v.refused)
            for n, v in enumerate(found.variants, start=2)
        ),
    )


def _screen(
    runner: "LabRunner",
    layer: LabLayer,
    found: Attempted,
    index: int,
    attempt: int,
    of: int,
    start: LabConfig,
    diagnosed: Diagnosed | None,
) -> tuple[LabConfig | None, tuple[str, ...], str]:
    """B141.1, B141.4, B141.7, B141.8: the attempt's variants screened on the diagnosis's
    recorded decisions when its change is one a decision can show and two or more failure
    points were located; the chosen variant, its lines, and why every variant was screened out
    (empty when one was chosen, or when no screen ran and the first variant plays)."""
    screening = runner.spec.screening()
    assert found.candidate is not None
    points = screened_points(
        diagnosed.points if diagnosed is not None else (), seat=runner.spec.agent
    )
    if screening is None or not screenable(found.surface) or not points:
        return found.candidate, found.lines, ""
    variants = [(1, found.candidate, found.lines)] + [
        (n, v.candidate, v.lines)
        for n, v in enumerate(found.variants, start=2)
        if v.candidate is not None
    ]
    failures = sum(1 for p in points if p.failure)
    runner.append(
        LabStepStarted(
            step=index, layer=layer, items=0, attempt=attempt, of=of,
            label=f"screening {len(variants)} variant{'s' if len(variants) != 1 else ''} on "
            f"{failures} recorded failure points and {len(points) - failures} canaries",
        )
    )  # fmt: skip
    began = runner.clock()
    try:
        asked = runner.executor.screen(
            ScreenAsk(
                step=index, start=start, variants=tuple(c for _, c, _ in variants),
                points=points, asks=screening.asks,
            )
        )  # fmt: skip
    except StepStoppedError:
        raise
    except Exception as error:
        # Note 141 §2, on his behalf: a screen that fails costs the attempt its ranking only;
        # its first variant plays its panel, and the record says why.
        why = f"the screen failed: {getattr(error, 'text', None) or error}; the first variant plays"
        runner.append(
            ScreenRan(
                step=index, attempt=attempt, variant=1, candidate=found.candidate, start=start,
                points=points, answers=(), fixes=0, breaks=0, screened_out=False, chosen=True,
                seconds=round(runner.clock() - began, 3), reason=why[:500],
            )
        )  # fmt: skip
        runner.progress(f"step {index}: {why}")
        return found.candidate, found.lines, ""
    scores = [screen_score(points, answers) for answers in asked.answers]
    best = chosen_variant(scores)
    seconds = round(runner.clock() - began, 3)
    for position, ((number, candidate, _), score, answers) in enumerate(
        zip(variants, scores, asked.answers, strict=True)
    ):
        runner.append(
            ScreenRan(
                step=index, attempt=attempt, variant=number, candidate=candidate, start=start,
                points=points, answers=answers, fixes=score.fixes, breaks=score.breaks,
                screened_out=score.screened_out, chosen=position == best, tokens=score.tokens,
                seconds=seconds if position == 0 else 0.0,
                reason=_screen_reason(score, position == best),
            )
        )  # fmt: skip
    if best is None:
        said = "; ".join(
            f"variant {n}: {s.fixes} fixes, {s.breaks} breaks"
            for (n, _, _), s in zip(variants, scores, strict=True)
        )
        return None, found.lines, f"every variant was screened out ({said})"
    number, candidate, lines = variants[best]
    runner.progress(
        f"step {index}: the screen chose variant {number}: {scores[best].fixes} fixes, "
        f"{scores[best].breaks} breaks"
    )
    return candidate, lines, ""


def _screen_reason(score: ScreenScore, chosen: bool) -> str:
    if chosen:
        return f"chosen: {score.fixes} fixes less {score.breaks} breaks, the most"
    if score.fixes == 0:
        return "screened out: it fixes no failure point"
    if score.breaks > score.fixes:
        return f"screened out: it breaks {score.breaks} canaries and fixes {score.fixes}"
    return "not chosen: another variant scored more"


# --- The loop's adoption (design note 139 §3) -----------------------------------------------------


def _branches(runner: "LabRunner", layer: LabLayer) -> list[LabStepped]:
    return [s for s in runner.state().steps if s.layer == layer and s.phase == "planned"]


def _adopt(runner: "LabRunner", plan: Plan, layer: LabLayer, number: int) -> None:
    """B139.3, B139.10, B139.12: nothing positive adopts nothing; one positive branch, or a
    models or environment loop's best (their pieces replace each other), is confirmed on fresh
    pairs; two or more are combined and validated together, unless the combination keeps one
    branch only, which is then confirmed alone. A loop run again resumes its decision."""
    state = runner.state()
    decided = next(
        (s for s in state.steps if s.layer == layer and s.phase in ("confirm", "validate")), None
    )
    if decided is not None:
        if decided.phase == "validate" and decided.outcome not in PROMOTED and decided.candidate:
            _diagnose(runner, layer, decided.candidate, number, of_step=decided.step)
        return
    positive = [s for s in _branches(runner, layer) if s.outcome == "positive" and s.candidate]
    if not positive:
        return
    policy = runner.spec.policy
    ranked = rank_branches(positive, policy, tie_break=policy.efficiency.resolution(layer))
    if len(ranked) == 1 or layer in ("model", "environment") or not policy.validate_together:
        _confirm(runner, plan, layer, ranked[0])
        return
    start = state.incumbent or plan.baseline
    combined = runner.executor.combine(
        CombineAsk(
            step=len(state.steps),
            layer=layer,
            start=start,
            branches=tuple(
                (s.step, s.candidate, s.paired.gain if s.paired else 0.0)
                for s in ranked
                if s.candidate is not None
            ),
        )
    )
    if len(combined.combines) <= 1:
        kept = next((s for s in ranked if s.step in combined.combines), ranked[0])
        _confirm(runner, plan, layer, kept)
        return
    _validate(runner, plan, layer, combined, ranked, number)


def _confirm(runner: "LabRunner", plan: Plan, layer: LabLayer, branch: LabStepped) -> None:
    """B139.10: the branch confirmed on the panel's discordant items at fresh seeds, both arms
    at once (note 137 §1; ties held for an efficiency promotion); adopted only when it holds."""
    policy = runner.spec.policy
    state = runner.state()
    index = len(state.steps)
    start = state.incumbent or plan.baseline
    assert branch.candidate is not None
    assert branch.paired is not None
    theirs = state.runs[config_key(start)]
    pairs = len(discordant(plan.panel, branch.runs, theirs))
    name = branch_name(layer, branch)
    runner.arm(costing(runner.spec, plan, state, runner.spent(state)))
    runner.append(
        LabStepStarted(
            step=index, layer=layer, items=2 * pairs, phase="confirm", attempt=branch.attempt,
            label=f"{name} on {pairs} fresh pairs",
        )
    )  # fmt: skip
    began = runner.clock()
    route = decide_step(branch.paired, policy, layer)
    efficiency = route.outcome == "promoted_efficiency"
    if not policy.confirm:
        # Note 137's `confirm` off: the branch's panel decides alone.
        _adopt_unconfirmed(runner, plan, layer, branch, index, efficiency)
        return
    confirmed: Confirmation
    extra: Played
    try:
        confirmed, extra = runner.confirm(
            plan, start, branch.candidate, branch.runs, ties=efficiency
        )
    except StepStoppedError as stopped:
        runner.append(
            LabStepped(
                step=index, layer=layer, phase="confirm", incumbent=start, candidate=None,
                paired=None, outcome="stopped", reasons=(stopped.text,), spend=stopped.spend,
                seconds=round(runner.clock() - began, 3), confirms=branch.step,
                attempt=branch.attempt, label=branch.label,
            )
        )  # fmt: skip
        runner.stopped_step(stopped, plan, index, layer)
        raise
    except StepFailedError as failed:
        runner.append(
            LabStepped(
                step=index, layer=layer, phase="confirm", incumbent=start, candidate=None,
                paired=None, outcome="failed", reasons=(failed.text,), spend=failed.spend,
                seconds=round(runner.clock() - began, 3), confirms=branch.step,
                attempt=branch.attempt, label=branch.label,
            )
        )  # fmt: skip
        runner.interrupt("defect", index, failed.text)
    outcome: StepOutcome = (
        ("promoted_efficiency" if efficiency else "promoted") if confirmed.held else "not_confirmed"
    )
    stepped = LabStepped(
        step=index, layer=layer, phase="confirm", incumbent=start, candidate=branch.candidate,
        runs=branch.runs, paired=branch.paired, outcome=outcome,
        reasons=(
            f"{name} was positive: {route.reasons[-1] if route.reasons else ''}".rstrip(": "),
            confirmation_text(confirmed),
        ),
        spend=played_spend(extra), seconds=round(runner.clock() - began, 3),
        episodes=len(extra.fresh()), confirmation=confirmed, confirms=branch.step,
        attempt=branch.attempt, label=branch.label, frontier=branch.frontier,
    )  # fmt: skip
    if outcome in PROMOTED:
        stepped = stepped.model_copy(update={"innovation": runner.executor.describe(stepped)})
    runner.append(stepped)
    runner.progress(
        f"step {index}: confirmation of {name}: {outcome}; {confirmation_text(confirmed)}"
    )
    if outcome in PROMOTED:
        runner.executor.promote(layer, start, branch.candidate, index, branch.paired)


def _adopt_unconfirmed(
    runner: "LabRunner",
    plan: Plan,
    layer: LabLayer,
    branch: LabStepped,
    index: int,
    efficiency: bool,
) -> None:
    """A spec without note 137's confirmation adopts its lone positive branch on its panel."""
    state = runner.state()
    start = state.incumbent or plan.baseline
    assert branch.candidate is not None
    assert branch.paired is not None
    stepped = LabStepped(
        step=index, layer=layer, phase="confirm", incumbent=start, candidate=branch.candidate,
        runs=branch.runs, paired=branch.paired,
        outcome="promoted_efficiency" if efficiency else "promoted",
        reasons=(
            f"{branch_name(layer, branch)} was positive; adopted on its panel without a "
            "fresh-pair confirmation (the spec's `confirm` is off)",
        ),
        spend=SpendTotal(), seconds=0.0, confirms=branch.step, attempt=branch.attempt,
        label=branch.label, frontier=branch.frontier,
    )  # fmt: skip
    stepped = stepped.model_copy(update={"innovation": runner.executor.describe(stepped)})
    runner.append(stepped)
    runner.executor.promote(layer, start, branch.candidate, index, branch.paired)


def _validate(
    runner: "LabRunner",
    plan: Plan,
    layer: LabLayer,
    combined: Combined,
    ranked: Sequence[LabStepped],
    number: int,
) -> None:
    """B139.4, B139.12, B139.15: the combination plays the panel against the start's existing
    outcomes under the look, stopping both ways; adopted when the step rule passes, without a
    fresh-pair confirmation. One that does not hold adopts nothing, is diagnosed, and its note
    is passed to later loops."""
    spec = runner.spec
    state = runner.state()
    index = len(state.steps)
    start = state.incumbent or plan.baseline
    by_step = {s.step: s for s in ranked}
    attempts = [by_step[s].attempt or s for s in combined.combines if s in by_step]
    together = f"{branches_label(layer, attempts)} together"
    runner.arm(costing(spec, plan, state, runner.spent(state)))
    runner.append(
        LabStepStarted(
            step=index, layer=layer, items=len(plan.panel), phase="validate",
            combines=combined.combines, label=together,
        )
    )  # fmt: skip
    runner.progress(f"step {index}: validation: {together}")
    began = runner.clock()
    theirs = state.runs.get(config_key(start))
    assert theirs is not None, "the start was played on the panel"
    try:
        played, rule = _panel(runner, plan, layer, combined.candidate, theirs)
        paired = pair(played.runs, theirs)
        decision, early = _decided(runner, played, theirs, rule, layer)
    except StepFailedError as failed:
        runner.append(
            LabStepped(
                step=index, layer=layer, phase="validate", incumbent=start, candidate=None,
                paired=None, outcome="failed", reasons=(failed.text,), spend=failed.spend,
                seconds=round(runner.clock() - began, 3), combines=combined.combines,
                label=together,
            )
        )  # fmt: skip
        runner.interrupt("defect", index, failed.text)
    except StepStoppedError as stopped:
        runner.append(
            LabStepped(
                step=index, layer=layer, phase="validate", incumbent=start, candidate=None,
                paired=None, outcome="stopped", reasons=(stopped.text,), spend=stopped.spend,
                seconds=round(runner.clock() - began, 3), combines=combined.combines,
                label=together,
            )
        )  # fmt: skip
        runner.stopped_step(stopped, plan, index, layer)
        raise
    outcome: StepOutcome = decision.outcome if decision.outcome in PROMOTED else "not_confirmed"
    reasons = (
        *decision.reasons,
        "adopted: the combination holds up together"
        if outcome in PROMOTED
        else "not confirmed: the interventions were positive alone but not together; passed to "
        "later loops as a note",
    )
    stepped = LabStepped(
        step=index, layer=layer, phase="validate", incumbent=start, candidate=combined.candidate,
        runs=played.runs, paired=paired, outcome=outcome, reasons=reasons,
        spend=played_spend(played), seconds=round(runner.clock() - began, 3),
        episodes=len(played.fresh()), reused=len(played.reused), early=early,
        combines=combined.combines, parts=combined.parts, left_out=combined.left_out,
        label=together,
    )  # fmt: skip
    if outcome in PROMOTED:
        stepped = stepped.model_copy(update={"innovation": runner.executor.describe(stepped)})
    runner.append(stepped)
    runner.progress(f"step {index}: validation of {together}: {outcome}; " + "; ".join(reasons))
    if outcome in PROMOTED:
        runner.executor.promote(layer, start, combined.candidate, index, paired)
        return
    # Note 139 §3, point 5: the combination's failures, diagnosed as a branch's are.
    _diagnose(runner, layer, combined.candidate, number, of_step=index)


# --- The loop's end ------------------------------------------------------------------------------


def _finish_loop(
    runner: "LabRunner", plan: Plan, layer: LabLayer, number: int, start: LabConfig
) -> None:
    """B138.18 (amended), B139.3, B139.13: the loop's finding from the measurement that decided
    its adoption, its interval and detectable gain, and the steps behind it."""
    policy = runner.spec.policy
    state = runner.state()
    log = runner.store.read()
    steps = [s for s in state.steps if s.layer == layer]
    branches = [s for s in steps if s.phase == "planned"]
    decided = next((s for s in reversed(steps) if s.phase in ("confirm", "validate")), None)
    theirs = state.runs.get(config_key(start), ())
    # B138.18: what the scan detects is its design's, the full panel under the stopping rule.
    detectable = detectable_gain(theirs, len(plan.panel))
    adopted = decided if decided is not None and decided.outcome in PROMOTED else None
    unconfirmed = (
        decided.step
        if decided is not None and decided.phase == "validate" and decided.outcome not in PROMOTED
        else None
    )
    lost = ""
    if unconfirmed is not None:
        record = loop_record(
            lab_run_name(runner.loaded.name, runner.seed, simulated=runner.synthetic), log
        )
        diagnosis = next(
            (
                e.payload
                for e in log
                if isinstance(e.payload, PhaseDiagnosed) and e.payload.of_step == unconfirmed
            ),
            None,
        )
        if record is not None:
            note = combination_note(record, unconfirmed, diagnosis, detectable)
            worst = max(note.lost, key=lambda x: (x.lost, -x.step), default=None)
            if worst is not None and worst.lost:
                lost = (
                    f"the combination lost {worst.lost} of the {worst.fixed} items "
                    f"{worst.name} fixed alone"
                )
    text = loop_finding(number, layer, branches, decided, detectable, lost=lost)
    if layer == "model":
        settled, why = model_settled(steps, state.runs, policy)
    else:
        settled, why = False, NEVER_SETTLED.format(layer=LAYER_WORDS[layer])
    # Note 139 §3, note 140 §2: a loop's figures are the measurement that adopted its change,
    # or a failed validation's (labelled not adopted); a loop that adopted nothing and
    # validated nothing has none.
    measured = (
        decided
        if decided is not None
        and decided.paired is not None
        and (adopted is not None or decided.phase == "validate")
        else None
    )
    began = next((e.at for e in log if isinstance(e.payload, LabStepStarted)), None)
    minutes = (log[-1].at - began).total_seconds() / 60 if began is not None and log else 0.0
    diagnosed = [e.payload for e in log if isinstance(e.payload, PhaseDiagnosed)]
    episodes = sum(s.episodes for s in steps) + sum(len(d.runs) - d.reused for d in diagnosed)
    source = (
        adopted.confirms if adopted is not None and adopted.phase == "confirm" else
        adopted.step if adopted is not None else None
    )  # fmt: skip
    finished = PhaseFinished(
        loop=number,
        layer=layer,
        steps=tuple(s.step for s in steps),
        adopted=source,
        finding=text,
        gain=measured.paired.gain if measured is not None and measured.paired is not None else None,
        low=measured.paired.low if measured is not None and measured.paired is not None else None,
        high=measured.paired.high if measured is not None and measured.paired is not None else None,
        detectable=round(detectable, 6) if detectable is not None else None,
        settled=settled,
        settled_reason=why,
        minutes=round(minutes, 2),
        episodes=episodes,
        positive=tuple(s.step for s in branches if s.outcome == "positive"),
        adopted_by=adopted.step if adopted is not None else None,
        unconfirmed=unconfirmed,
    )
    runner.append(finished)
    runner.progress(f"{loop_name(number, layer)}: {text} ({why})")
