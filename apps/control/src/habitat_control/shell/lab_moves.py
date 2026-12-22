"""The lab agent chooses a loop's moves (design note 159, "How steps 4 and 5 are built").

Under a spec's `harness.lab`, control asks the lab agent before each move, in a fresh run of a
few iterations, for the next move, its arguments and its reason. It checks the move against
the loop's state (`habitat_core.harness_loop.move_problem`), makes it with step 3's own
functions (`shell.lab_harness`), records it (`MoveMade`, with the reason, the arguments and
what choosing took) and asks again. No move is a tool the lab agent calls: control is the
only caller of a move, so none is made that it has not checked.

Everything here is a function of what the run's log and its chain's logs hold. A loop reads
its moves and asks only for the next, so a run stopped anywhere, a pause between a choice and
its move included, is run again without making a move twice. A choice whose move was not
recorded is asked for again: nothing of it was kept.

- **A loop** ends when its `run_loop` has a verdict, when the lab agent ends the experiment
  run or the experiment, when it has used its moves, or when two moves in a row were refused.
- **An experiment run** is a stretch of loops (`ExperimentRunStarted`, `ExperimentRunEnded`):
  it ends at `end_experiment_run`, after its `max_loops`th loop, or with the experiment.
- **`index` and `track` are control's:** the index after every move that played episodes, the
  tracker's model after a loop's result and at an experiment run's end.
- **The strategy** (step 5) is in force from the experiment run that opens with it; each
  agent's part goes into that agent's ask. Control writes each version and each experiment
  run's figures to the lab agent's bank through the executor's `remember`.
"""
# pyright: reportPrivateUsage=false

import dataclasses
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Final, cast

from habitat_core.agent_claims import diagnosis_line, recommendations, unplayable
from habitat_core.canonical import sha256_hex
from habitat_core.change_screen import audit_drawn, reading_lines, screen_refusal
from habitat_core.events import (
    AgentLoopFinished,
    CandidatesRanked,
    ChangeSetRecorded,
    CheckPlayed,
    CheckStarted,
    ClassNamed,
    DiagnosisRecorded,
    ExperimentRunEnded,
    ExperimentRunStarted,
    LabPlanned,
    Log,
    MemoryUpdated,
    MemoryWritten,
    MoveMade,
    PlanRecorded,
    ResultRecorded,
    ReviewRecorded,
    ScenariosRan,
    ScreenRan,
    StrategyRevised,
    SurveyRecorded,
    VisitsReplayed,
)
from habitat_core.evidence_rows import agent_digest
from habitat_core.experiment_memory import deadline_of, minutes_left
from habitat_core.harness_asks import DIAGNOSE_QUESTION, LabAnswer
from habitat_core.harness_loop import (
    DEFAULT_STRATEGY,
    GOALS,
    LAB_FAILURES,
    NO_LEGAL_MOVE,
    ORGANISATION,
    PROVIDER_REFUSALS,
    REFUSALS,
    RULE_REVERTS,
    VERIFIED_WORDS,
    ChangeSetInHand,
    Counted,
    DiagnosisInHand,
    LoopState,
    PlanInHand,
    change_lines,
    check_ledger,
    fixed_next,
    legal_moves,
    move_arguments,
    move_problem,
    move_tokens,
    named_record,
    passes,
    plans_in_effect,
    record_id,
    short,
    source_ranked,
    strategy_comparison,
    strategy_of,
    trial_verdict,
    within,
)
from habitat_core.harness_records import (
    LAB_MOVES,
    ImprovementPlan,
    LoopResult,
    Move,
    MoveTool,
    ResultVerdict,
    Review,
    ReviewVerdict,
    Strategy,
)
from habitat_core.lab import LabAgentSpec
from habitat_core.lab_types import AgentPieces, LabConfig, VisitRecord
from pydantic import JsonValue

from habitat_control.core.evidence_report import evidence_report, report_lines
from habitat_control.core.harnesses import PROVIDER_REFUSED
from habitat_control.shell.lab_change_screen import screen_of
from habitat_control.shell.lab_checks import check_spec, end_check, track_reverted
from habitat_control.shell.lab_confirm import confirm
from habitat_control.shell.lab_decisions import (
    Reading,
    adoption_lines,
    asked_check,
    decide,
    decides,
    decision_lines,
    in_effect,
    measure,
    pinned_lines,
    precedent_lines,
    reading_of,
    reference_line,
    revert,
    write_precedents,
)
from habitat_control.shell.lab_evidence import enabled as evidence_enabled
from habitat_control.shell.lab_evidence import observed as observation_of
from habitat_control.shell.lab_evidence import plan_residuals
from habitat_control.shell.lab_harness import (
    Choice,
    ChooseAsk,
    RememberAsk,
    ReviewQuery,
    TrackQuery,
    _agents,
    _arms,
    _candidates,
    _chain,
    _Class,
    _finish,
    _flat,
    _index,
    _Loop,
    _made,
    _observe,
    _record_result,
    _run_loop,
    _stop_chain,
    _track,
    _visit_tokens,
    ask_diagnostic,
    audited_for,
    changed_for,
    name_class,
    not_admitted,
    planned_for,
    rate_of,
    screened_for,
    tokens_of,
    tracked_lines,
    tried_for,
)
from habitat_control.shell.lab_scenarios import (
    _clipped,
    _recorded,
    _scenarios,
    _survey,
    _until,
    screens,
)

# The entry of the lab agent's bank that holds its strategy, and an experiment run's.
STRATEGY_ENTRY: Final = "strategy"
# A memory entry's content is at most this long (`harness_records.MemoryEntry`).
ENTRY_CHARS: Final = 4000
# The move control records when the lab agent chose one that is no move at all (B159.81).
UNKNOWN: Final[MoveTool] = "unknown"
# The tools of control's own moves, which the lab agent never chooses.
CONTROLS: Final[tuple[MoveTool, ...]] = ("index", "track")


def _lab(loop: _Loop) -> LabAgentSpec:
    harness = loop.spec.harness
    assert harness is not None
    assert harness.lab is not None
    return harness.lab


# --- What the experiment recorded ----------------------------------------------------------------


def _loop_of(payloads: Sequence[object]) -> int | None:
    """The number of the loop a chain's run played, from what it recorded."""
    for payload in payloads:
        if isinstance(payload, MoveMade | AgentLoopFinished | ExperimentRunStarted):
            return payload.loop
    return None


def _history(loop: _Loop) -> list[object]:
    """Everything the experiment recorded, oldest first: the chain's earlier runs, then
    this run."""
    earlier = [p for _, payloads in reversed(_chain(loop)) for p in payloads]
    return [*earlier, *(e.payload for e in loop.runner.store.read())]


def _of[T](payloads: Sequence[object], kind: type[T]) -> list[T]:
    return [p for p in payloads if isinstance(p, kind)]


def _chosen(move: Move) -> bool:
    """Whether a move was the lab agent's to choose: not control's index or track, and not a
    move of a continued plan (B159.94)."""
    # Design note 166 (B166.23): nor an answer to control's ask after a broken check, which
    # is made after the loop's own moves and counts against none of its ceilings.
    return (
        move.tool not in CONTROLS
        and not move.arguments.get("continued")
        and not move.arguments.get("after_check")
    )


def _made_move(move: Move) -> bool:
    return move.refused is None


def counted_moves(chosen: Sequence[Move]) -> int:
    """B159.81: the made moves the loop's ceiling counts. Design note 169 (B169.6): a memo
    (a `run_loop` that added no assignment) counts against no ceiling."""
    return sum(1 for m in chosen if _made_move(m) and not m.memo)


def _strategy(loop: _Loop, history: Sequence[object]) -> Strategy:
    """B159.97: the strategy in force: its latest version the experiment recorded, else
    version 1, the workspace's text or the default."""
    recorded = [
        *(e.strategy for e in _of(history, ExperimentRunStarted)),
        *(e.strategy for e in _of(history, StrategyRevised)),
    ]
    if recorded:
        return max(recorded, key=lambda strategy: strategy.version)
    return strategy_of(loop.runner.loaded.strategy or DEFAULT_STRATEGY, 1)


def _open(loop: _Loop) -> _Loop | None:
    """B159.95: the experiment run this loop belongs to, opened when the one before it ended
    (`ExperimentRunStarted`, its number and its strategy); none when the experiment has had
    its `max_experiment_runs`."""
    runner, lab = loop.runner, _lab(loop)
    history = _history(loop)
    started, ended = _of(history, ExperimentRunStarted), _of(history, ExperimentRunEnded)
    mine = _recorded(runner, ExperimentRunStarted)
    last = started[-1] if started else None
    if mine:
        current = mine[-1]
    elif last is not None and all(e.experiment_run != last.experiment_run for e in ended):
        current = last
    else:
        number = (last.experiment_run if last is not None else 0) + 1
        if number > lab.max_experiment_runs:
            return None
        current = ExperimentRunStarted(
            loop=loop.number, experiment=loop.experiment, experiment_run=number,
            of=lab.max_experiment_runs, strategy=_strategy(loop, history),
            **_run_identity(loop, history),
        )  # fmt: skip
        runner.append(current)
        runner.progress(
            f"learning loop {loop.number}: experiment run {number} of "
            f"{lab.max_experiment_runs} starts, on strategy v{current.strategy.version}"
        )
    return dataclasses.replace(
        loop, experiment_run=current.experiment_run, strategy=_strategy(loop, _history(loop))
    )


