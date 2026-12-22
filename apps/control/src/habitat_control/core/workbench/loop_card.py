"""A card for each learning loop of the harness (design note 168). Pure.

The card is the loop as a person reads it: the candidates, the diagnosis, the plan, the change
set, the screen, the held-out reading and the decision, every move, and how the configuration
in effect at the loop's end stands against the one at the loop before's end, compared only on
cases both were played on. The pages and the CLI print the same card (`card_lines`).

No held-out task or case is named on a card: held-out work is counted (B168.1, B167.2).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from habitat_core.dataset import LEAST_HELD_OUT
from habitat_core.events import (
    ChangeSetRecorded,
    CheckPlayed,
    DiagnosisRecorded,
    PlanRecorded,
    ResultRecorded,
    VisitsReplayed,
)
from habitat_core.evidence_rows import agent_digest
from habitat_core.lab_types import LabConfig, VisitRecord
from habitat_core.scenarios import to_person

from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.reading import HarnessFact, LoopFact
from habitat_control.core.workbench.types import (
    CardArm,
    CardCandidate,
    CardChangeSet,
    CardComparison,
    CardCount,
    CardDecision,
    CardDiagnosis,
    CardHeldOut,
    CardMove,
    CardPerformance,
    CardPlan,
    CardPoint,
    CardProtocol,
    CardPurpose,
    CardScreen,
    CardSurface,
    LoopCardView,
    LoopChange,
    LoopRow,
    What,
)
from habitat_control.core.workbench.words import humanised

# A change set's surface in a page's words, and what it changes (B168.6).
SURFACE_WORDS: Mapping[str, str] = {
    "playbook": "playbook",
    "resolve": "instructions",
    "triage": "instructions",
    "settings": "settings",
    "code": "code",
    "curriculum": "curriculum",
}
SURFACE_WHAT: Mapping[str, What] = {
    "playbook": "playbook",
    "resolve": "instructions",
    "triage": "instructions",
    "settings": "tools",
    "code": "tools",
}
LEVER_WORDS: Mapping[str, str] = {
    "model": "the model",
    "context": "the context",
    "harness": "the harness",
    "environment": "the environment",
    "process": "the process",
    "tooling": "a tooling recommendation",
}
VERDICT_WORDS: Mapping[str, str] = {
    "adopted": "Adopted",
    "refused": "Refused",
    "reverted": "Reverted",
    "refused_at_trial": "Refused at the trial",
    "refused_at_screen": "Refused at the screen",
    "refused_at_checks": "Refused at control's checks",
    "not_supported": "Not supported",
    "nothing_proposed": "Nothing proposed",
    "not_admitted": "Not admitted",
}
KIND_WORDS: Mapping[str, str] = {
    "transfer": "a hand-over to a person",
    "wrong_write": "a wrong write",
    "missing_write": "a missing write",
    "decisive_write": "a write it made right",
    "kept": "a turn it kept right",
    "tool_error": "a tool error",
    "communication": "a reply",
}
PURPOSE_LABELS: Mapping[CardPurpose, str] = {
    "pinned": "pinned set",
    "trial": "learning cases of the trial",
    "held_out": "held-out tasks",
}
UNCHANGED = "Unchanged: nothing adopted."
REVERTED = "Unchanged: the adoption was reverted."
NOT_COMPARED = "Not compared: the two configurations were played on different cases."
OLD_RANKING = (
    "The record does not say how the other candidates ranked: the loop was recorded before "
    "its choice was."
)


@dataclass(frozen=True)
class Earlier:
    """A loop before this one in the experiment: its number, its run and its facts."""

    number: int
    run: str
    loop: LoopFact


def _kind(kind: str) -> str:
    return KIND_WORDS.get(kind, humanised(kind).lower())


def _the(department: str) -> str:
    return f"the {department}" if department else "its department"


def harness_changes(loop: LoopFact, name: str) -> tuple[LoopChange, ...] | None:
    """B168.6: a harness loop's change from its decided change set's surfaces, in a page's
    words; none for a loop that is not the harness's or holds no change set."""
    found = _decided(loop.harness)
    if found is None:
        return None
    surfaces = [c.surface for c in found.change_set.changes]
    whats: list[What] = [SURFACE_WHAT[s] for s in surfaces if s in SURFACE_WHAT]
    what: What = whats[0] if whats else "instructions"
    phrases: list[str] = []
    for surface in surfaces:
        phrase = {
            "playbook": "a new playbook",
            "resolve": "new instructions",
            "triage": "new instructions",
            "settings": "a change to the tools",
            "code": "a change to the tools",
        }.get(surface, f"a change to the {SURFACE_WORDS.get(surface, surface)}")
        if phrase not in phrases:
            phrases.append(phrase)
    sentence = " and ".join(phrases)
    result = _result(loop.harness)
    adopted = result is not None and result.result.verdict == "adopted"
    reverted = result is not None and result.result.verdict == "reverted"
    return (
        LoopChange(
            step=0,
            what=what,
            sentence=f"{sentence[0].upper()}{sentence[1:]} for {name}",
            outcome="withdrawn" if reverted else "adopted" if adopted else "not_adopted",
        ),
    )


