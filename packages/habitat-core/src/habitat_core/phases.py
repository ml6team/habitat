"""A quick scan in phases (design note 138): which phase a learning loop runs, when the model
layer is settled, a phase's finding in one sentence, models named in words, and the planner's
dossier and fixed plan. Pure.

Each loop runs one layer (design note 139 §1): the spec's `loops`, else the layers it
configures in a fixed order (model, prompt, harness, environment). Only the model layer can be
settled: its options are a finite list; a settled layer is stated in the model loop's finding
and the dossier, and no longer skips a loop. Design note 139 adds the loop's finding from the
measurement that decided its adoption, the tie-break, and an unconfirmed combination's note.
"""

import math
import re
from collections.abc import Mapping, Sequence
from statistics import NormalDist

from .domain import Value
from .events import AttemptProposed, LabStepped, Log, LoopPlanned, PhaseDiagnosed, PhaseFinished
from .lab import PROMOTED, LabPolicy, LabState, lab_state
from .lab_types import (
    DiagnosedCluster,
    LabConfig,
    LabLayer,
    OptionSettings,
    PanelRun,
)
from .sequential import difficulties, p_gain_at_least

_NORMAL = NormalDist()
# B138.20: a model option not adopted keeps the layer open while its chance of the minimum
# gain is at least this (note 098's `stop_probability`).
SETTLED_BELOW = 0.25
# B138.21: a confirmed adoption elsewhere of at least twice the minimum gain reopens it.
REOPEN_FACTOR = 2.0
# B138.18: the gain above which a candidate the rule did not adopt reads as inconclusive.
MIN_SHOWN = 0.005
# B138.18: the detectable gain's error rates, one-sided.
ALPHA, POWER = 0.05, 0.8


# --- What each earlier loop did ---------------------------------------------------------------


class LoopRecord(Value):
    """One finished loop of the experiment, as its run's log has it."""

    loop: int
    run: str
    phase: LabLayer | None
    finished: PhaseFinished | None
    attempts: tuple[AttemptProposed, ...] = ()
    steps: tuple[LabStepped, ...] = ()
    # The loop's start: its panel's runs and the run it reused them from (none: played).
    start: tuple[PanelRun, ...] = ()
    start_from: str | None = None
    # Design note 139 §3: an unconfirmed combination's note, which later loops read (B139.16).
    note: "CombinationNote | None" = None


def loop_record(run: str, log: Log) -> LoopRecord | None:
    """The loop a run's log holds; none for a run with no plan of a phased loop. A loop whose
    validation did not hold carries its combination's note (B139.16, B139.19)."""
    planned = next((e.payload for e in log if isinstance(e.payload, LoopPlanned)), None)
    if planned is None:
        return None
    finished = next((e.payload for e in log if isinstance(e.payload, PhaseFinished)), None)
    state = lab_state(log)
    start = next((s for s in state.steps if s.layer == "baseline"), None)
    record = LoopRecord(
        loop=planned.loop,
        run=run,
        phase=planned.phase,
        finished=finished,
        attempts=tuple(e.payload for e in log if isinstance(e.payload, AttemptProposed)),
        steps=tuple(s for s in state.steps if s.layer != "baseline"),
        start=start.runs if start is not None else (),
        start_from=start.reused_from if start is not None else None,
    )
    if finished is None or finished.unconfirmed is None:
        return record
    diagnosis = next(
        (
            e.payload
            for e in log
            if isinstance(e.payload, PhaseDiagnosed) and e.payload.of_step == finished.unconfirmed
        ),
        None,
    )
    graded = [r for r in record.start if r.graded]
    note = combination_note(
        record, finished.unconfirmed, diagnosis, detectable_gain(record.start, len(graded))
    )
    return record.model_copy(update={"note": note})


def settled_layers(
    history: Sequence[LoopRecord], policy: LabPolicy
) -> dict[LabLayer, PhaseFinished]:
    """B138.20, B138.21: the layers settled by the history, each with the phase it rests on.
    A later confirmed adoption of at least twice `min_gain` in another layer reopens them."""
    settled: dict[LabLayer, PhaseFinished] = {}
    for record in history:
        found = record.finished
        if found is None:
            continue
        if found.settled:
            settled[found.layer] = found
        elif found.adopted is not None and (found.gain or 0.0) >= REOPEN_FACTOR * policy.min_gain:
            reopened: list[LabLayer] = [key for key in settled if key != found.layer]
            for key in reopened:
                del settled[key]
    return settled


