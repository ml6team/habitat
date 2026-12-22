"""Design note 169, parts 5 and 7: what an experiment covered, what it cost and what may be
claimed. Pure: the shell gives the experiment's logs, the record's model calls of its runs and
the held-out replays of the experiments before it.

- **Coverage by risk**, a change set at a time (B169.16). The risks of its agent are the write
  tools its source cases show and two endings, a required handoff and a valid denial. A risk
  is covered when a guard point at it held in the change set's screen; every other risk is
  named, and nothing is called preserved.
- **Tokens reconciled** (B169.23). Every model call of the experiment's runs is assigned to
  exactly one of a move (by its work name), the lab agent's choosing, a check of the
  processes, or no move, named by its work. Per move the tokens the move recorded are given
  beside its calls' tokens by role.
- **The kind of each claim** (B169.24): verified, exploratory with why, or no evidence.
- **The screen's own record** (B169.28): its precision, the useful changes it missed, the harm
  it missed with the minutes to the reading that showed it, and the tokens it avoided net of
  its own.

The report reads the four records' counts too (B169.33, `evidence_lines`) and never names a
held-out task.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Final, Literal

from habitat_core.broker import is_handoff
from habitat_core.change_screen import DENIAL_RISK, HANDOFF_RISK, risk_tools, screen_refusal
from habitat_core.confirmation import accounted, claim_state
from habitat_core.domain import Value
from habitat_core.events import (
    ChangeSetRecorded,
    CheckPlayed,
    ClassNamed,
    ConfirmationRead,
    ConfirmationRegistered,
    Envelope,
    ExperimentRunEnded,
    ExperimentRunStarted,
    MoveMade,
    ObservationRecorded,
    ResultRecorded,
    ScreenRan,
    SurveyRecorded,
    VisitsReplayed,
)
from habitat_core.evidence import reduce_evidence
from habitat_core.evidence_report import Coverage as RiskCoverage
from habitat_core.evidence_report import Reconciliation as Totals
from habitat_core.evidence_report import claim
from habitat_core.evidence_report import coverage as risk_coverage
from habitat_core.evidence_rows import (
    experiment_rows,
    observation_rows,
    register_of,
    survey_rows,
)
from habitat_core.harness_loop import check_ledger, gain_state, trial_verdict
from habitat_core.lab_types import VisitRecord
from pydantic import Field

# A run's log as the report reads it: the run's name and its envelopes in order.
RunLog = tuple[str, Sequence[Envelope]]

# --- The record's model calls ---------------------------------------------------------------


class ModelCall(Value):
    """One model call of the record (`record.model_calls`) without its payload: its run, its
    piece of work, its role and its tokens, and when it ended (nanoseconds since the epoch)."""

    run: str
    work: str
    role: str = ""
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    ended_ns: int | None = None

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


Role = Literal["agent", "customer", "judge", "harness"]
ROLES: Final[tuple[Role, ...]] = ("agent", "customer", "judge", "harness")


def role_of(role: str) -> Role:
    """Whose call it is: the agent under test, the simulated customer, a judge, or the
    harness's own agents and learners."""
    if role.startswith("agent."):
        return "agent"
    if role.startswith("customer."):
        return "customer"
    if role.startswith("judge") or ".judge" in role:
        return "judge"
    return "harness"


# --- Coverage by risk (B169.16) -------------------------------------------------------------


class Coverage(Value):
    """One change set's coverage by risk: note 167's rule (`habitat_core.evidence_report`)
    read for the change set's agent."""

    loop: int
    agent: str
    change_set: str
    found: RiskCoverage

    @property
    def covered(self) -> tuple[str, ...]:
        return self.found.covered

    @property
    def not_covered(self) -> tuple[str, ...]:
        return self.found.missing

    @property
    def words(self) -> str:
        return f"learning loop {self.loop}, {self.agent.title()}'s change set: {self.found.text}"


def _change_set_agents(payloads: Iterable[object]) -> dict[str, str]:
    return {p.record: p.change_set.agent for p in payloads if isinstance(p, ChangeSetRecorded)}