def _result(harness: HarnessFact) -> ResultRecorded | None:
    return harness.results[-1] if harness.results else None


def _decided(harness: HarnessFact) -> ChangeSetRecorded | None:
    """The change set the loop's result names, else its last."""
    result = _result(harness)
    named = result.result.change_set if result is not None else None
    return next(
        (c for c in harness.change_sets if c.record == named),
        harness.change_sets[-1] if harness.change_sets else None,
    )


def _pool(loop: LoopFact, earlier: Sequence[Earlier]) -> tuple[DiagnosisRecorded, ...]:
    """The diagnoses the loop could choose from: those of its experiment run, recorded in it
    or in a loop before it, each record once."""
    run = loop.harness.experiment_run or 1
    seen: dict[str, DiagnosisRecorded] = {}
    for found in (*(e.loop.harness.diagnoses for e in earlier), loop.harness.diagnoses):
        for d in found:
            if (d.experiment_run or 1) == run or d.experiment_run == 0:
                seen.setdefault(d.record, d)
    return tuple(seen.values())


def _candidates(
    loop: LoopFact, earlier: Sequence[Earlier], names: Mapping[str, str]
) -> tuple[tuple[CardCandidate, ...], str | None]:
    """B168.8: the recorded choice, else the choice derived from the diagnoses' counts."""
    harness = loop.harness
    pool = {d.record: d for d in _pool(loop, earlier)}

    def agent(record: str) -> str:
        found = pool.get(record)
        if found is None:
            return ""
        return found.diagnosis.agent or found.diagnosis.department or ""

    ranked = harness.ranked
    if ranked is not None:
        found = [
            CardCandidate(
                statement=c.statement, agent=c.agent, agent_name=names.get(c.agent, c.agent),
                chosen=c.record == ranked.chosen, rank=c.rank, failed=c.failed,
                held_out=c.held_out,
            )
            for c in ranked.candidates
        ]  # fmt: skip
        if ranked.chosen is not None and all(c.record != ranked.chosen for c in ranked.candidates):
            chosen = pool.get(ranked.chosen)
            if chosen is not None:
                found.insert(0, _chosen_of(chosen, names))
        found += [
            CardCandidate(
                statement=left.statement, agent=agent(left.record),
                agent_name=names.get(agent(left.record), agent(left.record)), left_out=left.why,
                held_out=_held_of(pool.get(left.record)),
            )
            for left in ranked.left_out
        ]  # fmt: skip
        return tuple(found), None
    chosen_record = harness.named.diagnosis if harness.named is not None else None
    tried = {
        e.loop.harness.named.diagnosis: e.number
        for e in earlier
        if e.loop.harness.named is not None and e.loop.harness.named.diagnosis is not None
    }
    found: list[CardCandidate] = []
    others = False
    for record, d in pool.items():
        held = d.counts.held_out if d.counts is not None else None
        who = agent(record)
        base = CardCandidate(
            statement=d.diagnosis.failure_class, agent=who, agent_name=names.get(who, who),
            held_out=held,
        )  # fmt: skip
        if record == chosen_record:
            found.insert(0, base.model_copy(update={"chosen": True}))
        elif record in tried:
            found.append(
                base.model_copy(update={"left_out": f"tried in learning loop {tried[record]}"})
            )
        elif held is not None and held < LEAST_HELD_OUT:
            found.append(base.model_copy(update={"left_out": f"selects {held} held-out cases"}))
        else:
            others = True
            found.append(base)
    return tuple(found), OLD_RANKING if others else None