def _run_identity(loop: _Loop, history: Sequence[object]) -> dict[str, Any]:
    """Design note 169, part 8 (B169.29): under version 2, what an experiment run ran with:
    the protocol, the start, the lab runner, the caps, the strategy's digest and each agent's
    configuration digest. Nothing under an earlier version, so its records keep their hash."""
    harness, lab = loop.spec.harness, _lab(loop)
    if harness is None or (harness.evidence or 1) < 2:
        return {}
    start = harness.start
    planned = next(iter(_of(history, LabPlanned)), None)
    runner_model = planned.lab_runner_model if planned is not None else None
    return {
        "protocol": harness.evidence,
        "start": start if isinstance(start, str) else f"checkpoint: {start.checkpoint}"
        if start is not None else "",
        "lab_runner": tuple(
            (k, v) for k, v in (("kind", loop.spec.lab_runner or ""), ("model", runner_model or ""))
            if v
        ),
        "caps": (
            ("moves", lab.moves), ("max_loops", lab.max_loops),
            ("max_experiment_runs", lab.max_experiment_runs),
            ("held_out_tasks", harness.held_out.tasks),
            ("held_out_replays", harness.held_out.replays),
        ),
        "strategy_digest": sha256_hex(_strategy(loop, history).model_dump_json()),
        "digests": tuple(
            (agent, agent_digest(loop.start.config, agent)) for agent in harness.agents
        ),
    }  # fmt: skip


def _run_loops(loop: _Loop) -> list[tuple[int, list[object]]]:
    """The loops of the loop's experiment run, oldest first, this one last: each its number
    and what it recorded."""
    history = _history(loop)
    opened = next(
        e.loop for e in _of(history, ExperimentRunStarted)
        if e.experiment_run == loop.experiment_run
    )  # fmt: skip
    found: list[tuple[int, list[object]]] = []
    for _, payloads in reversed(_chain(loop)):
        number = _loop_of(payloads)
        if number is not None and number >= opened:
            found.append((number, list(payloads)))
    return [*found, (loop.number, [e.payload for e in loop.runner.store.read()])]


def _run_logs(loop: _Loop) -> list[Log]:
    """The logs of the loops of the loop's experiment run, oldest first, this run's last."""
    runner = loop.runner
    opened = min(n for n, _ in _run_loops(loop))
    found: list[Log] = []
    for _, log in reversed(_scenarios(runner).chain_logs()):
        number = _loop_of([e.payload for e in log])
        if number is not None and number >= opened:
            found.append(log)
    return [*found, runner.store.read()]


def _run_moves(loop: _Loop) -> list[tuple[int, Move]]:
    return [(n, m.move) for n, payloads in _run_loops(loop) for m in _of(payloads, MoveMade)]


# --- A loop's state ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Hand:
    """What a loop holds before a move: its state as the rules read it, the surveys (none
    before the first), every counted diagnosis, plan and change set of the experiment by its
    record, and the experiment's history."""

    state: LoopState
    surveys: Mapping[str, SurveyRecorded]
    diagnoses: Mapping[str, Counted]
    plans: Mapping[str, PlanRecorded]
    change_sets: Mapping[str, ChangeSetRecorded]
    results: tuple[ResultRecorded, ...]
    history: tuple[object, ...]
    # Design note 166: this loop's screens of change sets, by the change set's record.
    screens: Mapping[str, ScreenRan] = field(default_factory=dict[str, ScreenRan])
    # Design note 166, part 4: this loop's held-out readings, by the change set's record.
    readings: Mapping[str, Reading] = field(default_factory=dict[str, Reading])


def _config_of(loop: _Loop, changed: ChangeSetRecorded) -> LabConfig:
    """The loop's configuration with a change set (`lab_harness._candidate`)."""
    current = loop.start.config
    agent = changed.change_set.agent
    pieces, found = current.pieces(agent), changed.candidate
    return current.with_pieces(
        agent,
        AgentPieces(
            context=found.context, harness=found.harness, option=pieces.option,
            curriculum=found.curriculum or pieces.curriculum,
        ),
    )  # fmt: skip


def _trial_of(loop: _Loop, changed: ChangeSetRecorded) -> VisitsReplayed | None:
    candidate = _config_of(loop, changed)
    return next(
        (
            r for r in _recorded(loop.runner, VisitsReplayed)
            if r.purpose == "trial" and r.candidate == candidate
        ),
        None,
    )  # fmt: skip


def _diagnosis_of(changed: ChangeSetRecorded, plans: Mapping[str, PlanRecorded]) -> str:
    """The diagnosis a change set answers: its plan's, or the one it was written from."""
    plan = changed.change_set.plan
    if plan is not None and plan in plans:
        return plans[plan].answers[0]
    return changed.answers[0] if changed.answers else ""


def _explored(history: Sequence[object], opened: int) -> int:
    """B169.19: the loops of this experiment run from `opened` whose chosen candidate was
    kept for exploration."""
    return sum(
        1
        for c in _of(history, CandidatesRanked)
        if c.loop >= opened and any(r.record == c.chosen and r.explore for r in c.candidates)
    )


def _hand(loop: _Loop) -> _Hand:
    """The loop's state, read from its log and its chain's."""
    runner, harness, lab = loop.runner, loop.spec.harness, _lab(loop)
    assert harness is not None
    history = _history(loop)
    mine: list[object] = [e.payload for e in runner.store.read()]
    # What was made on the configuration now in effect: this run's, and the chain's runs'
    # that started from it.
    current: list[object] = list(mine)
    for _, payloads in _chain(loop):
        start = next((p for p in _of(payloads, ScenariosRan) if p.purpose == "start"), None)
        if start is not None and start.config == loop.start.config:
            current.extend(payloads)
    surveyed = {s.agent for s in _of(history, SurveyRecorded)} >= set(harness.agents)
    surveys = _survey(runner, loop.plan, loop.number, loop.start) if surveyed else {}
    candidates, left = _candidates(loop, surveys, mine=True) if surveyed else ((), ())
    reviews: dict[str, ReviewVerdict] = {
        r.review.of: r.review.verdict for r in _of(history, ReviewRecorded)
    }
    results = _of(history, ResultRecorded)
    adopted = {r.result.change_set for r in results if r.result.verdict == "adopted"}
    by_plan = {r.result.plan: r.result.verdict for r in results if r.result.plan}
    moves = loop.moves()
    plans = {p.record: p for p in _of(history, PlanRecorded)}
    now = {p.record for p in _of(current, PlanRecorded)}
    planned = {p.answers[0]: p.record for p in _of(current, PlanRecorded) if p.answers}
    counted = {
        d.record: Counted(
            record=d.record, diagnosis=d.diagnosis, counts=d.counts, loop=d.loop or 1
        )
        for d in _of(history, DiagnosisRecorded) if d.counts is not None
    }  # fmt: skip
    ranked = {c.counted.record: "" for c in candidates} | {item.record: item.why for item in left}
    # Design note 169 (B169.19): under version 2, the candidates kept for exploration.
    explore = (
        dict(source_ranked(candidates, {a: s.visits for a, s in surveys.items()})[2].explore)
        if (harness.evidence or 1) >= 2 and candidates
        else {}
    )
    # Design note 171 (B171.1, B171.4): under version 2, each diagnosis's counterexamples on
    # the source, and why a plan has no change set to play.
    second = (harness.evidence or 1) >= 2
    executor = _agents(runner)

    def against(found: Counted) -> str:
        agent = found.diagnosis.agent or ""
        survey = surveys.get(agent)
        if not second or survey is None:
            return ""
        return diagnosis_line(found.diagnosis, agent, survey.visits)

    def unplayed(found: PlanRecorded) -> str:
        diagnosis = counted.get(found.answers[0]) if found.answers else None
        agent = diagnosis.diagnosis.agent if diagnosis is not None else None
        if not second or agent is None or agent not in loop.plan.stores:
            return ""
        return unplayable(found.plan, executor.agent_tools(agent, loop.plan.stores[agent]))

    diagnoses = [
        DiagnosisInHand(
            record=record, statement=found.diagnosis.failure_class,
            agent=found.diagnosis.agent or "", current=record in ranked,
            candidate=ranked.get(record) == "", why_not=ranked.get(record, ""),
            reviewed=reviews.get(record), plan=planned.get(record),
            explore=explore.get(record, ""), counted_against=against(found),
        )
        for record, found in sorted(
            counted.items(), key=lambda item: list(ranked).index(item[0]) if item[0] in ranked
            else len(ranked),
        )
    ]  # fmt: skip
    change_sets = {c.record: c for c in _of(history, ChangeSetRecorded)}
    here = {c.record for c in _of(mine, ChangeSetRecorded)}

    def trial(changed: ChangeSetRecorded) -> str | None:
        played = _trial_of(loop, changed) if changed.record in here else None
        if played is None:
            return None
        favoured, _ = trial_verdict(_flat(played.changed), _flat(played.unchanged))
        return "favoured" if favoured else "not_favoured"

    def screen(changed: ChangeSetRecorded) -> str | None:
        """Design note 166: what the change set's screen read, as the fixed order reads it."""
        seen = screen_of(runner, changed.record) if changed.record in here else None
        if seen is None or seen.reading is None:
            return None
        if not seen.reading.fixes:
            return "fixes_nothing"
        return "breaks" if seen.reading.breaks else "holds"

    sizes = harness.screen
    run = _run_moves(loop)
    opened = min(n for n, _ in _run_loops(loop))
    # Design note 166, part 4: where the lab agent decides, the readings in hand, the
    # adoptions of this experiment run in effect and those no check covered.
    deciding = decides(loop)
    readings: dict[str, Reading] = {}
    if deciding:
        for c in change_sets.values():
            read = (
                reading_of(loop, _config_of(loop, c), c.change_set.agent)
                if c.record in here else None
            )  # fmt: skip
            if read is not None:
                readings[c.record] = read
    ledger = check_ledger(history)
    # Design note 167: under the evidence protocol a plan is in effect by the check ledger
    # (B167.8), each such plan has its residual reading (B167.6), and a plan continued in
    # this loop is the lab agent's to implement (B167.7).
    protocol = evidence_enabled(loop)
    effect = set(plans_in_effect(history)) if protocol else set[str]()
    continued_here = (
        {_text(m.arguments, "plan") for m in moves if m.tool == "continue_plan" and _made_move(m)}
        if protocol
        else set[str]()
    )
    until = _until(runner)
    state = LoopState.model_validate(
        {
            "experiment_run": loop.experiment_run,
            "max_experiment_runs": lab.max_experiment_runs,
            "loop": loop.number - opened + 1,
            "max_loops": lab.max_loops,
            "moves_used": sum(1 for m in moves if _chosen(m) and _made_move(m)),
            "moves": lab.moves,
            "first_move": not any(_chosen(m) and _made_move(m) for _, m in run),
            "surveyed": surveyed,
            "observes": sum(1 for _, m in run if m.tool == "observe" and _made_move(m)),
            "diagnosed": any(m.tool == "diagnose" and _made_move(m) for m in moves),
            "agents": harness.agents,
            "trial_plays": harness.trial.plays,
            "screen": sizes is not None,
            "screen_asks": sizes.asks if sizes is not None else 5,
            "screen_guard": sizes.guard if sizes is not None else 8,
            "decides": deciding,
            "held_out_tasks": harness.held_out.tasks,
            "held_out_replays": harness.held_out.replays,
            "adoptions": [n for n in in_effect(loop, history) if n >= opened] if deciding else [],
            # A check can be asked for only where the spec sizes one (`harness.check`).
            "unchecked": ledger.open if deciding and check_spec(loop) is not None else (),
            "checked_here": any(c.kind == "asked" for c in _of(mine, CheckPlayed)),
            "evidence": protocol,
            "residuals": plan_residuals(loop, history, surveys) if protocol else (),
            # Design note 169: the protocol's version, the loops of this experiment run that
            # took a candidate for exploration, and the minutes left before the deadline.
            "evidence_version": harness.evidence or 0,
            "explored": _explored(history, opened),
            "minutes_left": (
                minutes_left(runner.clock(), deadline_of(until)) if until else None
            ),
            # Design note 171 (B171.8): what the candidates' keys retrieve of the
            # experiment's interventions.
            "tracked": (
                tracked_lines(loop, [counted[r] for r in ranked if r in counted])
                if second else ()
            ),
            "diagnoses": diagnoses,
            "plans": [
                PlanInHand(
                    record=p.record, diagnosis=p.answers[0] if p.answers else "",
                    supported=p.plan.supported, current=p.record in now,
                    reviewed=reviews.get(p.record),
                    implemented=any(
                        m.tool == "implement" and _made_move(m)
                        and m.arguments.get("plan") == p.record
                        for m in moves
                    ),
                    adopted=(
                        p.record in effect if protocol else by_plan.get(p.record) == "adopted"
                    ),
                    tried=bool(p.answers) and ranked.get(p.answers[0]) != "",
                    continued=p.record in continued_here, unplayable=unplayed(p),
                )
                for p in plans.values()
            ],
            "change_sets": [
                ChangeSetInHand.model_validate(
                    {
                        "record": c.record, "diagnosis": _diagnosis_of(c, plans),
                        "plan": c.change_set.plan, "agent": c.change_set.agent,
                        "here": c.record in here, "trial": trial(c),
                        "adopted": c.record in adopted, "screen": screen(c),
                        "measured": c.record in readings,
                        "rule_adopts": readings[c.record].adopts
                        if c.record in readings else None,
                        # B169.13: under version 2, a screen that cannot be told from the
                        # start against itself asks for a trial first.
                        "ambiguous": c.record in here
                        and bool((seen := screen_of(runner, c.record)) and seen.ambiguous),
                    }
                )
                for c in change_sets.values()
            ],
        }
    )  # fmt: skip
    return _Hand(
        state=state, surveys=surveys, diagnoses=counted, plans=plans, change_sets=change_sets,
        results=tuple(results), history=tuple(history),
        screens={s.change_set: s for s in _of(mine, ScreenRan) if s.change_set},
        readings=readings,
    )  # fmt: skip