def coverage(payloads: Sequence[object]) -> tuple[Coverage, ...]:
    """B169.16: per change set screened, its agent's risks and which a held guard point
    covered. The risks are what the screens recorded (`risks`, under version 2), else the
    write tools the screens' points name, over every screen of the agent's change sets; and
    the two endings."""
    agents = _change_set_agents(payloads)
    screens = [
        p for p in payloads
        if isinstance(p, ScreenRan) and p.change_set and p.reading is not None
    ]  # fmt: skip
    risks: dict[str, set[str]] = {}
    for screen in screens:
        agent = agents.get(screen.change_set or "", "")
        named = screen.risks or risk_tools((*screen.points, *screen.start_points))
        risks.setdefault(agent, set()).update(named)
    found: list[Coverage] = []
    for screen in screens:
        assert screen.reading is not None
        assert screen.change_set is not None
        agent = agents.get(screen.change_set, "")
        held = {
            p.tool for p in screen.reading.points
            if p.guard and p.state == "holds" and p.tool is not None
        }  # fmt: skip
        tools = sorted(risks.get(agent, set()) | {t for t in held if not is_handoff(t)})
        guards = dict.fromkeys(held, 1)
        if any(is_handoff(t) for t in held):
            guards[HANDOFF_RISK] = 1
        # No guard point reads a denial yet: the ending is named until one does.
        found.append(
            Coverage(
                loop=screen.loop or 0, agent=agent, change_set=screen.change_set,
                found=risk_coverage([*tools, HANDOFF_RISK, DENIAL_RISK], guards),
            )
        )  # fmt: skip
    return tuple(found)


# --- Tokens reconciled (B169.23) ------------------------------------------------------------

CHOOSING: Final = "the choosing"
CHECK: Final = "a check"
NO_MOVE: Final = "no move"
# The harness's agents, whose work names the move they answered (`<agent>-<loop>-m<move>`).
AGENT_WORKS: Final[Mapping[str, str]] = {
    "diagnose": "diagnose", "plan": "plan", "implement": "implement", "track": "track",
    "review": "review",
}  # fmt: skip
# The episodes' work names, by prefix, and the move whose plays they are; an audit is no move.
EPISODE_WORKS: Final[tuple[tuple[str, str | None], ...]] = (
    ("survey", "observe"), ("observe", "observe"), ("screen", "screen"), ("trial", "trial"),
    ("held-out", "run_loop"), ("pinned", "run_loop"), ("audit", None),
)  # fmt: skip
_MOVE_NUMBER = re.compile(r"-m(\d+)(?:-a\d+)?$")


class MoveCalls(Value):
    """One move's tool in one loop: the tokens its moves recorded and its calls' by role."""

    loop: int
    tool: str
    recorded: int = 0
    calls: int = 0
    by_role: tuple[tuple[str, int], ...] = ()

    @property
    def tokens(self) -> int:
        return sum(n for _, n in self.by_role)


class Bucket(Value):
    name: str
    calls: int = 0
    tokens: int = 0


def totals_words(found: "Reconciliation") -> str:
    """B169.23 with note 167's totals (B167.25): what the moves recorded, the part read from
    the record, and what the calls hold beyond it. Every call is assigned, so the difference
    is named by where it is: the moves' own calls beyond their count, the choosing, the
    checks and the calls of no move."""
    recorded = sum(m.recorded for m in found.moves)
    totals = Totals(
        move_tokens=recorded, reused=min(found.reused, recorded), call_tokens=found.tokens,
        checks=found.check.tokens,
    )  # fmt: skip
    beyond = sum(m.tokens for m in found.moves) - totals.performed
    return (
        f"the moves recorded {_thousands(recorded)}, {_thousands(totals.reused)} of them read "
        f"from the record; the calls hold {totals.excess_percent}% more: the moves' own calls "
        f"{_thousands(beyond)} beyond what they performed, the choosing "
        f"{_thousands(found.choosing.tokens)}, checks {_thousands(found.check.tokens)}, no "
        f"move {_thousands(sum(b.tokens for b in found.no_move))}"
    )