def _held_of(found: DiagnosisRecorded | None) -> int | None:
    return found.counts.held_out if found is not None and found.counts is not None else None


def _chosen_of(d: DiagnosisRecorded, names: Mapping[str, str]) -> CardCandidate:
    who = d.diagnosis.agent or ""
    return CardCandidate(
        statement=d.diagnosis.failure_class, agent=who, agent_name=names.get(who, who),
        chosen=True, held_out=d.counts.held_out if d.counts is not None else None,
    )  # fmt: skip


def _diagnosis(
    loop: LoopFact, earlier: Sequence[Earlier], names: Mapping[str, str]
) -> CardDiagnosis | None:
    """B168.9: the chosen diagnosis, its class's learning tasks failed on the agent's survey,
    and its held-out cases, a number."""
    named = loop.harness.named
    if named is None:
        return None
    pool = {d.record: d for d in _pool(loop, earlier)}
    found = pool.get(named.diagnosis or "")
    klass = named.failure_class
    surveys = [
        s
        for e in (*(x.loop for x in earlier), loop)
        for s in e.harness.surveys
        if s.agent == klass.agent
    ]
    survey = {v.task: v for v in surveys[-1].visits} if surveys else {}
    failed = sum(1 for t in klass.learning if t in survey and survey[t].outcome != "pass")
    diagnosis = found.diagnosis if found is not None else None
    recorded = found.counts.learning if found is not None and found.counts else None
    differ = (
        f"the survey holds {len(klass.learning)} of the class's learning tasks; the "
        f"diagnosis's query selected {recorded} learning cases across the record, the lab's "
        "plays included"
        if recorded is not None and recorded != len(klass.learning)
        else None
    )
    return CardDiagnosis(
        statement=klass.statement,
        agent_name=names.get(klass.agent, klass.agent),
        cause=diagnosis.cause if diagnosis is not None else "",
        refuted_by=diagnosis.refuted_by if diagnosis is not None else "",
        lever=LEVER_WORDS.get(diagnosis.lever, diagnosis.lever) if diagnosis is not None else "",
        learning=len(klass.learning),
        learning_failed=failed,
        held_out=found.counts.held_out if found is not None and found.counts else 0,
        recorded_learning=recorded, counts_differ=differ,
    )  # fmt: skip


def _plan(loop: LoopFact) -> PlanRecorded | None:
    harness = loop.harness
    chosen = harness.named.diagnosis if harness.named is not None else None
    return next(
        (p for p in reversed(harness.plans) if chosen in p.plan.diagnoses),
        harness.plans[-1] if harness.plans else None,
    )


def _no_plan(loop: LoopFact, plan: PlanRecorded | None) -> str | None:
    """B168.4: why the loop holds no plan to read."""
    if plan is not None:
        if plan.plan.supported:
            return None
        return f"The performance agent found the diagnosis not supported: {plan.plan.evidence}"
    ranked = loop.harness.ranked
    finding = loop.finished.finding if loop.finished is not None else ""
    if loop.harness.named is None:
        if ranked is not None and ranked.left_out and not ranked.candidates:
            why = "; ".join(f'"{x.statement}": {x.why}' for x in ranked.left_out)
            return f"No diagnosis could be tried: {why}."
        if "No diagnosis can be tried" in finding:
            return "No diagnosis could be tried: " + finding.split(": ", 1)[-1]
        return "No diagnosis was chosen." + (f" {finding}" if finding else "")
    return "No plan was recorded." + (f" {finding}" if finding else "")