# --- The model layer's settled rule --------------------------------------------------------------


def model_settled(
    steps: Sequence[LabStepped], runs: Mapping[str, tuple[PanelRun, ...]], policy: LabPolicy
) -> tuple[bool, str]:
    """B138.20: settled when every option the phase did not adopt has P(gain >= min_gain)
    below 0.25 against the configuration it was compared with; the reason, in words."""
    from .lab import config_key

    adopted = {
        s.candidate.option
        for s in steps
        if s.candidate and (s.phase == "adopt" or (s.phase == "confirm" and s.outcome in PROMOTED))
    }
    open_options: list[str] = []
    for step in steps:
        if (
            step.phase in ("adopt", "confirm", "validate")
            or step.candidate is None
            or step.candidate.option in adopted
        ):
            continue
        theirs = runs.get(config_key(step.incumbent), ())
        chance = p_gain_at_least(theirs, step.runs, policy.min_gain)
        if chance >= SETTLED_BELOW:
            open_options.append(f"{step.label or step.candidate.option} ({chance:.2f})")
    if open_options:
        return False, (
            "not settled: P(gain of at least "
            f"{policy.min_gain * 100:.0f} pts) is {SETTLED_BELOW} or more for "
            + ", ".join(open_options)
        )
    return True, (
        f"settled: every option not adopted has P(gain of at least {policy.min_gain * 100:.0f} "
        f"pts) below {SETTLED_BELOW}"
    )


# --- A phase's finding ------------------------------------------------------------------------


def detectable_gain(incumbent: Sequence[PanelRun], items: int) -> float | None:
    """B138.18: the gain the step rule detects at one-sided alpha 0.05 and power 0.8 on
    `items` paired items, at the per-item discordance the incumbent's task rates imply."""
    graded = [r for r in incumbent if r.graded]
    if not graded or items <= 0:
        return None
    logits = difficulties(incumbent)
    rates = [1 / (1 + math.exp(-logits[(r.department, r.task_id)])) for r in graded]
    discordance = sum(2 * p * (1 - p) for p in rates) / len(rates)
    z = _NORMAL.inv_cdf(1 - ALPHA) + _NORMAL.inv_cdf(POWER)
    return z * math.sqrt(discordance / items)


def signed(value: float) -> str:
    """Points with their sign, never "-0"."""
    return f"{round(value * 100) + 0:+d}"


def _pts(value: float) -> str:
    return f"{signed(value)} pts"


def _interval(step: LabStepped) -> str:
    if step.paired is None:
        return ""
    return f" (95% interval {signed(step.paired.low)} to {signed(step.paired.high)} pts)"


def finding(
    layer: LabLayer,
    steps: Sequence[LabStepped],
    adopted: LabStepped | None,
    start: str,
    detectable: float | None,
) -> str:
    """B138.18: the phase's finding in one sentence: the decision, its interval, and what the
    scan could not detect; a null result reads as one."""
    could_not = (
        f"; this scan cannot detect gains below about {detectable * 100:.0f} pts"
        if detectable is not None
        else ""
    )
    if adopted is not None and adopted.paired is not None:
        what = adopted.label or (adopted.innovation.title if adopted.innovation else layer)
        route = "faster at the same success" if adopted.outcome == "promoted_efficiency" else ""
        confirmed = (
            f", confirmed {adopted.confirmation.wins} to {adopted.confirmation.losses} on "
            "fresh pairs"
            if adopted.confirmation is not None
            else ""
        )
        return (
            f"{what} replaces {start}: {_pts(adopted.paired.gain)}{_interval(adopted)} on "
            f"{adopted.paired.n} items{confirmed}" + (f", {route}" if route else "") + "."
        )
    played = [s for s in steps if s.paired is not None and s.paired.n > 0]
    tried = len(steps)
    if not played:
        refused = tried - len(played)
        return (
            f"No {layer} change reached its panel: {refused} attempt"
            f"{'s' if refused != 1 else ''} refused before playing{could_not}."
        )
    best = max(played, key=lambda s: s.paired.gain if s.paired else -1.0)
    assert best.paired is not None
    noun = "option" if layer == "model" else "attempt"
    worse = [s for s in played if s is not best and s.outcome == "regressed" and s.paired]
    others = f"; {len(worse)} other{'s' if len(worse) != 1 else ''} regressed" if worse else ""
    if best.paired.gain >= MIN_SHOWN:
        # Ahead, but short of the rule: the scan could not tell (25 Oct 2026).
        return (
            f"No {noun} is adopted: the best, {best.label or noun}, "
            f"{_pts(best.paired.gain)}{_interval(best)} on {best.paired.n} items, is "
            f"inconclusive (P(better) {best.paired.p_better:.2f}){others}{could_not}."
        )
    return (
        f"No {noun} beats {start}: the best, {best.label or noun}, "
        f"{_pts(best.paired.gain)}{_interval(best)} on {best.paired.n} items{others}{could_not}."
    )