class Reconciliation(Value):
    """B169.23: every call of the experiment's runs in one place: the moves, the choosing,
    the checks and what no move made (by its work)."""

    moves: tuple[MoveCalls, ...] = ()
    choosing: Bucket = Bucket(name=CHOOSING)
    check: Bucket = Bucket(name=CHECK)
    no_move: tuple[Bucket, ...] = ()
    calls: int = 0
    tokens: int = 0
    # The tokens of plays a move counted and read from the record (an arm recorded with
    # `unchanged_from`): no call of these runs made them.
    reused: int = 0

    @property
    def assigned(self) -> int:
        return (
            sum(m.tokens for m in self.moves) + self.choosing.tokens + self.check.tokens
            + sum(b.tokens for b in self.no_move)
        )  # fmt: skip

    @property
    def assigned_calls(self) -> int:
        return (
            sum(m.calls for m in self.moves) + self.choosing.calls + self.check.calls
            + sum(b.calls for b in self.no_move)
        )  # fmt: skip


class _Made(Value):
    loop: int
    number: int
    tool: str
    tokens: int
    at: datetime


def _moves(log: Sequence[Envelope]) -> list[_Made]:
    return [
        _Made(loop=e.payload.loop, number=e.payload.move.number, tool=e.payload.move.tool,
              tokens=e.payload.move.tokens, at=e.at)
        for e in log if isinstance(e.payload, MoveMade) and e.payload.move.refused is None
    ]  # fmt: skip


def _stem(work: str) -> str:
    """A work name without its numbers and digests: `audit-1-ab12cd34` is `audit`."""
    parts: list[str] = []
    for part in work.split("-"):
        if any(c.isdigit() for c in part):
            break
        parts.append(part)
    return "-".join(parts) or work


def _assign(call: ModelCall, made: Sequence[_Made]) -> tuple[str, _Made | None]:
    """Where one call belongs: a move of its run, the choosing, a check, or no move."""
    stem = call.work.split("-", 1)[0]
    if stem == "lab":
        return CHOOSING, None
    if call.work.startswith("processes-check"):
        return CHECK, None
    if stem in AGENT_WORKS:
        number = _MOVE_NUMBER.search(call.work)
        tool = AGENT_WORKS[stem]
        hit = next(
            (m for m in made if (m.number == int(number[1]) if number else m.tool == tool)),
            None,
        )
        return (tool, hit) if hit is not None else (NO_MOVE, None)
    tool = next((t for prefix, t in EPISODE_WORKS if call.work.startswith(prefix)), None)
    if tool is None:
        return NO_MOVE, None
    mine = [m for m in made if m.tool == tool]
    if call.ended_ns is not None:
        ended = call.ended_ns / 1e9
        after = [m for m in mine if m.at.timestamp() >= ended]
        mine = after or mine[-1:]
    return (tool, mine[0]) if mine else (NO_MOVE, None)


def reconcile(logs: Sequence[RunLog], calls: Iterable[ModelCall]) -> Reconciliation:
    """B169.23: every call assigned once; a call of a run the experiment does not hold is
    left out of the experiment's calls."""
    made = {run: _moves(log) for run, log in logs}
    recorded: dict[tuple[int, str], int] = {}
    for moves in made.values():
        for m in moves:
            recorded[(m.loop, m.tool)] = recorded.get((m.loop, m.tool), 0) + m.tokens
    per_move: dict[tuple[int, str], dict[str, tuple[int, int]]] = {}
    buckets: dict[str, tuple[int, int]] = {}
    total = count = 0
    for call in calls:
        if call.run not in made:
            continue
        total, count = total + call.tokens, count + 1
        where, move = _assign(call, made[call.run])
        if move is not None:
            roles = per_move.setdefault((move.loop, move.tool), {})
            n, t = roles.get(role_of(call.role), (0, 0))
            roles[role_of(call.role)] = (n + 1, t + call.tokens)
            continue
        name = _stem(call.work) if where == NO_MOVE else where
        n, t = buckets.get(name, (0, 0))
        buckets[name] = (n + 1, t + call.tokens)
    moves = tuple(
        MoveCalls(
            loop=loop, tool=tool, recorded=recorded.get((loop, tool), 0),
            calls=sum(n for n, _ in per_move.get((loop, tool), {}).values()),
            by_role=tuple(
                (role, per_move[(loop, tool)][role][1])
                for role in ROLES if role in per_move.get((loop, tool), {})
            ),
        )
        for loop, tool in sorted({*recorded, *per_move})
    )  # fmt: skip

    def bucket(name: str) -> Bucket:
        n, t = buckets.pop(name, (0, 0))
        return Bucket(name=name, calls=n, tokens=t)

    choosing, check = bucket(CHOOSING), bucket(CHECK)
    reused = sum(
        v.tokens for _, log in logs for e in log
        if isinstance(e.payload, VisitsReplayed) and e.payload.unchanged_from
        for v in _flat(e.payload.unchanged)
    )  # fmt: skip
    return Reconciliation(
        moves=moves, choosing=choosing, check=check, reused=reused,
        no_move=tuple(Bucket(name=k, calls=n, tokens=t) for k, (n, t) in sorted(buckets.items())),
        calls=count, tokens=total,
    )  # fmt: skip