def _screen(loop: LoopFact, plan: PlanRecorded | None, declared: Declared) -> CardScreen | None:
    """B168.12: the decided change set's screen, point by point."""
    decided = _decided(loop.harness)
    screens = [
        s for s in loop.harness.screens
        if decided is None or s.change_set == decided.record
    ]  # fmt: skip
    found = screens[-1] if screens else None
    if found is None or found.reading is None:
        return None
    reading = found.reading
    store = loop.store or ""
    points = tuple(
        CardPoint(
            kind=_kind(p.kind),
            tool=(declared.title(store, p.tool) or p.tool) if p.tool else None,
            guard=p.guard,
            state=humanised(p.state).lower(),
            before=f"{p.start_right} of {p.start_asks}",
            after=f"{p.right} of {p.asks}",
        )
        for p in reading.points
    )
    words = (
        f"{reading.fixes} of {reading.failure_points} failure points fixed, {reading.breaks} of "
        f"{reading.guard_points} guard points broken"
    )
    if reading.asks_again:
        words += f", {reading.asks_again} asks again"
    if reading.not_readable:
        words += f", {reading.not_readable} guard candidates not readable"
    return CardScreen(
        fixes=reading.fixes, failure_points=reading.failure_points, breaks=reading.breaks,
        guard_points=reading.guard_points, asks_again=reading.asks_again,
        not_readable=reading.not_readable, points=points,
        risk=plan.plan.at_risk if plan is not None else "", words=words + ".",
    )  # fmt: skip


def _count(found: object) -> CardCount | None:
    passed = getattr(found, "passed", None)
    played = getattr(found, "played", None)
    if not isinstance(passed, int) or not isinstance(played, int):
        return None
    return CardCount(passed=passed, played=played)


def _held_out(loop: LoopFact, plan: PlanRecorded | None) -> CardHeldOut | None:
    """B168.13, B168.1: the held-out reading, counts only."""
    result = _result(loop.harness)
    if result is None or result.result.held_with is None:
        return None
    r = result.result
    tasks = sum(x for x in (r.tasks_won, r.tasks_lost, r.tasks_tied) if x is not None) or max(
        (len(v.targets) for v in loop.harness.replays if v.purpose == "held_out"), default=0
    )
    changed, unchanged = _count(r.held_with), _count(r.held_without)
    words = f"{tasks} held-out tasks"
    if r.tasks_won is not None:
        words += f": {r.tasks_won} won, {r.tasks_lost or 0} lost, {r.tasks_tied or 0} tied"
    if changed is not None and unchanged is not None:
        words += (
            f"; {changed.passed} of {changed.played} plays passed with the change, "
            f"{unchanged.passed} of {unchanged.played} without"
        )
    return CardHeldOut(
        tasks=tasks, won=r.tasks_won, lost=r.tasks_lost, tied=r.tasks_tied, p=r.p,
        changed=changed, unchanged=unchanged, pinned_changed=_count(r.pinned_with),
        pinned_unchanged=_count(r.pinned_without), handed_changed=r.handed_with,
        handed_unchanged=r.handed_without,
        signals=tuple(s.read or s.name for s in r.signals if s.fired), looks=r.looks,
        predicts=plan.plan.predicts if plan is not None else "", words=words + ".",
    )  # fmt: skip


def _decision(loop: LoopFact) -> CardDecision | None:
    result = _result(loop.harness)
    if result is None:
        return None
    r = result.result
    by = {"lab_agent": "the lab agent", "rule": "control's rule"}.get(r.decided_by or "")
    verdict = VERDICT_WORDS.get(r.verdict, humanised(r.verdict))
    words = f"{verdict} by {by}" if by else verdict
    if r.reason:
        words += f": {r.reason}"
    return CardDecision(
        verdict=verdict, decided_by=by, reason=r.reason, rule=r.rule, words=words.rstrip(".") + "."
    )


def _moves(harness: HarnessFact) -> tuple[CardMove, ...]:
    return tuple(
        CardMove(
            number=m.number, tool=m.tool, reason=m.reason, seconds=round(m.seconds, 1),
            tokens=m.tokens, choosing=m.chosen_tokens, refused=m.refused, error=m.error,
        )
        for m in harness.moves
    )  # fmt: skip


def _arm(visits: Sequence[VisitRecord]) -> CardArm:
    return CardArm(
        right=sum(1 for v in visits if v.outcome == "pass"),
        wrong=sum(1 for v in visits if v.outcome in ("fail", "tamper") and not to_person(v)),
        not_verified=sum(1 for v in visits if v.outcome == "ungradable"),
        to_person=sum(1 for v in visits if v.outcome != "pass" and to_person(v)),
    )