# --- What the lab agent is asked with (B159.90, B159.84) -----------------------------------------


def _move_line(number: int, move: Move) -> str:
    said = move.refused or move.error or move.text or move.reason
    how = " (refused)" if move.refused else " (made in your place)" if move.fallback else ""
    return f"learning loop {number}, move {move.number}, {move.tool}{how}: {said}"


def _record_lines(hand: _Hand) -> tuple[str, ...]:
    """The records in hand, each "<id>: <line>": every diagnosis with its counts and whether
    it may be tried, every plan, every change set with its trial, every result. Counts on the
    two partitions are all a line says of the held-out partition (B159.56)."""
    found: list[str] = []
    for item in hand.state.diagnoses:
        counted = hand.diagnoses[item.record]
        said = [
            f'diagnosis of {item.agent or "no agent"}: "{item.statement}"',
            f"lever {counted.diagnosis.lever}", counted.counts.text,
            "a candidate" if item.candidate
            else f"no candidate: {item.why_not or 'made on a configuration no longer in effect'}",
        ]  # fmt: skip
        if hand.state.evidence:
            # Design note 167 (B167.1): what the counts above are, so that they rank nothing.
            said.append(
                "these counts are of every recorded play, the lab's own replays included: "
                "they say how often the class was played, not how often it occurs; "
                "candidates are ranked by their failed learning tasks of the survey"
            )
        if item.counted_against:
            # Design note 171 (B171.1): its symptom against the source's passing cases.
            said.append(f"its symptom: {item.counted_against}")
        if item.reviewed:
            said.append(f"reviewed {item.reviewed.replace('_', ' ')}")
        if item.plan:
            said.append(f"plan {short(item.plan)}")
        found.append(f"{short(item.record)}: {'; '.join(said)}")
    for plan in hand.state.plans:
        recorded = hand.plans[plan.record].plan
        words = (
            "; ".join(f"{c.lever}: {c.change}" for c in recorded.changes) if plan.supported
            else f"not supported: {recorded.evidence}"
        )  # fmt: skip
        if recorded.recommendation:
            # Design note 171 (B171.2).
            words = "; ".join(w for w in (words, f"recommends: {recorded.recommendation}") if w)
        if recorded.needs:
            words += f"; needs {', '.join(recorded.needs)}"
        tail = "" if plan.current else "; made on a configuration no longer in effect"
        tail += "; its last change set was adopted" if plan.adopted else ""
        tail += "; its diagnosis is no candidate any more" if plan.tried else ""
        tail += f"; reviewed {plan.reviewed.replace('_', ' ')}" if plan.reviewed else ""
        # Design note 171 (B171.2, B171.4): why it has no change set to play.
        tail += f"; {plan.unplayable}" if plan.unplayable else ""
        residual = next((r for r in hand.state.residuals if r.plan == plan.record), None)
        if residual is not None:
            # Design note 167 (B167.14): whether the plan's symptom still occurs.
            tail += f"; on the current observations ({residual.reading}): {residual.text}"
        if hand.state.screen and plan.supported:
            # Design note 166, part 5 (B166.33): what the plan puts at risk.
            tail += f"; puts at risk: {_clipped(recorded.at_risk, 300) or 'nothing it names'}"
        found.append(
            f"{short(plan.record)}: plan for the diagnosis {short(plan.diagnosis)}: {words}{tail}"
        )
    for changed in hand.state.change_sets:
        recorded = hand.change_sets[changed.record].change_set
        said = [
            f"change set for {changed.agent} from the diagnosis {short(changed.diagnosis)}",
            f"on {', '.join(c.surface for c in recorded.changes)}",
            "written in this loop" if changed.here else "of an earlier loop",
        ]
        if hand.state.screen:
            # Design note 166, part 5 (B166.33): the change set's summary.
            said.append(f"summary: {_clipped(recorded.summary, 300) or 'none given'}")
        seen = hand.screens.get(changed.record)
        if seen is not None and seen.reading is not None:
            # Design note 166 (B166.1): the reading, and the points it broke or asks again at.
            said.append(f"its screen: {seen.reading.text}")
            said.extend(
                line
                for point, line in zip(
                    seen.reading.points, reading_lines(seen.reading), strict=True
                )
                if point.state in ("break", "asks_again")
            )
        if changed.trial:
            said.append(f"its trial {changed.trial.replace('_', ' ')} it")
        read = hand.readings.get(changed.record)
        if read is not None:
            # Design note 166 (B166.28): the reading in hand, its counts by task, no task named.
            said.append(f"its held-out reading: {read.text}")
        if changed.adopted:
            said.append("adopted")
        found.append(f"{short(changed.record)}: {'; '.join(said)}")
    for result in hand.results:
        verdict = result.result.verdict.replace("_", " ")
        found.append(
            f"{short(result.record)}: result of learning loop {result.loop}: {verdict}: "
            f"{result.result.text}"
        )
    # Design note 171 (B171.8): the tracked interventions the candidates' keys retrieve.
    found.extend(f"tracked for the diagnosis {line}" for line in hand.state.tracked)
    return tuple(found)