# --- The kind of each claim (B169.24) -------------------------------------------------------

ClaimKind = Literal["verified", "exploratory", "no evidence"]


class Claim(Value):
    experiment_run: int
    loop: int | None = None
    kind: ClaimKind
    why: str = ""

    @property
    def words(self) -> str:
        who = (
            f"learning loop {self.loop}" if self.loop is not None
            else f"experiment run {self.experiment_run}"
        )  # fmt: skip
        return f"{who}: {self.kind}" + (f": {self.why}" if self.why else "")


def _flat(arms: Sequence[Sequence[VisitRecord]]) -> list[VisitRecord]:
    return [v for arm in arms for v in arm]


def claims(
    experiment: str, logs: Sequence[RunLog], earlier: Sequence[tuple[str, VisitsReplayed]]
) -> tuple[Claim, ...]:
    """B169.24: per result its claim, and per experiment run that read no held-out work "no
    evidence". Verified is note 166's: the rule's line reached and a check covered it; a
    result whose held-out groups an earlier experiment used is exploratory whatever it
    read."""
    before = {g.group for g in register_of(earlier).groups if g.uses}
    payloads = [e.payload for _, log in logs for e in log]
    ledger = check_ledger(payloads)
    found: list[Claim] = []
    measured: set[int] = set()
    for payload, mine in (
        (e.payload, [x.payload for x in log]) for _, log in logs for e in log
    ):  # fmt: skip
        if not isinstance(payload, ResultRecorded):
            continue
        result, loop = payload.result, payload.loop
        # The loop's own run holds its held-out replays; a result with no reading has none.
        held = [
            (experiment, r) for r in mine
            if isinstance(r, VisitsReplayed) and r.purpose == "held_out"
        ] if result.held_with is not None else []  # fmt: skip
        groups = {g.group for g in register_of(held).groups}
        if groups:
            measured.add(payload.experiment_run)
        # Note 167's rule (B167.26): verified needs fresh groups and a covering check.
        covering = loop in ledger.checked and loop not in dict(ledger.broken)
        said = claim(result.gain_points, len(groups), len(groups & before), covering)
        why = [said.why] if said.why else []
        if said.kind != "no evidence":
            # Note 169, part 5: and the rule's line reached, for a result that adopted.
            state = gain_state(loop, result, ledger)
            if state is None:
                why.append(
                    "nothing adopted" if result.rule_adopts else "the rule's line not reached"
                )
            elif state.state != "verified" and state.why:
                why.append(state.why)
        kind = said.kind if said.kind == "no evidence" or not why else "exploratory"
        found.append(
            Claim(
                experiment_run=payload.experiment_run, loop=loop, kind=kind, why="; ".join(why)
            )
        )  # fmt: skip
    for run in sorted(
        {p.experiment_run for p in payloads if isinstance(p, ExperimentRunStarted)} - measured
    ):
        said = claim(0.0, 0, 0, False)
        found.append(Claim(experiment_run=run, kind=said.kind, why=said.why))
    return tuple(found)