def _comparisons(
    replays: Sequence[VisitsReplayed], candidate: LabConfig | None
) -> tuple[CardComparison, ...]:
    """B168.15, B168.2: each purpose's targets both configurations were played on."""
    found: list[CardComparison] = []
    for purpose in ("pinned", "trial", "held_out"):
        mine = [
            r for r in replays
            if r.purpose == purpose and (candidate is None or r.candidate == candidate)
        ]  # fmt: skip
        before: list[VisitRecord] = []
        after: list[VisitRecord] = []
        cases = 0
        for record in mine:
            for changed, unchanged in zip(record.changed, record.unchanged, strict=False):
                if changed and unchanged:
                    cases += 1
                    after.extend(changed)
                    before.extend(unchanged)
        if mine:
            label = PURPOSE_LABELS[purpose]
            found.append(
                CardComparison(
                    purpose=purpose, label=label, cases=cases, before=_arm(before),
                    after=_arm(after),
                )
            )  # fmt: skip
    return tuple(found)


def _tokens(harness: HarnessFact) -> tuple[int, int]:
    return (
        sum(m.tokens for m in harness.moves),
        sum(m.chosen_tokens or 0 for m in harness.moves),
    )


def _minutes(harness: HarnessFact) -> float | None:
    clock = harness.clock
    return round(clock.loop_seconds / 60, 1) if clock is not None else None


def _performance(
    loop: LoopFact,
    number: int,
    earlier: Sequence[Earlier],
    baseline_run: str | None,
    checks: Sequence[CheckPlayed],
    running: bool,
) -> CardPerformance:
    harness = loop.harness
    result = _result(harness)
    before = earlier[-1] if earlier else None
    against = "the baseline condition" if before is None else f"learning loop {before.number}"
    against_run = baseline_run if before is None else before.run
    tokens, choosing = _tokens(harness)
    minutes = _minutes(harness)
    held = [e for e in earlier if e.loop.harness.held]
    previous = held[-1].loop.harness if held else None
    base = CardPerformance(
        against=against, against_run=against_run, state="unchanged", words=UNCHANGED,
        minutes=minutes, tokens=tokens, choosing=choosing,
        previous_minutes=_minutes(previous) if previous is not None else None,
        previous_tokens=_tokens(previous)[0] if previous is not None else None,
        total_minutes=round(
            sum(_minutes(e.loop.harness) or 0 for e in held) + (minutes or 0), 1
        ),
        total_tokens=sum(_tokens(e.loop.harness)[0] for e in held) + tokens,
    )  # fmt: skip
    if result is None and loop.finished is None and running:
        return base.model_copy(update={"state": "running", "words": "Still running."})
    adopted = result is not None and result.result.verdict in ("adopted", "reverted")
    if not adopted:
        return base
    assert result is not None
    reverted = result.result.verdict == "reverted" or any(number in c.reverted for c in checks)
    if reverted:
        return base.model_copy(update={"state": "reverted", "words": REVERTED})
    decided = _decided(harness)
    comparisons = _comparisons(harness.replays, decided.candidate if decided else None)
    shared = [c for c in comparisons if c.cases]
    r = result.result
    checked = any(number in c.checked for c in checks)
    if r.rule_adopts is False:
        gain_words = (
            f"provisional: {r.rule.removeprefix('by the rule: ') or 'not at the threshold'}"
        )
    elif not checked:
        gain_words = "provisional: no check yet"
    else:
        gain_words = "verified"
    gain: Literal["verified", "provisional"] = (
        "verified" if gain_words == "verified" else "provisional"
    )
    if not shared:
        return base.model_copy(
            update={
                "state": "not_compared", "words": NOT_COMPARED, "gain": gain,
                "gain_points": r.gain_points, "gain_words": gain_words,
            }
        )  # fmt: skip
    said = ", ".join(f"{c.label} {c.cases}" for c in shared)
    return base.model_copy(
        update={
            "state": "compared", "words": f"Compared on the same cases: {said}.",
            "comparisons": tuple(shared), "gain": gain, "gain_points": r.gain_points,
            "gain_words": gain_words,
        }
    )  # fmt: skip


def _adopted(loop: LoopFact) -> bool:
    result = _result(loop.harness)
    return result is not None and result.result.verdict == "adopted"