def _position(loop: _Loop, hand: _Hand) -> tuple[str, ...]:
    """Where the experiment is. Of the held-out tasks it says how many were measured on and
    how often at most, and names none (B159.84)."""
    runner, state = loop.runner, hand.state
    found = [
        f"experiment run {state.experiment_run} of {state.max_experiment_runs}",
        f"learning loop {state.loop} of {state.max_loops} in this experiment run",
        f"{state.moves_used} of {state.moves} moves used in this loop",
    ]
    until = _until(runner)
    if until:
        left = minutes_left(runner.clock(), deadline_of(until))
        found.append(f"{left:g} minutes to the deadline")
    used = sum(move_tokens(m.move) for m in _of(hand.history, MoveMade))
    budget = loop.spec.budget.tokens
    found.append(
        f"{used:,} tokens used by the experiment's moves"
        + (f"; a loop's budget is {budget:,} tokens" if budget else "")
    )
    uses: dict[tuple[str, str], int] = {}
    for replay in _of(hand.history, VisitsReplayed):
        if replay.purpose == "held_out":
            for target in replay.targets:
                key = (target.store, target.task)
                uses[key] = uses.get(key, 0) + 1
    found.append(
        f"{len(uses)} held-out tasks measured on so far, the most used {max(uses.values())} "
        "times" if uses else "no held-out task measured on so far"
    )  # fmt: skip
    if state.decides:
        harness = loop.spec.harness
        assert harness is not None
        # Design note 166 (B166.28, B166.33): what "verified" is, each adoption with its
        # state, and what the loop's agents hold: the pinned set's size and the visits of
        # the processes with the start's counts.
        found.append(VERIFIED_WORDS)
        found.extend(
            f"the adoption of learning loop {n} ({who.title()}) is in effect: {said}"
            if not said.startswith("reverted")
            else f"the adoption of learning loop {n} ({who.title()}) was {said}"
            for n, who, said in adoption_lines(hand.history)
        )
        found.extend(pinned_lines(loop, harness.agents))
        found.extend(reference_line(loop, agent) for agent in harness.agents)
        if state.after_check:
            newest = state.unchecked[-1] if state.unchecked else 0
            found.append(
                "control asks, after a check of the processes that read a visit broken: "
                f"{state.after_check}. Choose revert (the adoption of learning loop {newest}, "
                "the newest in effect, is withdrawn and the broken visits' journeys are "
                "played again without it) or keep (it stays in effect; no gain of the "
                "configuration is verified while the visit reads broken), with your reason"
            )
    if check_spec(loop) is not None:
        # Design note 162 (B162.11): what no check of the processes has covered, the signals
        # that fired, and what a check reverted. The check itself is control's (B162.4).
        ledger = check_ledger(hand.history)
        if ledger.open:
            found.append(
                "adoptions no check of the processes has covered yet (their gains are "
                f"provisional): learning loops {', '.join(str(n) for n in ledger.open)}; "
                "control plays the end check when this experiment run ends"
            )
        for played in _of(hand.history, CheckPlayed):
            named = ", ".join(s.name for s in played.signals if s.fired)
            called = f", called for by its signals ({named})" if named else ""
            reverted = (
                f"; reverted learning loops {', '.join(str(n) for n in played.reverted)}"
                if played.reverted else ""
            )  # fmt: skip
            found.append(
                f"a check of the processes in learning loop {played.loop} ({played.kind})"
                f"{called}: {played.text}{reverted}"
            )
    return tuple(found)


def _bank(history: Sequence[object]) -> tuple[str, ...]:
    """B159.98: the entries of the lab agent's bank this experiment wrote, oldest first."""
    return tuple(
        f"{m.entry.entry} v{m.entry.version}: {m.entry.content}"
        for m in _of(history, MemoryWritten)
        if m.entry.bank == "lab_agent"
    )


def _choose_ask(loop: _Loop, hand: _Hand, number: int, refused: str) -> ChooseAsk:
    moves = loop.moves()
    strategy = loop.strategy
    assert strategy is not None
    return ChooseAsk(
        loop=loop.number, experiment=loop.experiment, experiment_run=loop.experiment_run,
        move=number,
        chosen=sum(1 for m in moves if _chosen(m) or m.arguments.get("after_check")),
        goals=GOALS,
        strategy=strategy.lab, strategy_version=strategy.version,
        position=_position(loop, hand),
        moves=tuple(_move_line(n, m) for n, m in _run_moves(loop)),
        records=_record_lines(hand), legal=legal_moves(hand.state), state=hand.state,
        refused=refused,
        # Design note 166, part 5 (B166.31): the precedents of the agents the spec names.
        bank=(*_bank(hand.history), *_precedents(loop)),
    )  # fmt: skip


def _precedents(loop: _Loop) -> tuple[str, ...]:
    harness = loop.spec.harness
    assert harness is not None
    return precedent_lines(loop, harness.agents) if screens(loop.spec) else ()


# --- The loop ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _End:
    """Why a loop's moves are over, and whether its experiment run and the experiment end
    with it."""

    text: str
    run_ends: str = ""
    experiment_ends: str = ""
    not_admitted: str = ""


def _over(loop: _Loop) -> _End | None:
    """B159.81, B159.83: why the loop makes no further move; none while it goes on."""
    lab, moves = _lab(loop), loop.moves()
    refused = next(
        (m.error or m.fallback or "" for m in moves if not_admitted(m.error or m.fallback)), None
    )
    if refused is not None:
        return _End(f"An agent of the harness was {refused}.", not_admitted=refused)
    made = [m for m in moves if _made_move(m) and not m.arguments.get("after_check")]
    if decides(loop):
        # Design note 166, part 4: a `run_loop` measures; a decision ends the loop.
        if any(m.tool in ("adopt", "refuse") and m.record is not None for m in made):
            return _End("")
        undone = next((m for m in made if m.tool == "revert"), None)
        if undone is not None:
            return _End(f"The lab agent reverted an adoption: {undone.text or undone.reason}.")
    elif any(m.tool == "run_loop" and m.record is not None for m in made):
        return _End("")
    stop = next((m for m in made if m.tool == "stop"), None)
    if stop is not None:
        why = f"the lab agent stopped the experiment: {stop.text or stop.reason}"
        return _End(f"{why[:1].upper()}{why[1:]}.", run_ends=why, experiment_ends=why)
    ended = next((m for m in made if m.tool == "end_experiment_run"), None)
    if ended is not None:
        why = f"the lab agent ended the experiment run: {ended.text or ended.reason}"
        return _End(f"{why[:1].upper()}{why[1:]}.", run_ends=why)
    refusals = sum(1 for m in moves if m.provider_refused)
    if refusals >= PROVIDER_REFUSALS:
        # Design note 169 (B169.12), stack gate line 5: refusals of the lab runner's provider
        # end the experiment; none is retried and no other model answers in its place.
        why = f"{PROVIDER_REFUSED} {refusals} times in learning loop {loop.number}"
        return _End(f"{why[:1].upper()}{why[1:]}.", run_ends=why, experiment_ends=why)
    chosen = [m for m in moves if _chosen(m)]
    if len(chosen) >= REFUSALS and all(m.refused for m in chosen[-REFUSALS:]):
        return _End(f"{NO_LEGAL_MOVE[:1].upper()}{NO_LEGAL_MOVE[1:]}: {chosen[-1].refused}.")
    if counted_moves(chosen) >= lab.moves:
        return _End(
            f"The loop used its {lab.moves} moves without "
            f"{'a decision' if decides(loop) else 'a run_loop'}."
        )
    return None


def _control(loop: _Loop, **arguments: JsonValue) -> _Loop:
    """The loop as it makes a move of control's own: numbered, with no choice behind it."""
    return dataclasses.replace(
        loop, choice=Choice(number=len(loop.moves()) + 1, arguments=arguments)
    )


def _index_due(loop: _Loop) -> bool:
    """Control makes `index` after every move that played episodes."""
    moves = loop.moves()
    return bool(moves) and moves[-1].tool != "index" and moves[-1].episodes > 0


def run_lab_moves(loop: _Loop, previous: MemoryUpdated | None) -> None:
    """Steps 4 and 5: one learning loop whose moves the lab agent chooses, its end, the end
    of its experiment run where it is one, and the chain's stop where the experiment ends
    (B159.83). A loop run again resumes after the moves it recorded (B159.90)."""
    runner = loop.runner
    if not _recorded(runner, AgentLoopFinished):
        opened = _open(loop)
        if opened is None:
            lab = _lab(loop)
            _finish(loop, previous, None, None, "The experiment has had its experiment runs.")
            _stop_chain(
                loop, "max_experiment_runs",
                f"the experiment has had its {lab.max_experiment_runs} experiment runs",
            )  # fmt: skip
            return
        loop = opened
        while _over(loop) is None or _index_due(loop):
            if _index_due(loop):
                _index(_control(loop))
                continue
            revised = _recorded(runner, StrategyRevised)
            if revised and loop.strategy != revised[-1].strategy:
                # B159.97: in force from the experiment run it was revised in.
                loop = dataclasses.replace(loop, strategy=revised[-1].strategy)
            if _check_pending(loop):
                # Design note 169 (B169.25): a check that started before the run stopped is
                # played before any other move, the lab agent's choice of it standing.
                asked_check(
                    dataclasses.replace(
                        loop, choice=Choice(number=len(loop.moves()) + 1, reason=RESUMED_CHECK)
                    )
                )
                continue
            hand = _hand(loop)
            if not _continue(loop, hand):
                _choose(loop, hand)
        _close(loop, previous)
    _stops(loop)


# B169.25: the reason a check resumed first is recorded with.
RESUMED_CHECK: Final = (
    "the check the lab agent asked for started before the run stopped: played first on resume"
)