# --- Models in words (B138.23) ---------------------------------------------------------------

_FAMILIES = {"qwen3.5": "Qwen3.5", "gemma4": "Gemma 4", "gemma3": "Gemma 3"}


def model_label(model: str) -> str:
    """A model id in words: `qwen3.5:4b-16k` reads "Qwen3.5 4B", `gemma4:e4b-16k` "Gemma 4
    E4B", `qwen3.5-35b-a3b` "Qwen3.5 35B-A3B"; an id it does not know reads as itself."""
    found = re.fullmatch(r"([a-z]+[0-9.]*)[:-]([a-z0-9]+(?:-a[0-9]+b)?)(?:-[0-9]+k)?", model)
    if found is None or found.group(1) not in _FAMILIES:
        return model
    size = found.group(2).upper()
    return f"{_FAMILIES[found.group(1)]} {size}"


def reasoning_label(reasoning: str | None) -> str:
    if reasoning in (None, "", "none"):
        return "no reasoning"
    return f"{reasoning} reasoning"


def option_label(settings: OptionSettings) -> str:
    """B138.23: "Gemma 4 E4B, low reasoning"."""
    return f"{model_label(settings.model)}, {reasoning_label(settings.reasoning)}"


def config_label(
    config: LabConfig,
    start: LabConfig,
    options: Mapping[str, OptionSettings],
    baseline_model: str,
) -> str:
    """What a model step plays, in words: its option's model, or the start's model."""
    if config.option is not None and config.option in options:
        return option_label(options[config.option])
    if config.option is not None:
        return config.option
    return baseline_model if config.option == start.option else "the start's model"


# --- The planner's dossier and the fixed plan (design note 138 §3) --------------------------


def _percent(value: float) -> str:
    return f"{value:.0%}"


def _panel_lines(head: str, runs: Sequence[PanelRun]) -> list[str]:
    graded = [r for r in runs if r.graded]
    passes = sum(r.passed for r in graded)
    by_task: dict[str, list[int]] = {}
    for r in graded:
        found = by_task.setdefault(r.task_id, [0, 0])
        found[0] += int(r.passed)
        found[1] += 1
    return [
        f"{head}: {passes} of {len(graded)} panel items passed "
        f"({_percent(passes / len(graded)) if graded else 'none graded'}).",
        "  per task (passed of played): "
        + ", ".join(f"{t}: {p} of {n}" for t, (p, n) in sorted(by_task.items(), key=_num)),
    ]