def _in_effect(loop: LoopFact) -> LabConfig | None:
    """The configuration in effect at the loop's end: the decided change set's when it was
    adopted and kept, else its start's."""
    result = _result(loop.harness)
    decided = _decided(loop.harness)
    if result is not None and result.result.verdict == "adopted" and decided is not None:
        return decided.candidate
    return loop.start.config if loop.start is not None else None


# B169.32: what the card says of a log that holds no mark of the evidence protocol.
NO_PROTOCOL: Final = "The experiment's log holds no mark of the evidence protocol."


def _protocol(
    loop: LoopFact, earlier: Sequence[Earlier], version: int | None
) -> CardProtocol | None:
    """B168.16: under the protocol, the residual reading and the stale observations."""
    if version is None:
        return None
    agent = loop.agent or ""
    config = _in_effect(loop)
    in_effect = [e for e in earlier if _adopted(e.loop)]
    adopted_here = _adopted(loop)
    batches = [o for e in (*(x.loop for x in earlier), loop) for o in e.harness.observations]
    stale = 0
    if config is not None and agent:
        now = agent_digest(config, agent)
        stale = sum(1 for o in batches if o.agent == agent and agent_digest(o.config, agent) != now)
    if not in_effect and not adopted_here:
        residual = "No plan is in effect, so there is no residual to read."
    else:
        residual = "A plan is in effect: control reads its residual when continue_plan is asked."
    words = residual + (
        f" {stale} observation batch{'es' if stale != 1 else ''} of a configuration no longer "
        "in effect."
        if stale
        else " No observation is stale."
    )
    return CardProtocol(version=version, residual=residual, stale=stale, words=words)


def loop_card(
    loop: LoopFact,
    *,
    number: int,
    names: Mapping[str, str],
    departments: Mapping[str, str],
    earlier: Sequence[Earlier],
    baseline_run: str | None,
    checks: Sequence[CheckPlayed],
    declared: Declared,
    protocol: int | None,
    running: bool,
) -> LoopCardView | None:
    """Design note 168: the card of a loop of the harness; none for any other loop (B168.7)."""
    harness = loop.harness
    if not harness.held:
        return None
    agent = loop.agent or ""
    name = names.get(agent, agent)
    department = departments.get(loop.store or "", loop.store or "")
    plan = _plan(loop)
    no_plan = _no_plan(loop, plan)
    decided = _decided(harness)
    decision = _decision(loop)
    held = _held_out(loop, plan)
    candidates, note = _candidates(loop, earlier, names)
    lead = f"Learning loop {number}: {name}, {_the(department)}."
    if decision is not None:
        lead += f" {decision.verdict}"
        if decision.decided_by:
            lead += f" by {decision.decided_by}"
        lead += f": {held.words.rstrip('.')}." if held is not None else "."
    elif no_plan is not None:
        lead += f" {no_plan.split(':')[0].rstrip('.')}."
    return LoopCardView(
        headline=lead,
        performance=_performance(loop, number, earlier, baseline_run, checks, running),
        candidates=candidates,
        candidates_note=note,
        diagnosis=_diagnosis(loop, earlier, names),
        plan=(
            CardPlan(
                predicts=plan.plan.predicts,
                at_risk=plan.plan.at_risk,
                changes=tuple(
                    f"{LEVER_WORDS.get(c.lever, c.lever)}: {c.change}" for c in plan.plan.changes
                ),
            )
            if plan is not None and plan.plan.supported
            else None
        ),
        no_plan=no_plan,
        change_set=(
            CardChangeSet(
                summary=decided.change_set.summary,
                surfaces=tuple(
                    CardSurface(surface=SURFACE_WORDS.get(c.surface, c.surface), lines=c.lines)
                    for c in decided.change_set.changes
                ),
            )
            if decided is not None
            else None
        ),
        screen=_screen(loop, plan, declared),
        held_out=held,
        decision=decision,
        moves=_moves(harness),
        protocol=_protocol(loop, earlier, protocol),
        no_protocol=NO_PROTOCOL if protocol is None else None,
    )


def _thousands(tokens: int) -> str:
    return f"{tokens / 1_000_000:.2f}M" if tokens >= 1_000_000 else f"{tokens:,}"