def _check_pending(loop: _Loop) -> bool:
    """B169.25: under version 2, whether the check the lab agent asked for in this loop
    started (`CheckStarted`) and recorded no result (`CheckPlayed`)."""
    harness = loop.spec.harness
    if harness is None or (harness.evidence or 1) < 2:
        return False
    started = any(c.kind == "asked" for c in _recorded(loop.runner, CheckStarted))
    played = any(c.kind == "asked" for c in _recorded(loop.runner, CheckPlayed))
    return started and not played


def _stops(loop: _Loop) -> None:
    """B159.83, B159.58: the chain's stop the loop's log calls for, recorded once after the
    loop's end: an agent that was not admitted, the lab agent's `stop`, or the end of the
    last experiment run the ceiling allows. The loops left over then end at once."""
    lab = _lab(loop)
    over = _over(loop)
    ended = _recorded(loop.runner, ExperimentRunEnded)
    if over is not None and over.not_admitted:
        _stop_chain(loop, "not_admitted", f"an agent of the harness was {over.not_admitted}")
    elif over is not None and over.experiment_ends:
        _stop_chain(loop, "stopped", over.experiment_ends)
    elif ended and ended[-1].experiment_run >= lab.max_experiment_runs:
        _stop_chain(
            loop, "max_experiment_runs",
            f"experiment run {ended[-1].experiment_run} of {lab.max_experiment_runs} has ended",
        )  # fmt: skip


# --- A choice, and its move ----------------------------------------------------------------------


def _failures(loop: _Loop) -> int:
    """B159.82: how often the lab agent failed in this experiment run."""
    return sum(1 for _, m in _run_moves(loop) if m.fallback is not None)


def _choose(loop: _Loop, hand: _Hand) -> None:
    """B159.90, B159.81, B159.82: the lab agent asked for the next move; the move checked,
    and made or recorded as refused; the next move of the fixed order made in its place when
    it returned none."""
    runner = loop.runner
    moves = loop.moves()
    number = len(moves) + 1
    chosen = [m for m in moves if _chosen(m)]
    before = chosen[-1] if chosen and chosen[-1].refused else None
    refused = f"{before.arguments.get('move', before.tool)}: {before.refused}" if before else ""
    began = runner.clock()
    answer: LabAnswer | None = None
    fallback: str | None = None
    if _failures(loop) >= LAB_FAILURES:
        fallback = (
            f"the lab agent failed {LAB_FAILURES} times in this experiment run and is not "
            "asked again in it"
        )
    else:
        answer = _agents(runner).choose(_choose_ask(loop, hand, number, refused))
        if answer.move is None:
            fallback = answer.error or "the lab agent returned no move"
    took = max(0.0, runner.clock() - began)
    spent = tokens_of(answer) if answer is not None else 0
    # B169.12: a refusal of the lab runner's provider, apart from any other failure.
    provider = fallback is not None and PROVIDER_REFUSED in fallback
    # B160.71: what the lab server refused in the run, kept on the move this choice records.
    proposals = answer.refused_proposals if answer is not None else ()
    if fallback is not None and not_admitted(fallback):
        # B159.58: as the meter's stop does: nothing is made in its place.
        _made(
            dataclasses.replace(
                loop,
                choice=Choice(
                    number=number, seconds=took, tokens=spent, fallback=fallback,
                    refused_proposals=proposals,
                ),
            ),
            "stop", runner.clock(), "the lab agent was not admitted", seconds=0.0,
            error=fallback, skipped=True,
        )  # fmt: skip
        return
    if fallback is not None or answer is None or answer.move is None:
        tool, arguments = fixed_next(hand.state)
        reason = f"the next move of the fixed order, made in the lab agent's place: {fallback}"
    else:
        problem = move_problem(answer.move, answer.arguments, hand.state)
        if problem is not None:
            known = answer.move in LAB_MOVES
            _made(
                dataclasses.replace(
                    loop,
                    choice=Choice(
                        number=number, reason=answer.reason or "no reason given",
                        arguments=(
                            dict(answer.arguments) if known
                            else {"move": answer.move, **answer.arguments}
                        ),
                        seconds=took, tokens=spent, refused=problem,
                        refused_proposals=proposals,
                    ),
                ),
                cast(MoveTool, answer.move) if known else UNKNOWN, runner.clock(),
                seconds=0.0, skipped=True,
            )  # fmt: skip
            return
        tool = cast(MoveTool, answer.move)
        arguments = move_arguments(answer.move, answer.arguments, hand.state)
        reason = answer.reason or "no reason given"
    made = dataclasses.replace(
        loop,
        choice=Choice(
            number=number, reason=reason, arguments=arguments, seconds=took, tokens=spent,
            fallback=fallback, refused_proposals=proposals, provider_refused=provider,
        ),
    )  # fmt: skip
    _make(made, hand, tool, arguments)


def _text(arguments: Mapping[str, JsonValue], name: str) -> str:
    found = arguments.get(name)
    return found if isinstance(found, str) else ""


def _whole(arguments: Mapping[str, JsonValue], name: str, default: int) -> int:
    found = arguments.get(name)
    return found if isinstance(found, int) else default


def _make(loop: _Loop, hand: _Hand, tool: MoveTool, arguments: Mapping[str, JsonValue]) -> None:
    """B159.91: a checked move, made by step 3's function for it with the lab agent's
    arguments."""
    runner = loop.runner
    began = runner.clock()
    if tool == "observe":
        if not hand.state.surveyed:
            # The first `observe` of an experiment is step 3's survey.
            _observe(loop)
        else:
            _observe_again(loop, hand, arguments)
    elif tool == "diagnose":
        asked = _text(arguments, "question") or DIAGNOSE_QUESTION
        ask_diagnostic(loop, began, _text(arguments, "scope") or ORGANISATION, asked, "")
    elif tool == "review":
        _review(loop, hand, _text(arguments, "record"))
    elif tool == "plan":
        named = cast(list[str], arguments["diagnoses"])[0]
        chosen = _class_of(loop, hand, named)
        if chosen is None:
            _unmade(loop, tool, f"the diagnosis {short(named)} can no longer be tried")
        else:
            planned_for(loop, chosen)
    elif tool == "implement":
        _implement(loop, hand, arguments)
    elif tool == "screen":
        _screen(loop, hand, arguments)
    elif tool == "trial":
        _trial(loop, hand, arguments)
    elif tool == "run_loop":
        _measure(loop, hand, _text(arguments, "change_set"), arguments)
    elif tool in ("adopt", "refuse"):
        _decide(loop, hand, tool, arguments)
    elif tool == "revert":
        revert(loop, hand.state.adoptions[-1], _reason(loop, arguments))
    elif tool == "check":
        asked_check(loop)
    elif tool == "continue_plan":
        loops = _whole(arguments, "loops", 1)
        _made(
            loop, tool, began, record=_text(arguments, "plan"), seconds=0.0,
            text=(
                f"the plan {short(_text(arguments, 'plan'))} is taken up again on what the "
                "last loop adopted: its implement, screen, trial and run_loop are yours to ask"
                if evidence_enabled(loop)
                else f"this loop and the {loops - 1} after it make implement and run_loop on "
                f"the plan {short(_text(arguments, 'plan'))} without an ask, while each adopts"
            ),
        )  # fmt: skip
    elif tool == "revise_strategy":
        _revise(loop, _text(arguments, "text"))
    else:
        # end_experiment_run, stop: the loop's end reads the move.
        _made(loop, tool, began, seconds=0.0, text=_text(arguments, "reason"))


def _unmade(loop: _Loop, tool: MoveTool, why: str) -> Move:
    """A legal move that came to nothing, recorded with why."""
    return _made(loop, tool, loop.runner.clock(), seconds=0.0, error=why)


def _class_of(loop: _Loop, hand: _Hand, diagnosis: str, *, again: bool = False) -> _Class | None:
    """The class of a diagnosis in this loop: the one the loop named for it, else named now
    (`ClassNamed`), the loop's class from here on. With `again` (B159.94) a diagnosis that
    was tried is read as a candidate once more. None when it cannot be tried."""
    runner, number = loop.runner, loop.number
    counted = hand.diagnoses.get(diagnosis)
    if counted is None:
        return None
    named = [c for c in _recorded(runner, ClassNamed) if c.loop == number]
    if named and named[-1].diagnosis == diagnosis:
        return _Class(named[-1], counted, hand.surveys[named[-1].failure_class.agent])
    candidates, _ = _candidates(loop, hand.surveys, mine=True, of=(counted,) if again else None)
    top = next((c for c in candidates if c.counted.record == diagnosis), None)
    return name_class(loop, hand.surveys, top) if top is not None else None


def _observe_again(loop: _Loop, hand: _Hand, arguments: Mapping[str, JsonValue]) -> None:
    """B159.91: a later `observe`: the named agents' surveyed tasks of the learning partition
    played again on the configuration in effect, `plays` times. B159.133: every agent's
    every play is in flight at once. Their outcomes are the record's: the index adds them and
    the diagnostic agent reads them."""
    runner = loop.runner
    began = runner.clock()
    executor = _scenarios(runner)
    agents = cast(list[str], arguments.get("agents") or [])
    plays = _whole(arguments, "plays", 1)
    tasks: dict[str, tuple[str, ...]] = {}
    for agent in agents:
        parts = executor.partitions(agent, loop.plan.stores[agent])
        tasks[agent] = tuple(t for t in hand.surveys[agent].tasks if parts.get(t) != "held_out")
    works = [(agent, play) for agent in agents for play in range(1, plays + 1)]

    def one(work: tuple[str, int]) -> tuple[VisitRecord, ...]:
        agent, play = work
        return tuple(
            executor.survey_visits(
                loop.start.config, agent, loop.plan.stores[agent], tasks[agent],
                f"observe-{loop.number}-m{loop.move}-p{play}-{agent}",
            )
        )  # fmt: skip

    with ThreadPoolExecutor(max_workers=len(works) or 1) as pool:
        surveys = list(pool.map(one, works))
    said: list[str] = []
    for agent in agents:
        mine = [v for (who, _), visits in zip(works, surveys, strict=True) if who == agent
                for v in visits]  # fmt: skip
        said.append(f"{agent.title()} passed {passes(mine)} of {len(tasks[agent]) * plays} plays")
    seen = [v for visits in surveys for v in visits]
    if evidence_enabled(loop):
        # Design note 167 (B167.23): each agent's plays as a batch of its own, on the
        # configuration they were played on.
        for agent in agents:
            mine = [v for (who, _), visits in zip(works, surveys, strict=True) if who == agent
                    for v in visits]  # fmt: skip
            runner.append(observation_of(loop, agent, plays, mine))
    _made(
        loop, "observe", began, episodes=len(seen), tokens=_visit_tokens(seen),
        text="; ".join(said),
    )  # fmt: skip