# --- The registered confirmation beside the claims (design note 170, B170.21) ---------------


class ConfirmationLine(Value):
    """One experiment run's registered confirmation: its reading, the claim it holds now when
    that is not the reading's (stopped before its look, withdrawn), and how its gain is
    accounted."""

    experiment_run: int
    reading: str = ""
    now: str = ""
    accounted: str = ""

    @property
    def words(self) -> str:
        head = f"experiment run {self.experiment_run}, " + (
            f"the registered confirmation: {self.now}" if self.now else self.reading
        )
        rest = [w for w in ((self.reading if self.now else ""), self.accounted) if w]
        return head + "".join(f"; {w}" for w in rest)


def confirmations(logs: Sequence[RunLog]) -> tuple[ConfirmationLine, ...]:
    """B170.7, B170.10, B170.21: per registered confirmation its claim now: stopped before its
    look when the experiment ended with none read, withdrawn when a later experiment run
    started from another configuration, else its reading's; and the claim's gain beside the
    loops' gains on their own classes, which are not added into it."""
    payloads = [e.payload for _, log in logs for e in log]
    registered = {p.experiment_run: p for p in payloads if isinstance(p, ConfirmationRegistered)}
    read = {p.experiment_run: p for p in payloads if isinstance(p, ConfirmationRead)}
    ended = {p.experiment_run for p in payloads if isinstance(p, ExperimentRunEnded)}
    found: list[ConfirmationLine] = []
    for run in sorted(registered):
        registration = registered[run].registration
        later = [r.registration.parent for n, r in sorted(registered.items()) if n > run]
        reading = read[run].reading if run in read else None
        state = claim_state(
            registration, reading, later[0] if later else registration.candidate,
            ended=run in ended,
        )  # fmt: skip
        if state is None:
            continue
        gains = [
            p.result.gain_points for p in payloads
            if isinstance(p, ResultRecorded) and p.experiment_run == run
            and p.result.verdict == "adopted"
        ]  # fmt: skip
        found.append(
            ConfirmationLine(
                experiment_run=run, reading=reading.text if reading is not None else "",
                now=state.text if reading is None or state.claim != reading.claim else "",
                accounted=accounted(gains, reading if state.claim == "confirmed" else None).text,
            )
        )  # fmt: skip
    return tuple(found)


# --- The screen's own record (B169.28) ------------------------------------------------------


class ScreenRecord(Value):
    screened: int = 0
    favourable_read: int = 0
    agreed: int = 0
    useful_missed: int = 0
    harm_missed: int = 0
    minutes_to_harm: tuple[float, ...] = ()
    screen_tokens: int = 0
    avoided_tokens: int | None = None

    @property
    def precision(self) -> float | None:
        return self.agreed / self.favourable_read if self.favourable_read else None

    @property
    def net_tokens(self) -> int | None:
        return None if self.avoided_tokens is None else self.avoided_tokens - self.screen_tokens

    @property
    def words(self) -> str:
        precision = (
            f"{self.agreed} of {self.favourable_read} favourable screens agreed with their "
            f"trial or held-out reading" if self.favourable_read
            else "no favourable screen was read further"
        )  # fmt: skip
        harm = f"{self.harm_missed} harm missed"
        if self.minutes_to_harm:
            harm += (
                " (" + ", ".join(f"{m:g} min" for m in self.minutes_to_harm) + " to the reading)"
            )
        net = (
            "no tokens avoided can be estimated: no change set was measured"
            if self.net_tokens is None
            else f"{self.avoided_tokens:,} tokens avoided (an estimate), {self.net_tokens:,} net "
            f"of its own {self.screen_tokens:,}"
        )  # fmt: skip
        return (
            f"The screen: {self.screened} change sets screened; precision: {precision}; "
            f"{self.useful_missed} useful changes missed; {harm}; {net}"
        )