def dossier(
    start: tuple[str | None, Sequence[PanelRun]] | None,
    history: Sequence[LoopRecord],
    settled: Mapping[LabLayer, PhaseFinished],
    phase: LabLayer | None,
    diagnosis: PhaseDiagnosed | None,
) -> tuple[str, ...]:
    """The facts the planner reads, line by line, from the record alone: the baseline
    condition (loop 1's start), every earlier loop, the layers settled, this loop's start
    and phase, and its diagnosis."""
    lines: list[str] = []
    first = history[0] if history else None
    if first is not None and first.start:
        lines.extend(
            _panel_lines(f"Baseline condition ({first.start_from or 'loop 1'})", first.start)
        )
    elif start is not None and not history:
        name, runs = start
        lines.extend(_panel_lines(f"Baseline condition ({name or 'this loop'})", runs))
    for record in history:
        head = loop_name(record.loop, record.phase)
        lines.append(head + (f". Finding: {record.finished.finding}" if record.finished else "."))
        for attempt in record.attempts:
            step = next((s for s in record.steps if s.step == attempt.step), None)
            outcome = (
                f"{step.outcome.replace('_', ' ')}"
                + (
                    f", gain {_pts(step.paired.gain)}{_interval(step)}"
                    if step and step.paired
                    else ""
                )
                if step is not None
                else "not played"
            )
            aim = attempt.aim or "no aim recorded"
            refused = f" (refused: {attempt.refused})" if attempt.refused else ""
            lines.append(
                f"  intervention {attempt.attempt} ({attempt.surface}): aim: {aim}; "
                f"{outcome}{refused}"
            )
        lines.extend(_decided_lines(record))
        if record.note is not None:
            lines.extend(note_lines(record.note))
    for layer, found in settled.items():
        lines.append(
            f"Settled: the {LAYER_WORDS[layer]} layer, by learning loop {found.loop} "
            f"({found.settled_reason})."
        )
    if history and start is not None:
        lines.extend(_panel_lines("This loop's start (the last adopted measurement)", start[1]))
    if phase is not None:
        lines.append(f"This loop changes the {LAYER_WORDS[phase]} layer only.")
        if phase in settled:
            lines.append(
                f"The {LAYER_WORDS[phase]} layer was settled by learning loop "
                f"{settled[phase].loop}; this loop runs it because the spec lists it again."
            )
    if diagnosis is not None:
        graded = [r for r in diagnosis.runs if r.graded]
        lines.append(
            f"Diagnosis on {len(graded)} train episodes: {sum(r.passed for r in graded)} passed."
        )
        lines.extend(
            f"  cluster {c.signature}: {c.support} episodes on tasks {', '.join(c.tasks)}; "
            f"fix surface: {c.surface}"
            for c in diagnosis.clusters
        )
    return tuple(lines)


def _decided_lines(record: LoopRecord) -> list[str]:
    """A loop's confirmation or validation, in the dossier."""
    layer: LabLayer = record.phase or "prompt"
    by_step = {s.step: s for s in record.steps}
    lines: list[str] = []
    for step in record.steps:
        if step.phase == "confirm":
            branch = by_step.get(step.confirms or -1)
            name = branch_name(layer, branch) if branch is not None else "a branch"
            found = step.confirmation
            record_text = f" (won {found.wins}, lost {found.losses})" if found else ""
            lines.append(
                f"  confirmation of {name} on fresh pairs: "
                f"{'adopted' if step.outcome in PROMOTED else 'not confirmed'}{record_text}"
            )
        elif step.phase == "validate":
            names = [branch_name(layer, by_step[c]) for c in step.combines if c in by_step]
            gain = f", gain {_pts(step.paired.gain)}{_interval(step)}" if step.paired else ""
            lines.append(
                f"  validation of {_and(names)} together: "
                f"{'adopted' if step.outcome in PROMOTED else 'not confirmed'}{gain}"
            )
    return lines


def _num(item: tuple[str, object]) -> tuple[int, str]:
    key = item[0]
    return (int(key), key) if key.isdigit() else (10**9, key)


class FixedPlan(Value):
    summary: str
    focus: str
    hypotheses: tuple[str, ...] = ()
    avoid: tuple[str, ...] = ()


# B138.2: the surfaces a fixed plan aims a phase's attempts at, per phase.
_SURFACES: dict[LabLayer, tuple[str, ...]] = {
    "prompt": ("context content",),
    "harness": ("harness code", "harness configuration"),
    "environment": ("context content", "environment"),
    "model": (),
}


def fixed_plan(
    phase: LabLayer | None,
    clusters: Sequence[DiagnosedCluster],
    history: Sequence[LoopRecord],
    attempts: int,
) -> FixedPlan:
    """B138.2: the plan when the planner's answer is discarded: the largest addressable
    cluster for the phase as its focus, and earlier attempts' aims to avoid."""
    avoid = tuple(a.aim for r in history for a in r.attempts if a.aim and r.phase == phase)
    if phase is None:
        return FixedPlan(summary="Every layer is settled: nothing is left to run.", focus="")
    if phase == "model":
        return FixedPlan(
            summary="Play every model option not settled on the panel, one after another, "
            "and adopt the winner if one beats the start.",
            focus="the start's model against each option",
        )
    surfaces = _SURFACES[phase]
    fits = [c for c in clusters if any(s in c.surface for s in surfaces)] or list(clusters)
    ranked = sorted(fits, key=lambda c: -c.support)
    focus = ranked[0].signature if ranked else "the diagnosis's failed episodes"
    hypotheses = tuple(f"address {c.signature} ({c.support} episodes)" for c in ranked[:attempts])
    return FixedPlan(
        summary=f"Address the largest failure cluster the {phase} layer can fix, then the next.",
        focus=focus,
        hypotheses=hypotheses,
        avoid=avoid,
    )