def _review(loop: _Loop, hand: _Hand, record: str) -> None:
    """B159.92: the diagnostic agent's review of a diagnosis or a plan, asked in a run of its
    own with the record's content, and recorded (`ReviewRecorded`)."""
    runner = loop.runner
    began = runner.clock()
    counted = hand.diagnoses.get(record)
    content = cast(
        dict[str, JsonValue],
        counted.diagnosis.model_dump(mode="json") if counted is not None
        else hand.plans[record].plan.model_dump(mode="json"),
    )  # fmt: skip
    others = tuple(
        f"{other}: {found.diagnosis.failure_class}"
        for other, found in hand.diagnoses.items()
        if other != record
    )
    answer = _agents(runner).review(
        ReviewQuery(
            loop=loop.number, experiment=loop.experiment, move=loop.move, record=record,
            kind="diagnosis" if counted is not None else "plan", content=content, others=others,
            strategy=loop.part("diagnostic"),
        )
    )  # fmt: skip
    if answer.verdict is None:
        _made(
            loop, "review", began, tokens=tokens_of(answer),
            error=answer.error or "the diagnostic agent returned no review",
        )  # fmt: skip
        return
    review = Review(
        of=record, kind="diagnosis" if counted is not None else "plan", verdict=answer.verdict,
        duplicate_of=named_record(answer.duplicate_of, hand.diagnoses), reasons=answer.reasons,
    )  # fmt: skip
    recorded = ReviewRecorded(
        record=record_id(review), loop=loop.number, experiment=loop.experiment,
        experiment_run=loop.experiment_run, review=review, answers=(record,),
    )  # fmt: skip
    runner.append(recorded)
    said = review.verdict.replace("_", " ")
    if review.duplicate_of:
        said += f" of {short(review.duplicate_of)}"
    _made(
        loop, "review", began, record=recorded.record, tokens=tokens_of(answer),
        text=f"{short(record)} is {said}: {review.reasons}",
    )  # fmt: skip


def _implement(loop: _Loop, hand: _Hand, arguments: Mapping[str, JsonValue]) -> None:
    """B159.91, B159.93: a change set for a plan, or from a diagnosis directly, starting from
    the lines of the adopted change set `like` names (this experiment's record of it)."""
    plan = hand.plans.get(_text(arguments, "plan"))
    diagnosis = plan.answers[0] if plan is not None else _text(arguments, "diagnosis")
    # Design note 167 (B167.7): a plan continued in this loop is implemented on the lab
    # agent's ask, its diagnosis read as a candidate once more.
    taken_up = plan is not None and any(
        p.record == plan.record and p.continued for p in hand.state.plans
    )
    chosen = _class_of(loop, hand, diagnosis, again=bool(arguments.get("continued")) or taken_up)
    if chosen is None:
        _unmade(loop, "implement", f"the diagnosis {short(diagnosis)} can no longer be tried")
        return
    precedent = hand.change_sets.get(_text(arguments, "like"))
    like = change_lines(precedent.change_set.changes) if precedent is not None else ()
    changed_for(loop, chosen, plan, like)


def _trial(loop: _Loop, hand: _Hand, arguments: Mapping[str, JsonValue]) -> None:
    """B159.91: step 3's trial of a change set, its plays the lab agent's within the spec's,
    its tasks the plan's within the spec's."""
    harness = loop.spec.harness
    assert harness is not None
    changed = hand.change_sets[_text(arguments, "change_set")]
    chosen = _class_of(loop, hand, _diagnosis_of(changed, hand.plans))
    if chosen is None:
        _unmade(loop, "trial", "the change set's diagnosis can no longer be tried")
        return
    plan = hand.plans.get(changed.change_set.plan or "")
    tasks = within(plan.plan.trial_tasks if plan is not None else None, harness.trial.tasks)
    plays = within(_whole(arguments, "plays", harness.trial.plays), harness.trial.plays)
    tried_for(loop, chosen, changed, tasks, plays)


def _screen(loop: _Loop, hand: _Hand, arguments: Mapping[str, JsonValue]) -> None:
    """Design note 166 (B166.6): the screen of a change set at recorded decisions, its sizes
    the lab agent's within the note's ceilings. It refuses nothing: the reading is in the
    move's text and in the change set's line of the next ask."""
    harness = loop.spec.harness
    assert harness is not None
    assert harness.screen is not None
    changed = hand.change_sets[_text(arguments, "change_set")]
    chosen = _class_of(loop, hand, _diagnosis_of(changed, hand.plans))
    if chosen is None:
        _unmade(loop, "screen", "the change set's diagnosis can no longer be tried")
        return
    screened_for(
        loop, chosen, changed, _whole(arguments, "asks", harness.screen.asks),
        _whole(arguments, "guard", harness.screen.guard),
    )  # fmt: skip


def _reason(loop: _Loop, arguments: Mapping[str, JsonValue]) -> str:
    """A deciding move's reason: the argument, else the reason the move was chosen with."""
    choice = loop.choice
    return _text(arguments, "reason") or (choice.reason if choice is not None else "")


def _decide(loop: _Loop, hand: _Hand, tool: MoveTool, arguments: Mapping[str, JsonValue]) -> None:
    """Design note 166 (B166.19, B166.20, B166.27): `adopt` or `refuse` of a change set: the
    lab agent's, or control's rule's where the move was made in the lab agent's place."""
    changed = hand.change_sets[_text(arguments, "change_set")]
    chosen = _class_of(loop, hand, _diagnosis_of(changed, hand.plans))
    if chosen is None:
        _unmade(loop, tool, "the change set's diagnosis can no longer be tried")
        return
    choice = loop.choice
    by = "rule" if choice is not None and choice.fallback else "lab_agent"
    trial = _trial_of(loop, changed)
    decide(
        loop, chosen, changed, "adopt" if tool == "adopt" else "refuse",
        _reason(loop, arguments), by, trial,
    )  # fmt: skip
    if tool == "refuse" and trial is None and _audit_due(loop, changed):
        audited_for(loop, chosen, changed)


def _audit_due(loop: _Loop, changed: ChangeSetRecorded) -> bool:
    """Design note 169, part 7 (B169.27): under version 2, whether a change set refused with
    no trial is audited: its screen fixed nothing or broke a guard point, no loop of this
    experiment run audited one yet, and the draw from the experiment and the change set
    selects it."""
    harness = loop.spec.harness
    if harness is None or (harness.evidence or 1) < 2:
        return False
    seen = screen_of(loop.runner, changed.record)
    if seen is None or seen.reading is None or screen_refusal(seen.reading) is None:
        return False
    audits = [
        r for _, payloads in _run_loops(loop) for r in _of(payloads, VisitsReplayed)
        if r.purpose == "audit"
    ]  # fmt: skip
    return not audits and audit_drawn(loop.experiment, changed.record)


def _measure(
    loop: _Loop, hand: _Hand, record: str, arguments: Mapping[str, JsonValue] | None = None
) -> None:
    """B159.91: step 3's `run_loop` on a change set: the pinned set, the held-out pairs, the
    gate, and on an adoption the run after it and its check. Records the loop's result.
    Design note 166 (B166.18): where the lab agent decides it measures at the sizes asked
    and records no result."""
    changed = hand.change_sets[record]
    chosen = _class_of(
        loop, hand, _diagnosis_of(changed, hand.plans),
        again=bool(loop.choice is not None and loop.choice.arguments.get("continued")),
    )  # fmt: skip
    if chosen is None:
        _unmade(loop, "run_loop", "the change set's diagnosis can no longer be tried")
        return
    if decides(loop):
        given = arguments or {}
        measure(
            loop, chosen, changed, _whole(given, "tasks", hand.state.held_out_tasks),
            _whole(given, "replays", 1),
        )  # fmt: skip
        return
    plan = hand.plans.get(changed.change_set.plan or "")
    _run_loop(loop, chosen, plan, changed, _trial_of(loop, changed))


def _write(loop: _Loop, entry: str, content: str, about: Mapping[str, JsonValue]) -> str:
    """An entry of control's own written to the lab agent's bank through the `memory` server,
    once, and recorded as the server acknowledged it (`MemoryWritten`). What it says of the
    write, for a move's text."""
    runner = loop.runner
    held = [
        m for m in _recorded(runner, MemoryWritten)
        if m.entry.bank == "lab_agent" and m.entry.entry == entry and m.entry.about == about
    ]  # fmt: skip
    if held:
        return f"lab_agent/{entry} v{held[-1].entry.version}"
    found = _agents(runner).remember(
        RememberAsk(loop=loop.number, entry=entry, content=content[:ENTRY_CHARS], about=about)
    )
    if found.entry is None:
        runner.progress(
            f"learning loop {loop.number}: {entry} was not written to the lab agent's bank: "
            f"{found.error}"
        )
        return f"not written to the lab agent's bank: {found.error}"
    runner.append(MemoryWritten(loop=loop.number, entry=found.entry))
    return f"lab_agent/{entry} v{found.entry.version}"