def screen_record(logs: Sequence[RunLog]) -> ScreenRecord:
    """B169.28: what the experiment's screens got right and wrong, read against the trials,
    held-out readings, audits and checks that followed them."""
    payloads = [e.payload for _, log in logs for e in log]
    at = {id(e.payload): e.at for _, log in logs for e in log}
    screens = [
        p for p in payloads
        if isinstance(p, ScreenRan) and p.change_set and p.reading is not None
    ]  # fmt: skip
    results = {p.result.change_set: p for p in payloads if isinstance(p, ResultRecorded)}
    broken = {
        loop for p in payloads if isinstance(p, CheckPlayed) and p.broken for loop in p.covers
    }
    replays = [p for p in payloads if isinstance(p, VisitsReplayed)]
    record = ScreenRecord(screen_tokens=sum(s.tokens for s in screens), screened=len(screens))
    favourable_read = agreed = harm = 0
    minutes: list[float] = []
    for screen in screens:
        assert screen.reading is not None
        favourable = screen_refusal(screen.reading) is None
        trial = next(
            (r for r in replays if r.purpose == "trial" and r.candidate == screen.candidate), None
        )
        result = results.get(screen.change_set)
        read = trial is not None or (result is not None and result.result.held_with is not None)
        if not (favourable and read):
            continue
        favourable_read += 1
        trial_good = (
            trial is not None and trial_verdict(_flat(trial.changed), _flat(trial.unchanged))[0]
        )
        reading_good = result is not None and bool(result.result.rule_adopts)
        agreed += trial_good or reading_good
        if result is not None:
            r = result.result
            dipped = (
                r.pinned_with is not None and r.pinned_without is not None
                and r.pinned_with.passed < r.pinned_without.passed
            )  # fmt: skip
            if (r.tasks_lost or 0) > 0 or dipped or result.loop in broken:
                harm += 1
                minutes.append(round((at[id(result)] - at[id(screen)]).total_seconds() / 60, 1))
    audits = [r for r in replays if r.purpose == "audit"]
    useful = sum(trial_verdict(_flat(r.changed), _flat(r.unchanged))[0] for r in audits)
    # Tokens avoided: each change set screened out with no trial, at the mean cost of the
    # trials and run_loops of the change sets that were measured.
    made = [m for _, log in logs for m in _moves(log)]
    measured = [r for r in results.values() if r.result.held_with is not None]
    cost = [
        sum(m.tokens for m in made if m.loop == r.loop and m.tool in ("trial", "run_loop"))
        for r in measured
    ]
    out = sum(
        1 for s in screens
        if s.reading is not None and screen_refusal(s.reading) is not None
        and not any(r.purpose == "trial" and r.candidate == s.candidate for r in replays)
    )  # fmt: skip
    return record.model_copy(
        update={
            "favourable_read": favourable_read, "agreed": agreed, "useful_missed": useful,
            "harm_missed": harm, "minutes_to_harm": tuple(minutes),
            "avoided_tokens": round(out * sum(cost) / len(cost)) if cost else None,
        }
    )  # fmt: skip


# --- The report ----------------------------------------------------------------------------


class EvidenceReport(Value):
    experiment: str
    coverage: tuple[Coverage, ...] = ()
    reconciliation: Reconciliation | None = None
    claims: tuple[Claim, ...] = ()
    # Design note 170 (B170.21): each experiment run's registered confirmation, beside the
    # claims by note 167's rule.
    confirmations: tuple[ConfirmationLine, ...] = ()
    screen: ScreenRecord = ScreenRecord()


def evidence_report(
    experiment: str,
    logs: Sequence[RunLog],
    calls: Iterable[ModelCall] | None,
    earlier: Sequence[tuple[str, VisitsReplayed]] = (),
) -> EvidenceReport:
    """Design note 169, part 5: the experiment's report from its loops' logs, in order, and
    the record's calls of its runs (none: the record keeps no calls)."""
    payloads = [e.payload for _, log in logs for e in log]
    return EvidenceReport(
        experiment=experiment,
        coverage=coverage(payloads),
        reconciliation=reconcile(logs, calls) if calls is not None else None,
        claims=claims(experiment, logs, earlier),
        confirmations=confirmations(logs),
        screen=screen_record(logs),
    )