def phase_steps(state: LabState) -> tuple[LabStepped, ...]:
    """The steps of a run's phase (every step but the start)."""
    return tuple(s for s in state.steps if s.layer != "baseline")


def adopted_step(steps: Sequence[LabStepped]) -> LabStepped | None:
    """The phase's adopted step: its sweep's adoption or a promoted attempt, the last."""
    kept = [s for s in steps if s.outcome in PROMOTED]
    return kept[-1] if kept else None


# --- Design note 139: one layer per loop, branches, their confirmation and validation ------------

# B140.7: a loop's layer in words; the layer id `prompt` stays in specs and records.
LAYER_WORDS: dict[LabLayer, str] = {
    "model": "models",
    "prompt": "context",
    "harness": "harness",
    "environment": "environment",
}


def loop_name(loop: int, layer: LabLayer | None) -> str:
    """B140.7: "Learning loop 1: models"; a loop before its layer is known is "Learning loop 1"."""
    return f"Learning loop {loop}: {LAYER_WORDS[layer]}" if layer else f"Learning loop {loop}"


def resolution_seconds(step: LabStepped) -> float | None:
    """A branch's time to successful resolution on its panel: its seconds over its passes."""
    if step.paired is None or step.paired.candidate.passes == 0:
        return None
    arm = step.paired.candidate
    return arm.seconds / arm.passes


def rank_branches(
    steps: Sequence[LabStepped], policy: LabPolicy, *, tie_break: bool
) -> tuple[LabStepped, ...]:
    """B139.18: the branches best first, by gain; with `tie_break` (models and harness on a
    self-hosted profile), gains within `min_gain` of the best count as a tie, which the lower
    time to successful resolution wins, then the next best the same way."""
    left = sorted(steps, key=lambda s: (-(s.paired.gain if s.paired else -1.0), s.step))
    ranked: list[LabStepped] = []
    while left:
        best = left[0]
        if tie_break and best.paired is not None:
            top = best.paired.gain
            tied = [
                s for s in left if s.paired is not None and top - s.paired.gain < policy.min_gain
            ]
            best = min(
                tied,
                key=lambda s: (
                    resolution_seconds(s) if resolution_seconds(s) is not None else math.inf,
                    -(s.paired.gain if s.paired else 0.0),
                    s.step,
                ),
            )
        ranked.append(best)
        left = [s for s in left if s is not best]
    return tuple(ranked)


def _noun(layer: LabLayer) -> str:
    return "option" if layer == "model" else "intervention"


def branch_name(layer: LabLayer, step: LabStepped) -> str:
    """A branch by its attempt's number: "intervention 2" ("option 2" in a models loop)."""
    return f"{_noun(layer)} {step.attempt or step.step}"


def _what(step: LabStepped) -> str:
    """What a branch changed, in words: its label without the loop's own prefix."""
    label = step.label or ""
    return re.sub(r"^(\w+ attempt \d+|intervention \d+|option \d+)(?: of \d+)?: ", "", label)