def _revise(loop: _Loop, text: str) -> None:
    """B159.97: the strategy's next version recorded (`StrategyRevised`) and written to the
    lab agent's bank under `strategy`; in force from this experiment run."""
    runner = loop.runner
    began = runner.clock()
    strategy = loop.strategy
    assert strategy is not None
    mine = [
        s for s in _recorded(runner, StrategyRevised) if s.experiment_run == loop.experiment_run
    ]
    revised = mine[-1].strategy if mine else strategy_of(text, strategy.version + 1)
    if not mine:
        runner.append(
            StrategyRevised(
                loop=loop.number, experiment=loop.experiment,
                experiment_run=loop.experiment_run, strategy=revised,
            )
        )  # fmt: skip
    wrote = _write(
        loop, STRATEGY_ENTRY, revised.text,
        {"experiment": loop.experiment, "experiment_run": loop.experiment_run,
         "version": revised.version},
    )  # fmt: skip
    _made(
        loop, "revise_strategy", began, seconds=0.0,
        text=f"strategy v{revised.version}, in force from experiment run "
        f"{loop.experiment_run}; {wrote}",
    )  # fmt: skip


# --- continue_plan (B159.94) ---------------------------------------------------------------------


def _continued(loop: _Loop, hand: _Hand) -> str | None:
    """The plan this loop continues without an ask: the one the experiment run's latest
    `continue_plan` named, while the loop is among the loops it set and every loop since it
    adopted."""
    found = [(n, m) for n, m in _run_moves(loop) if m.tool == "continue_plan" and _made_move(m)]
    if not found:
        return None
    since, move = found[-1]
    loops = _whole(move.arguments, "loops", 1)
    if not since <= loop.number < since + loops:
        return None
    verdicts = {r.loop: r.result.verdict for r in hand.results}
    if any(verdicts.get(n) != "adopted" for n in range(since, loop.number)):
        return None
    return _text(move.arguments, "plan") or None


def _continue(loop: _Loop, hand: _Hand) -> bool:
    """B159.94: a loop of a continued plan makes `implement` on the plan and `run_loop` on its
    change set, on what the last loop adopted, with no ask. Whether it made one of them: when
    the change set was not written, the continuation is over and the lab agent is asked."""
    if evidence_enabled(loop):
        # Design note 167 (B167.7): a continued plan plays nothing without an ask.
        return False
    plan = _continued(loop, hand)
    if plan is None or plan not in hand.plans:
        return False
    after: list[Move] = []
    for move in loop.moves():
        after = [] if move.tool == "continue_plan" else [*after, move]
    mine = [m for m in after if m.arguments.get("continued")]
    implemented = next((m for m in mine if m.tool == "implement"), None)
    reason = f"continue_plan: the plan {short(plan)}, on what the last loop adopted"
    if implemented is None:
        made = dataclasses.replace(
            loop,
            choice=Choice(
                number=len(loop.moves()) + 1, reason=reason,
                arguments={"plan": plan, "continued": True},
            ),
        )  # fmt: skip
        _implement(made, hand, {"plan": plan, "continued": True})
        return True
    if implemented.record is None or implemented.record not in hand.change_sets:
        return False
    if any(m.tool == "run_loop" for m in mine):
        return False
    made = dataclasses.replace(
        loop,
        choice=Choice(
            number=len(loop.moves()) + 1, reason=reason,
            arguments={"change_set": implemented.record, "continued": True},
        ),
    )  # fmt: skip
    _measure(made, hand, implemented.record)
    return True


# --- The loop's end, and the experiment run's (B159.83, B159.95, B159.98) ------------------------


def _dead_end(loop: _Loop, hand: _Hand) -> tuple[_Class, ResultRecorded] | None:
    """A loop that ends without a `run_loop` records what its class came to, so that the
    diagnosis counts as tried: its plan's "not supported", a change set its trial did not
    favour, or a change set refused at its checks. None when the loop named no class or
    left it unfinished."""
    runner, number = loop.runner, loop.number
    named = [c for c in _recorded(runner, ClassNamed) if c.loop == number]
    if not named or named[-1].diagnosis is None:
        return None
    diagnosis = named[-1].diagnosis
    chosen = _class_of(loop, hand, diagnosis)
    if chosen is None:
        return None
    plan = next(
        (p for p in reversed(_recorded(runner, PlanRecorded)) if p.answers == (diagnosis,)), None
    )
    verdict: ResultVerdict
    if plan is not None and not plan.plan.supported:
        return chosen, _record_result(
            loop, chosen, "not_supported",
            f"not supported by the data: {plan.plan.evidence}", plan=plan.record,
        )  # fmt: skip
    mine = [
        c for c in _recorded(runner, ChangeSetRecorded)
        if c.loop == number and _diagnosis_of(c, hand.plans) == diagnosis
    ]  # fmt: skip
    trials = [(c, _trial_of(loop, c)) for c in mine]
    if mine and all(t is not None for _, t in trials):
        changed, trial = trials[-1]
        assert trial is not None
        favoured, said = trial_verdict(_flat(trial.changed), _flat(trial.unchanged))
        if favoured:
            return None
        return chosen, _record_result(
            loop, chosen, "refused_at_trial", said, plan=changed.change_set.plan,
            change_set=changed.record, more=_arms("trial", trial),
        )  # fmt: skip
    if mine:
        return None
    failed = next(
        (
            m for m in reversed(loop.moves())
            if m.tool == "implement" and _made_move(m) and m.record is None
        ),
        None,
    )  # fmt: skip
    if failed is None:
        return None
    verdict = "nothing_proposed" if failed.error else "refused_at_checks"
    return chosen, _record_result(
        loop, chosen, verdict, failed.error or failed.text,
        plan=plan.record if plan is not None else None,
    )  # fmt: skip


def _close(loop: _Loop, previous: MemoryUpdated | None) -> None:
    """The loop's end: its result (a `run_loop`'s, or a dead end's), the tracker's ask for
    it, the end of its experiment run where it is one, and `AgentLoopFinished`."""
    runner, lab = loop.runner, _lab(loop)
    over = _over(loop)
    assert over is not None
    hand = _hand(loop)
    result = next((r for r in _recorded(runner, ResultRecorded) if r.loop == loop.number), None)
    chosen: _Class | None = None
    if result is None and not over.not_admitted and hand.readings:
        # Design note 166 (B166.27): a loop that ends on a measured change set with no
        # decision is decided by control's rule, on the same reading.
        record = list(hand.readings)[-1]
        changed = hand.change_sets[record]
        measured = _class_of(loop, hand, _diagnosis_of(changed, hand.plans))
        if measured is not None:
            result = decide(
                _control(loop), measured, changed,
                "adopt" if hand.readings[record].adopts else "refuse", "", "rule",
                _trial_of(loop, changed),
            )  # fmt: skip
            hand = _hand(loop)
    if result is not None:
        chosen = _class_of(loop, hand, result.result.diagnosis, again=True)
    elif not over.not_admitted:
        found = _dead_end(loop, hand)
        if found is not None:
            chosen, result = found
    if chosen is not None and result is not None and not over.not_admitted:
        tracked = any(m.tool == "track" and m.record == result.record for m in loop.moves())
        if not tracked:
            _track(_control(loop), chosen, result)
    if screens(loop.spec) and not over.not_admitted:
        # Design note 166, part 5 (B166.34): control's own entry for the result, which leads
        # with its state, once the tracker was asked.
        write_precedents(loop)
    last = runner.seed == runner.spec.seeds[-1]
    ends = (
        over.run_ends
        or (f"an agent of the harness was {over.not_admitted}" if over.not_admitted else "")
        or (
            f"its learning loops are used: {hand.state.loop} of {lab.max_loops}"
            if hand.state.loop >= lab.max_loops else ""
        )
        or ("the experiment's last learning loop ended" if last else "")
    )  # fmt: skip
    if ends:
        _end_run(loop, ends, tracker=not over.not_admitted)
    if screens(loop.spec) and not over.not_admitted:
        # Design note 166, part 5 (B166.34): control's own entry for each result, which
        # leads with its state, after the tracker was asked and the checks were played.
        write_precedents(loop)
    _finish(loop, previous, chosen, result, over.text)


def run_recommendations(
    loop: _Loop, loops: Sequence[tuple[int, Sequence[object]]]
) -> tuple[str, ...]:
    """Design note 171 (B171.2, B171.4): the experiment run's tooling diagnoses,
    recommendations and capability requests, in words."""
    payloads = [p for _, found in loops for p in found]
    diagnoses = [d.diagnosis for d in _of(payloads, DiagnosisRecorded)]
    by_record = {d.record: d.diagnosis for d in _of(_history(loop), DiagnosisRecorded)}
    plans: list[tuple[str, ImprovementPlan]] = []
    for p in _of(payloads, PlanRecorded):
        found = by_record.get(p.answers[0]) if p.answers else None
        if found is not None and found.agent:
            plans.append((found.agent, p.plan))
    executor = _agents(loop.runner)
    tools = {
        agent: executor.agent_tools(agent, loop.plan.stores[agent])
        for agent, _ in plans if agent in loop.plan.stores
    }  # fmt: skip
    return recommendations(diagnoses, plans, tools)