def card_lines(row: LoopRow) -> tuple[str, ...]:
    """B168.18: a loop's card as the CLI prints it, from the same card the pages read."""
    card = row.card
    if card is None:
        return (f"Learning loop {row.loop}: no card (not a loop of the harness).",)
    p = card.performance
    lines = [card.headline, f"  Against {p.against}: {p.words}"]
    if p.against_run:
        lines[-1] += f" (run {p.against_run})"
    for c in p.comparisons:
        lines.append(
            f"    {c.label}, {c.cases} cases: before {c.before.right} right, {c.before.wrong} "
            f"wrong, {c.before.not_verified} not verified, {c.before.to_person} to a person; "
            f"after {c.after.right}, {c.after.wrong}, {c.after.not_verified}, {c.after.to_person}"
        )
    if p.gain_words:
        lines.append(f"    Gain {p.gain_points or 0:g} points, {p.gain_words}")
    time = f"{p.minutes:g} min" if p.minutes is not None else "minutes not recorded"
    lines.append(
        f"  Took {time} and {_thousands(p.tokens)} tokens (choosing {_thousands(p.choosing)})"
        + (
            f", against {p.previous_minutes:g} min and {_thousands(p.previous_tokens or 0)}"
            if p.previous_minutes is not None
            else ""
        )
        + f"; {p.total_minutes:g} min and {_thousands(p.total_tokens)} since the baseline condition"
    )
    lines.append("  Candidates:")
    for c in card.candidates:
        mark = (
            "chosen"
            if c.chosen
            else f"rank {c.rank}"
            if c.rank
            else "left out"
            if c.left_out
            else "candidate"
        )
        tail = f": {c.left_out}" if c.left_out else ""
        lines.append(f"    [{mark}] {c.agent_name}: {c.statement}{tail}")
    if card.candidates_note:
        lines.append(f"    {card.candidates_note}")
    if card.diagnosis is not None:
        d = card.diagnosis
        lines += [
            f"  Diagnosis: {d.statement}",
            f"    Cause: {d.cause}",
            f"    Refuted by: {d.refuted_by}",
            f"    On the survey: {d.learning_failed} of {d.learning} learning tasks failed; "
            f"{d.held_out} held-out cases",
        ]
        if d.recorded_learning is not None:
            lines.append(
                f"    Across the record: {d.recorded_learning} learning cases"
                + (f" ({d.counts_differ})" if d.counts_differ else "")
            )
    if card.plan is not None:
        lines += [
            f"  Plan predicts: {card.plan.predicts}",
            f"    Puts at risk: {card.plan.at_risk}",
        ]
        lines += [f"    Change at {c}" for c in card.plan.changes]
    elif card.no_plan:
        lines.append(f"  No plan: {card.no_plan}")
    if card.change_set is not None:
        lines.append(f"  Change set: {card.change_set.summary}")
        for s in card.change_set.surfaces:
            lines.append(f"    {s.surface}:")
            lines += [f"      {line}" for line in s.lines]
    if card.screen is not None:
        lines.append(f"  Screen: {card.screen.words}")
        for pt in card.screen.points:
            role = "guard" if pt.guard else "failure"
            lines.append(
                f"    {role} point, {pt.kind}{f' at {pt.tool}' if pt.tool else ''}: {pt.state}, "
                f"{pt.before} before, {pt.after} with the change"
            )
        if card.screen.risk:
            lines.append(f"    The plan's risk, not checked by name: {card.screen.risk}")
    if card.held_out is not None:
        lines.append(f"  Held out: {card.held_out.words}")
        if card.held_out.predicts:
            lines.append(f"    Predicted: {card.held_out.predicts}")
    if card.decision is not None:
        lines.append(f"  Decision: {card.decision.words}")
        if card.decision.rule:
            lines.append(f"    The rule's line: {card.decision.rule}")
    lines.append("  Moves:")
    for m in card.moves:
        said = f"refused: {m.refused}" if m.refused else m.reason
        lines.append(f"    {m.number}. {m.tool} ({m.seconds:g} s, {_thousands(m.tokens)}): {said}")
    if card.protocol is not None:
        lines.append(f"  Under the protocol: {card.protocol.words}")
    elif card.no_protocol:
        lines.append(f"  {card.no_protocol}")
    return tuple(lines)