def _thousands(n: int) -> str:
    return f"{n:,}"


NO_CALLS: Final = "the record keeps no model calls for these runs"


def report_lines(report: EvidenceReport, no_calls: str = NO_CALLS) -> tuple[str, ...]:
    """B169.33: the report in words, as the CLI prints it and an experiment run's end keeps
    it. It names agents, tools and loops, never a task."""
    lines = [f"Experiment {report.experiment}: what was covered, what it cost, what may be claimed"]
    lines.append("Coverage by risk:")
    lines += [f"  {c.words}" for c in report.coverage] or ["  no change set was screened"]
    found = report.reconciliation
    lines.append("Tokens reconciled:")
    if found is None:
        lines.append(f"  {no_calls}")
    else:
        for m in found.moves:
            roles = ", ".join(f"{role} {_thousands(n)}" for role, n in m.by_role) or "no calls"
            lines.append(
                f"  learning loop {m.loop}, {m.tool}: recorded {_thousands(m.recorded)}; "
                f"its {m.calls} calls {_thousands(m.tokens)} ({roles})"
            )
        for b in (found.choosing, found.check):
            lines.append(f"  {b.name}: {b.calls} calls, {_thousands(b.tokens)}")
        lines += [
            f"  no move, {b.name}: {b.calls} calls, {_thousands(b.tokens)}" for b in found.no_move
        ]
        lines.append(
            f"  in all: {found.calls} calls, {_thousands(found.tokens)}; assigned "
            f"{found.assigned_calls} calls, {_thousands(found.assigned)}"
        )
        lines.append(f"  {totals_words(found)}")
    lines.append("Claims:")
    lines += [f"  {c.words}" for c in report.claims] or ["  no result was recorded"]
    lines += [f"  {c.words}" for c in report.confirmations]
    lines.append(report.screen.words)
    return tuple(lines)


# --- The four records' counts (B169.33) -----------------------------------------------------


def evidence_lines(
    experiment: str, logs: Sequence[RunLog], earlier: Sequence[tuple[str, VisitsReplayed]] = ()
) -> tuple[str, ...]:
    """B169.33: the four records of the experiment's logs in counts: no task is named. A
    task a class holds out, or a held-out replay plays, is held-out work."""
    payloads = [e.payload for _, log in logs for e in log]
    held = {t for p in payloads if isinstance(p, ClassNamed) for t in p.failure_class.held_out}
    parts = {
        **{t: "learning" for p in payloads if isinstance(p, SurveyRecorded) for t in p.tasks},
        **dict.fromkeys(held, "held_out"),
    }
    rows = [
        row for p in payloads if isinstance(p, SurveyRecorded)
        for row in survey_rows(p, environment="", parts=parts)
    ]  # fmt: skip
    observed = [p for p in payloads if isinstance(p, ObservationRecorded)]
    for batch, p in enumerate(observed, start=1):
        rows += observation_rows(p, environment="", parts=parts, batch=batch)
    replays = [p for p in payloads if isinstance(p, VisitsReplayed)]
    for r in replays:
        rows += experiment_rows(r, parts, experiment, None)
    found = reduce_evidence(rows)
    mine = register_of([(experiment, r) for r in replays])
    before = {g.group for g in register_of(earlier).groups if g.uses}
    used = [g for g in mine.groups if g.uses]
    source = found.source
    return (
        f"Experiment {experiment}: the four records",
        f"  Source snapshot: {len(source.cases)} cases of {len(source.work)} pieces of work",
        f"  Current observations: {sum(len(a.plays) for a in found.current.agents)} plays on "
        f"the configurations in effect, {sum(a.stale for a in found.current.agents)} stale",
        f"  Experiment history: {len(found.history.arms)} arms, "
        f"{sum(a.tally.selected for a in found.history.arms)} plays",
        f"  Evaluation register: {len(used)} held-out groups used, "
        f"{sum(len(g.uses) for g in used)} uses; {len([g for g in used if g.group in before])} "
        "of them used before by another experiment",
    )