def _end_run(loop: _Loop, reason: str, *, tracker: bool) -> None:
    """B159.95, B159.98, B159.99: the experiment run's end, recorded once with its figures
    (`ExperimentRunEnded`); its entry written to the lab agent's bank by control, which
    computed the figures; and the tracker asked for what the experiment run showed."""
    runner = loop.runner
    strategy = loop.strategy
    assert strategy is not None
    number = loop.experiment_run
    ended = next(
        (e for e in _recorded(runner, ExperimentRunEnded) if e.experiment_run == number), None
    )

    # Design note 162 (B162.13 to B162.16): the end check before the experiment run's end is
    # recorded, so its end holds the checked gain and the check's time.
    def after(played: CheckPlayed) -> Move:
        return _ask_after(loop, played)

    asks = after if decides(loop) and tracker else None
    checks = end_check(loop, asks) if ended is None or check_spec(loop) is not None else ()
    track_reverted(loop, checks)
    # Design note 170 (B170.19): the registered confirmation of the configuration in effect,
    # after the end check and before the experiment run's end and report are recorded.
    confirmed = confirm(loop, checks) if ended is None else None
    loops = _run_loops(loop)
    moves = [(n, m.move) for n, payloads in loops for m in _of(payloads, MoveMade)]
    if ended is None:
        # B159.107, B159.109: the hours are the experiment run's loops' working time by
        # their clocks, each read up to its run's last event.
        logs = _run_logs(loop)
        rate = rate_of(logs, reasons=screens(loop.spec))
        # Design note 166 (B166.29): every decision of the experiment run, and those where
        # the lab agent and the rule differed.
        decisions, differed = (
            decision_lines(
                [p for _, payloads in loops for p in payloads],
                check_ledger(_history(loop)),
            )
            if screens(loop.spec) else ((), ())
        )  # fmt: skip
        report: tuple[str, ...] = ()
        harness = loop.spec.harness
        if harness is not None and (harness.evidence or 1) >= 2:
            # Design note 169, part 5: the experiment run's report, its calls left to the CLI,
            # which reads the record's.
            report = report_lines(
                evidence_report(
                    loop.experiment, [(log[0].run if log else "", log) for log in logs], None
                ),
                f"not read here: habitat experiment {loop.experiment} --report reconciles "
                "the record's model calls",
            )
            # Design note 171 (B171.2, B171.4): what the experiment run leaves for the
            # platform.
            left = run_recommendations(loop, loops)
            if left:
                report = (*report, "Left for the platform:", *(f"  {line}" for line in left))
        rates: dict[int, list[float]] = {}
        for earlier in _of(_history(loop), ExperimentRunEnded):
            rates.setdefault(earlier.strategy, []).append(earlier.per_hour)
        rates.setdefault(strategy.version, []).append(rate.per_hour)
        ended = ExperimentRunEnded(
            loop=loop.number, experiment=loop.experiment, experiment_run=number, reason=reason,
            strategy=strategy.version, loops=len(loops), gain_points=rate.gain_points,
            hours=rate.hours, tokens=rate.tokens, per_hour=rate.per_hour, rate=rate.text,
            strategies=strategy_comparison(rates).text,
            provisional_points=rate.provisional_points,
            provisional_why=rate.provisional_why, decisions=decisions, differed=differed,
            report=report,
            reverted=tuple(
                sorted(
                    {
                        *(n for c in checks for n in c.reverted),
                        *(
                            n for _, payloads in loops for c in _of(payloads, CheckPlayed)
                            if c.kind == "revert" for n in c.reverted
                        ),
                    }
                )
            ),
            check=(
                checks[-1].text if checks
                else "no end check: no adoption was left uncovered"
                if check_spec(loop) is not None else ""
            ),
        )  # fmt: skip
        runner.append(ended)
        runner.progress(
            f"learning loop {loop.number}: experiment run {number} ends ({reason}): {ended.rate}"
        )
    listed = "; ".join(
        f"loop {n} {m.tool}{' (refused)' if m.refused else ''} "
        f"{m.seconds + (m.chosen_seconds or 0):g}s {move_tokens(m)}t"
        for n, m in moves
    )
    _write(
        loop, f"experiment-run-{loop.experiment}-{number}"[:120],
        f"Experiment run {number} of {loop.experiment} on strategy v{ended.strategy}, ended "
        f"because {ended.reason}. {ended.loops} learning loops; verified gain "
        f"{ended.gain_points:g} points on held-out cases in {ended.hours:g} hours "
        f"({ended.per_hour:g} points an hour); {ended.tokens:,} tokens."
        + (f" The check of the processes: {ended.check}." if ended.check else "")
        + (
            f" Reverted by it: learning loops {', '.join(str(n) for n in ended.reverted)}."
            if ended.reverted else ""
        )
        + (
            f" Provisional and not counted: {ended.provisional_points:g} points "
            f"({'; '.join(ended.provisional_why)})."
            if ended.provisional_why else ""
        )
        + (f" The registered confirmation: {confirmed.reading.text}." if confirmed else "")
        + (f" Decisions: {' | '.join(ended.decisions)}." if ended.decisions else "")
        + (
            f" Where the lab agent and the rule differed: {' | '.join(ended.differed)}."
            if ended.differed else ""
        )
        + f" Moves, in order: {listed}.",
        {"experiment": loop.experiment, "experiment_run": number, "strategy": ended.strategy},
    )  # fmt: skip
    asked = any(
        m.tool == "track" and m.arguments.get("experiment_run") == number for m in loop.moves()
    )
    if tracker and not asked:
        _track_run(loop, ended, [m for _, m in moves])


def _ask_after(loop: _Loop, played: CheckPlayed) -> Move:
    """Design note 166 (B166.23, B166.24): control's ask after a check that read a visit
    broken: the lab agent chooses `revert` or `keep` with a reason, in a state where no
    other move is legal. One ask: an answer that is no such move, or none, leaves it to note
    162's rule, and a `revert` is recorded as made in the lab agent's place. The move
    recorded is the answer; control acts on it."""
    runner = loop.runner
    hand = _hand(loop)
    state = hand.state.model_copy(update={"after_check": played.text, "unchecked": played.covers})
    hand = dataclasses.replace(hand, state=state)
    number = len(loop.moves()) + 1
    began = runner.clock()
    answer: LabAnswer | None = None
    fallback: str | None = None
    if _failures(loop) >= LAB_FAILURES:
        fallback = (
            f"the lab agent failed {LAB_FAILURES} times in this experiment run and is not "
            "asked again in it"
        )
    else:
        answer = _agents(runner).choose(_choose_ask(loop, hand, number, ""))
        if answer.move is None:
            fallback = answer.error or "the lab agent returned no move"
        else:
            problem = move_problem(answer.move, answer.arguments, state)
            if problem is not None:
                fallback = f"the lab agent chose {answer.move}: {problem}"
    tool: MoveTool = "revert"
    if fallback is None and answer is not None and answer.move == "keep":
        tool = "keep"
    reason = (
        f"{RULE_REVERTS}, in the lab agent's place: {fallback}" if fallback is not None
        else (answer.reason if answer is not None else "") or "no reason given"
    )  # fmt: skip
    made = dataclasses.replace(
        loop,
        choice=Choice(
            number=number, reason=reason, arguments={"after_check": True},
            seconds=max(0.0, runner.clock() - began),
            tokens=tokens_of(answer) if answer is not None else 0, fallback=fallback,
            refused_proposals=answer.refused_proposals if answer is not None else (),
        ),
    )  # fmt: skip
    newest = played.covers[-1]
    return _made(
        made, tool, runner.clock(), seconds=0.0,
        text=(
            f"after the check ({played.text}): the adoption of learning loop {newest} is "
            + ("withdrawn" if tool == "revert" else "kept in effect")
        ),
    )  # fmt: skip


def _track_run(loop: _Loop, ended: ExperimentRunEnded, moves: Sequence[Move]) -> None:
    """B159.98: the tracker agent asked once for what the experiment run showed, in words,
    for the lab agent's bank. The figures are control's; the ask names no agent and no
    diagnosis, and its result is the experiment run's last, or says there was none."""
    runner = loop.runner
    made = _control(loop, experiment_run=ended.experiment_run)
    began = runner.clock()
    results = [r for _, payloads in _run_loops(loop) for r in _of(payloads, ResultRecorded)]
    result = (
        results[-1].result if results
        else LoopResult(
            diagnosis="", verdict="nothing_proposed",
            text=f"experiment run {ended.experiment_run} reached no result: {ended.reason}",
        )
    )  # fmt: skip
    figures: dict[str, JsonValue] = {
        "experiment_run_ended": cast(
            dict[str, JsonValue], ended.model_dump(mode="json", exclude={"type"})
        ),
        "moves": [f"{m.tool}: {m.refused or m.error or m.text or m.reason}" for m in moves],
        "results": [
            f"learning loop {r.loop}: {r.result.verdict}: {r.result.text}" for r in results
        ],
    }
    answer = _agents(runner).track_loop(
        TrackQuery(
            loop=loop.number, experiment=loop.experiment, agent="", store="", record=None,
            diagnosis=None, result=result, figures=figures,
            experiment_run=ended.experiment_run, move=made.move, strategy=loop.part("tracker"),
        )
    )  # fmt: skip
    for entry in answer.entries:
        runner.append(MemoryWritten(loop=loop.number, entry=entry))
    wrote = (
        f"{len(answer.entries)} entries written: "
        + ", ".join(f"{e.bank}/{e.entry} v{e.version}" for e in answer.entries)
        if answer.entries
        else "nothing remembered"
    )
    _made(
        made, "track", began, "what the experiment run showed, for the lab agent's bank",
        tokens=tokens_of(answer), error=answer.error, text=wrote,
    )  # fmt: skip


__all__ = ["run_lab_moves"]