def _and(names: Sequence[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def branches_label(layer: LabLayer, attempts: Sequence[int]) -> str:
    """The branches by number: "interventions 1 and 3" ("options ..." in a models loop)."""
    return _plural(layer, attempts)


def _plural(layer: LabLayer, attempts: Sequence[int]) -> str:
    noun = _noun(layer)
    return (
        f"{noun}s {_and([str(a) for a in attempts])}"
        if len(attempts) > 1
        else (f"{noun} {attempts[0]}" if attempts else noun)
    )


def _short(step: LabStepped) -> str:
    """The gain with its interval: "+12 pts (95% interval +1 to +23 pts)"."""
    if step.paired is None:
        return "no panel"
    return f"{_pts(step.paired.gain)}{_interval(step)}"


def _tokens_change(step: LabStepped) -> str:
    """The change in tokens an episode ("; tokens an episode -4%"), from the team's tokens when
    every run recorded them."""
    if step.paired is None:
        return ""
    mine, theirs = step.paired.candidate, step.paired.incumbent
    a = mine.team_tokens_per_episode or mine.tokens_per_episode
    b = theirs.team_tokens_per_episode or theirs.tokens_per_episode
    if not a or not b:
        return ""
    return f"; tokens an episode {round((a / b - 1) * 100) + 0:+d}%"


def _items(runs: Sequence[PanelRun]) -> set[tuple[str, str, int]]:
    return {(r.department, r.task_id, r.seed) for r in runs}


def loop_finding(
    loop: int,
    layer: LabLayer,
    branches: Sequence[LabStepped],
    decided: LabStepped | None,
    detectable: float | None,
    *,
    lost: str = "",
) -> str:
    """Design note 139 §4 (B138.18 amended): the loop's finding in one sentence: what it adopted
    and by which measurement, with its interval and what the scan could not detect, or why it
    adopted nothing, a null result included. `lost` is a failed validation's loss in words."""
    could_not = (
        f"; this scan cannot detect gains below about {detectable * 100:.0f} pts"
        if detectable is not None
        else ""
    )
    head = loop_name(loop, layer)
    by_step = {s.step: s for s in branches}
    if decided is not None and decided.phase == "validate":
        combined = [by_step[s] for s in decided.combines if s in by_step]
        which = _plural(layer, [s.attempt or s.step for s in combined])
        if decided.outcome in PROMOTED and decided.paired is not None:
            return (
                f"{head} adopts {which} together: {_pts(decided.paired.gain)}"
                f"{_interval(decided)} on {decided.paired.n} items against its start"
                f"{_tokens_change(decided)}{could_not}."
            )
        result = _short(decided) if decided.paired is not None else "not played"
        return (
            f"{which[0].upper()}{which[1:]} were positive alone but not together: {result}; "
            f"nothing adopted{'; ' + lost if lost else ''}; noted for later loops."
        )
    if decided is not None and decided.phase == "confirm":
        branch = by_step.get(decided.confirms or -1, decided)
        what = _what(branch)
        name = branch_name(layer, branch) + (f", {what}" if what else "")
        found = decided.confirmation
        pairs = (
            f"{len(_items(found.candidate) & _items(found.incumbent))} fresh pairs"
            if found is not None
            else "fresh pairs"
        )
        if decided.outcome in PROMOTED and branch.paired is not None:
            route = ", as good and faster" if decided.outcome == "promoted_efficiency" else ""
            return (
                f"{head} adopts {name}: {_pts(branch.paired.gain)}{_interval(branch)} on "
                f"{branch.paired.n} items, confirmed on {pairs}{route}."
            )
        record = f" (won {found.wins}, lost {found.losses})" if found is not None else ""
        return (
            f"{name[0].upper()}{name[1:]} was positive, {_short(branch)} against the start's "
            f"panel, but not confirmed on {pairs}{record}; nothing adopted{could_not}."
        )
    played = [s for s in branches if s.paired is not None and s.paired.n > 0]
    if not played:
        refused = len(branches)
        return (
            f"No {LAYER_WORDS[layer]} change reached its panel: {refused} "
            f"{_noun(layer)}{'s' if refused != 1 else ''} refused before playing{could_not}."
        )
    best = max(played, key=lambda s: s.paired.gain if s.paired else -1.0)
    what = _what(best)
    name = branch_name(layer, best) + (f" ({what})" if what else "")
    return (
        f"No {_noun(layer)} was positive: the best, {name}, {_short(best)} against the start's "
        f"panel{could_not}."
    )


# --- Design note 139 §3: an unconfirmed combination's note ------------------------------------


class NoteBranch(Value):
    """One combined branch in an unconfirmed combination's note."""

    step: int
    name: str
    aim: str | None
    pattern: str | None
    change: tuple[str, ...]
    gain: float | None
    low: float | None
    high: float | None
    p_better: float | None
    route: str
    fixed: tuple[str, ...]
    broke: tuple[str, ...]


class NoteCombination(Value):
    step: int
    combines: tuple[int, ...]
    parts: tuple[str, ...]
    left_out: tuple[str, ...]
    gain: float | None
    low: float | None
    high: float | None
    p_better: float | None
    detectable: float | None
    played: int


class NoteItem(Value):
    """One panel item: the start's, each branch's (by step) and the combination's outcome."""

    item: str
    start: str
    branches: dict[int, str]
    combination: str


class NoteLoss(Value):
    """The items a branch fixed alone that the combination lost, of those it fixed."""

    step: int
    name: str
    lost: int
    fixed: int


class CombinationNote(Value):
    """B139.19: what a later loop or a person needs to plan from a combination that did not
    hold, read from the records the loop already has; leads, not findings."""

    loop: int
    layer: LabLayer
    start_from: str | None
    start_items: int
    start_passes: int
    branches: tuple[NoteBranch, ...]
    combination: NoteCombination
    items: tuple[NoteItem, ...]
    lost: tuple[NoteLoss, ...]
    broke_alone: tuple[str, ...]
    failures: tuple[str, ...]
    met: tuple[str, ...]
    leads: tuple[str, ...]


def _key(run: PanelRun) -> str:
    return f"task {run.task_id} seed {run.seed}"


def _outcomes(runs: Sequence[PanelRun]) -> dict[str, str]:
    return {_key(r): ("pass" if r.passed else "fail") for r in runs if r.graded}


def combination_note(
    record: LoopRecord,
    validation: int,
    diagnosis: PhaseDiagnosed | None,
    detectable: float | None,
) -> CombinationNote:
    """B139.19: the note of the loop's failed validation `validation`: the start; each combined
    branch's aim, change, result and the items it fixed and broke; the combination's parts,
    left-out pieces, result and items played; per item every arm's outcome; the items each
    branch fixed alone that the combination lost; the combination's diagnosed failures; the
    pieces that met; and the leads by a fixed rule. A pure function of the records."""
    steps = {s.step: s for s in record.steps}
    found = steps[validation]
    layer: LabLayer = record.phase or "prompt"
    attempts = {a.step: a for a in record.attempts}
    start = _outcomes(record.start)
    mine = _outcomes(found.runs)
    branches: list[NoteBranch] = []
    by_branch: dict[int, dict[str, str]] = {}
    for step in found.combines:
        branch = steps.get(step)
        if branch is None:
            continue
        theirs = _outcomes(branch.runs)
        by_branch[step] = theirs
        proposed = attempts.get(step)
        paired = branch.paired
        branches.append(
            NoteBranch(
                step=step,
                name=branch_name(layer, branch),
                aim=proposed.aim if proposed is not None else None,
                pattern=proposed.analysis.pattern if proposed and proposed.analysis else None,
                change=proposed.lines if proposed is not None else (),
                gain=paired.gain if paired else None,
                low=paired.low if paired else None,
                high=paired.high if paired else None,
                p_better=paired.p_better if paired else None,
                route=branch.reasons[0] if branch.reasons else "",
                fixed=tuple(
                    k
                    for k, v in sorted(theirs.items(), key=_item_order)
                    if v == "pass" and start.get(k) == "fail"
                ),
                broke=tuple(
                    k
                    for k, v in sorted(theirs.items(), key=_item_order)
                    if v == "fail" and start.get(k) == "pass"
                ),
            )
        )
    keys = sorted(start, key=lambda k: _item_order((k, "")))
    items = tuple(
        NoteItem(
            item=k,
            start=start[k],
            branches={s: by_branch[s].get(k, "-") for s in by_branch},
            combination=mine.get(k, "-"),
        )
        for k in keys
    )
    lost = tuple(
        NoteLoss(
            step=b.step,
            name=b.name,
            lost=sum(1 for k in b.fixed if mine.get(k) == "fail"),
            fixed=len(b.fixed),
        )
        for b in branches
    )
    broken_by_branch = {k for b in branches for k in b.broke}
    broke_alone = tuple(
        k
        for k in keys
        if start.get(k) == "pass" and mine.get(k) == "fail" and k not in broken_by_branch
    )
    failures: list[str] = []
    if diagnosis is not None:
        failures.extend(
            f"cluster {c.signature}: {c.support} episodes; fix surface: {c.surface}"
            for c in diagnosis.clusters
        )
        failures.extend(
            f"episode {episode}: {turn.text or turn.kind}"
            for episode, turn in sorted(diagnosis.turns.items())
        )
    patterns: dict[str, list[str]] = {}
    for b in branches:
        if b.pattern:
            patterns.setdefault(b.pattern, []).append(b.name)
    met = [
        f"{_and(names)} addressed the same failure pattern: {pattern}"
        for pattern, names in patterns.items()
        if len(names) > 1
    ]
    met.extend(
        f"{steps[o.step].label or o.step}: {o.why}" if o.step in steps else o.why
        for o in found.left_out
    )
    ranked = sorted(branches, key=lambda b: (-(b.gain or 0.0), b.step))
    leads: list[str] = []
    if ranked:
        leads.append(
            f"{ranked[0].name} alone, the best positive branch ({_signed_or(ranked[0].gain)}), "
            "with its confirmation on fresh pairs"
        )
    if lost and len(branches) > 1:
        worst = max(lost, key=lambda x: (x.lost, -x.step))
        rest = [b.name for b in branches if b.step != worst.step]
        leads.append(
            f"the combination without {worst.name} (it lost {worst.lost} of the {worst.fixed} "
            f"items {worst.name} fixed alone): {_and(rest)}"
        )
    # Point 6's meeting, the lowest-ranked branch's piece left out: the same failure pattern
    # two branches addressed, or a component the combination took from one branch only.
    shared = [names for names in patterns.values() if len(names) > 1]
    if shared:
        names = shared[0]
        pattern = next(p for p, n in patterns.items() if n is names)
        lowest = [b.name for b in ranked if b.name in names][-1]
        others = _and([n for n in names if n != lowest])
        leads.append(
            f"the combination without {lowest}'s change, which addressed the same failure "
            f"pattern as {others}'s ({pattern})"
        )
    paired = found.paired
    return CombinationNote(
        loop=record.loop,
        layer=layer,
        start_from=record.start_from,
        start_items=len(start),
        start_passes=sum(1 for v in start.values() if v == "pass"),
        branches=tuple(branches),
        combination=NoteCombination(
            step=validation,
            combines=found.combines,
            parts=tuple(f"{p.piece} from {_step_name(layer, steps, p.step)}" for p in found.parts),
            left_out=tuple(f"{_step_name(layer, steps, o.step)}: {o.why}" for o in found.left_out),
            gain=paired.gain if paired else None,
            low=paired.low if paired else None,
            high=paired.high if paired else None,
            p_better=paired.p_better if paired else None,
            detectable=detectable,
            played=len(mine),
        ),
        items=items,
        lost=lost,
        broke_alone=broke_alone,
        failures=tuple(failures),
        met=tuple(met),
        leads=tuple(leads),
    )


def _signed_or(value: float | None) -> str:
    return _pts(value) if value is not None else "no gain recorded"


def _step_name(layer: LabLayer, steps: Mapping[int, LabStepped], step: int) -> str:
    found = steps.get(step)
    return branch_name(layer, found) if found is not None else f"step {step}"


def _item_order(entry: tuple[str, object]) -> tuple[int, int, str]:
    parts = entry[0].split()
    task = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 10**9
    seed = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
    return (task, seed, entry[0])


def note_lines(note: CombinationNote) -> tuple[str, ...]:
    """The note as a planner's dossier and a person read it, line by line."""
    lines = [
        f"{loop_name(note.loop, note.layer)}: an unconfirmed combination (its validation, step "
        f"{note.combination.step}); leads, not findings: item counts rest on a few items.",
        f"  Start: {note.start_passes} of {note.start_items} items passed"
        + (f" (reused from {note.start_from})" if note.start_from else "")
        + ".",
    ]
    for b in note.branches:
        result = (
            f"{_signed_or(b.gain)} (95% interval {signed(b.low)} to {signed(b.high)} pts), "
            f"P(better) {b.p_better:.2f}"
            if b.gain is not None
            and b.low is not None
            and b.high is not None
            and b.p_better is not None
            else "no result"
        )
        lines.append(
            f"  {b.name}: aim: {b.aim or 'none recorded'}; pattern: {b.pattern or 'none'}; "
            f"{result}; fixed {len(b.fixed)}, broke {len(b.broke)}."
        )
        lines.extend(f"    change: {line}" for line in b.change[:8])
    c = note.combination
    result = (
        f"{_signed_or(c.gain)} (95% interval {signed(c.low)} to {signed(c.high)} pts)"
        if c.gain is not None and c.low is not None and c.high is not None
        else "no result"
    )
    lines.append(f"  The combination: {result} on {c.played} items.")
    lines.extend(f"    took {part}" for part in c.parts)
    lines.extend(f"    left out {part}" for part in c.left_out)
    lines.extend(
        f"  {x.name} fixed {x.fixed} items alone; the combination lost {x.lost} of them."
        for x in note.lost
    )
    if note.broke_alone:
        lines.append(
            f"  The combination broke what no branch broke: {', '.join(note.broke_alone)}."
        )
    lines.extend(f"  Its failures: {line}" for line in note.failures[:12])
    lines.extend(f"  Met: {line}" for line in note.met)
    lines.extend(f"  Lead: {lead}" for lead in note.leads)
    return tuple(lines)


LoopRecord.model_rebuild()
