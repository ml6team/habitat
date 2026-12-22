"""The verification map (design note 145 §3): where a check is needed, measured. Pure.

For each department and kind of decision an agent made in a run's graded episodes, the map
counts the decisions, the failures the grader found (a wrong decision, or one that was due and
never made) and, of those failures, the share each check tier flagged before the grader did.
Its recommendation is the cheapest tier whose misses are bounded within the row's tolerance
(§3b), deny cases first: a row with too few decisions to bound anything goes to a person.

The bounds are the upper ends of exact binomial (Clopper-Pearson) intervals at the gate's
confidence, from the gate's own incomplete beta function. The map reads only
`GradedEpisodeChecks`: nothing here assumes a grader of the commerce demo's kind, so a client's
own checks can stand in its place (§3d, not built).

What "a tier flagged a failure" means, per tier and per failure (Track C's decision, recorded in
design note 145, "Track C, the verification map"):

- **A wrong decision that was made** (a write, a hand-over, a read the grader located): the
  programmatic tier flagged it when a veto or a refused call of the episode named its tool. A
  signal of the whole episode (a premature ending, a middleware's intervention, a judge's low
  completion score, a person's rework) is not tied to the decision, so it is reported as
  `unattributed` and never counted as flagged.
- **A failure of the case's outcome** (a decision due and never made, the final reply, or a
  failure the grader could not locate): the programmatic tier flagged it on a premature ending
  or a veto on the missing decision's tool; the judge on a completion score below its threshold;
  a person on a review that asked for rework or a hand-over of the case to a person.

A tier whose signal the record does not hold for any episode of a row is not measured: no
counts, never zero. A failure whose episode does not hold the tier's signal counts as missed.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from .baseline import OPTIMISERS
from .canonical import canonical_json, sha256_hex
from .domain import Message, ToolCall
from .episodes import PREMATURE, EpisodeArchive
from .events import (
    ComparisonRegistered,
    Envelope,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeReviewed,
    EvaluationScored,
    LabPlanned,
    PersonRequested,
    RunStarted,
)
from .gate import incomplete_beta
from .judging import COMPLETION
from .lab_types import LocatedTurn
from .problems import Problem, Problems
from .verification_types import (
    CHECK_TIERS,
    DECISION_KINDS,
    ChangedRow,
    CheckTier,
    DecisionFailed,
    DecisionKind,
    DecisionMade,
    EpisodeFlags,
    Flag,
    GradedEpisodeChecks,
    Recommendation,
    RiskClass,
    TierShare,
    VerificationMap,
    VerificationPolicy,
    VerificationRow,
)
from .weakness import agent_actions

VERIFICATION_FILE: Final = "verification.yaml"
MAP_JSON: Final = "verification-map.json"
MAP_MARKDOWN: Final = "verification-map.md"
# Habitat's own tool that moves a team's conversation to a colleague (design note 133): a
# hand-over that is no tool of the pack, whose risk class is the department's `hand_over`.
TEAM_HAND_OVER: Final = "hand_over"
# The tiers the recommendation may name before a person, cheapest first (§3b).
_CASCADE: Final[tuple[CheckTier, ...]] = ("programmatic", "judge")
_BISECTIONS: Final = 200


class UnmappedDecisionError(ValueError):
    """A decision of a department or tool the policy does not map: the map cannot weigh it."""


# --- Exact binomial bounds -----------------------------------------------------------------


def exact_upper(failures: int, decisions: int, confidence: float) -> float:
    """The upper end of the Clopper-Pearson interval of `failures` in `decisions` at a
    two-sided `confidence`, the gate's level (`gate.yaml`'s `confidence`): the p at which
    P(X <= failures) is (1 - confidence) / 2 for X ~ Binomial(decisions, p)."""
    if not 0 < confidence < 1:
        raise ValueError("an exact bound needs 0 < confidence < 1")
    if decisions < 1 or not 0 <= failures <= decisions:
        raise ValueError("an exact bound needs 0 <= failures <= decisions and decisions >= 1")
    if failures == decisions:
        return 1.0
    # P(X <= k) = 1 - I_p(k + 1, n - k), which falls as p grows.
    target = 1 - (1 - confidence) / 2
    low, high = 0.0, 1.0
    for _ in range(_BISECTIONS):
        middle = (low + high) / 2
        if incomplete_beta(failures + 1, decisions - failures, middle) < target:
            low = middle
        else:
            high = middle
    return high


# --- The policy ------------------------------------------------------------------------------


def risk_of(
    policy: VerificationPolicy, department: str, kind: DecisionKind, tool: str | None
) -> RiskClass:
    """A decision's risk class: its tool's, the department's hand-over class for a hand-over
    that is no tool of the pack, the department's final-reply class for the reply that ends a
    case. A department or tool the policy does not map is refused, naming it."""
    found = policy.departments.get(department)
    if found is None:
        raise UnmappedDecisionError(
            f"{VERIFICATION_FILE} does not name the department {department!r}"
        )
    if kind == "final_reply":
        return found.final_reply
    if tool is not None and tool in found.tools:
        return found.tools[tool].risk
    if kind == "hand_over":
        return found.hand_over
    raise UnmappedDecisionError(
        f"{VERIFICATION_FILE}: the tool {tool!r} of department {department!r} has no risk class"
    )


def policy_problems(policy: VerificationPolicy, tools: Mapping[str, Sequence[str]]) -> Problems:
    """B145.19: every tool of every department the workspace locks (`tools.lock.json`) has a
    decision kind and a risk class, every risk class named is declared, and the policy names no
    tool or department the workspace does not have. Each problem names its tool or class."""
    problems: list[Problem] = []

    def problem(message: str, path: str) -> None:
        problems.append(
            Problem(code="verification", message=message, file=VERIFICATION_FILE, path=path)
        )

    declared = set(policy.risk_classes)
    for department, offered in sorted(tools.items()):
        mapped = policy.departments.get(department)
        for tool in sorted(set(offered)):
            if mapped is None or tool not in mapped.tools:
                problem(
                    f"the tool {tool!r} of department {department!r} has no risk class",
                    f"departments.{department}.tools.{tool}",
                )
    for department, mapped in sorted(policy.departments.items()):
        if department not in tools:
            problem(
                f"names the department {department!r}, which the workspace does not have",
                f"departments.{department}",
            )
            continue
        offered = set(tools[department])
        for tool, entry in sorted(mapped.tools.items()):
            if tool not in offered:
                problem(
                    f"names the tool {tool!r}, which department {department!r} does not have",
                    f"departments.{department}.tools.{tool}",
                )
            if entry.risk not in declared:
                problem(
                    f"the tool {tool!r} names the risk class {entry.risk!r}, which "
                    "risk_classes does not declare",
                    f"departments.{department}.tools.{tool}.risk",
                )
        for decision, risk in (
            ("hand_over", mapped.hand_over),
            ("final_reply", mapped.final_reply),
        ):
            if risk not in declared:
                problem(
                    f"the {decision} of department {department!r} names the risk class "
                    f"{risk!r}, which risk_classes does not declare",
                    f"departments.{department}.{decision}",
                )
    return tuple(problems)


def policy_digest(policy: VerificationPolicy) -> str:
    return "sha256:" + sha256_hex(canonical_json(policy.model_dump(mode="json")))


# --- B145.20: no learner reads the map or its policy ---------------------------------------


def learner_request(requester: str, what: str) -> Problems:
    """B145.20: the map and its tolerances are refused to an optimiser (a learner, the designer,
    the coding agent), the same set the held-out part's outcomes are refused to (B119.4); a
    person and the reports read them."""
    if requester in OPTIMISERS:
        return (
            Problem(
                code="verification_sealed",
                message=f"{requester} may not read the verification {what}: no learner reads "
                "or writes the map or its tolerances (design note 145 §3b)",
            ),
        )
    return ()


# --- The fold --------------------------------------------------------------------------------

RowKey = tuple[str, DecisionKind, str | None]


def _sort_key(key: RowKey) -> tuple[str, int, str]:
    department, kind, tool = key
    return department, DECISION_KINDS.index(kind), tool or ""


@dataclass
class _Tier:
    measured: bool = False
    on: int = 0
    flagged: int = 0
    unattributed: int = 0


@dataclass
class _Row:
    decisions: int = 0
    failures: int = 0
    missing: int = 0
    unlocated: int = 0
    tiers: dict[CheckTier, _Tier] = field(
        default_factory=lambda: {tier: _Tier() for tier in CHECK_TIERS}
    )


def _flag(flags: EpisodeFlags, tier: CheckTier) -> Flag:
    if tier == "programmatic":
        return flags.programmatic
    return flags.judge if tier == "judge" else flags.person


def _attributed(
    tier: CheckTier, failure: DecisionFailed, outcome: bool, flags: EpisodeFlags
) -> bool:
    """Whether the tier's signal in this episode flagged this failure (the module's rules)."""
    if tier == "programmatic":
        on_tool = failure.tool is not None and failure.tool in flags.programmatic_tools
        return on_tool or (outcome and flags.premature)
    return outcome and _flag(flags, tier) == "flagged"


def _failure_of(episode: GradedEpisodeChecks) -> tuple[DecisionFailed, bool] | None:
    """The episode's failure and whether the grader located it; a failure it could not
    locate falls on the final reply (none on a pass)."""
    if episode.passed:
        return None
    if episode.failure is not None:
        return episode.failure, True
    return DecisionFailed(kind="final_reply"), False


def _fold_episode(
    rows: dict[RowKey, _Row], episode: GradedEpisodeChecks, policy: VerificationPolicy
) -> None:
    def row_of(kind: DecisionKind, tool: str | None) -> _Row:
        key: RowKey = (episode.department, kind, None if kind == "final_reply" else tool)
        risk_of(policy, episode.department, kind, key[2])
        return rows.setdefault(key, _Row())

    touched: list[_Row] = []
    for decision in episode.decisions:
        found = row_of(decision.kind, decision.tool)
        found.decisions += 1
        touched.append(found)
    failed = _failure_of(episode)
    if failed is not None:
        failure, located = failed
        found = row_of(failure.kind, failure.tool)
        made = any(
            d.kind == failure.kind and (d.kind == "final_reply" or d.tool == failure.tool)
            for d in episode.decisions
        )
        if failure.missing or not made:
            # A decision that was due and never made is a decision too, and its failure.
            found.decisions += 1
            found.missing += 1 if failure.missing else 0
        found.failures += 1
        found.unlocated += 0 if located else 1
        touched.append(found)
        outcome = failure.missing or failure.kind == "final_reply"
        for tier in CHECK_TIERS:
            flag = _flag(episode.flags, tier)
            if flag == "not_measured":
                continue
            share = found.tiers[tier]
            share.on += 1
            if _attributed(tier, failure, outcome, episode.flags):
                share.flagged += 1
            elif flag == "flagged":
                share.unattributed += 1
    for found in touched:
        for tier in CHECK_TIERS:
            if _flag(episode.flags, tier) != "not_measured":
                found.tiers[tier].measured = True


def recommend(
    decisions: int,
    failures: int,
    tiers: Sequence[TierShare],
    tolerance: float,
    confidence: float,
    minimum_decisions: int = 1,
) -> Recommendation:
    """§3b's four rules, deny case first: a person, not enough evidence, when the row has too
    few decisions to bound anything within tolerance (even no failure at all would not); none
    when the failure rate's upper bound is within tolerance; else the cheapest measured tier
    whose misses' upper bound is; else a person."""
    if decisions < max(1, minimum_decisions) or exact_upper(0, decisions, confidence) > tolerance:
        return "person_not_enough_evidence"
    if exact_upper(failures, decisions, confidence) <= tolerance:
        return "none"
    by_tier = {share.tier: share for share in tiers}
    for tier in _CASCADE:
        share = by_tier.get(tier)
        bounded = share is not None and share.measured and share.missed_upper is not None
        if bounded and share is not None and (share.missed_upper or 0.0) <= tolerance:
            return tier
    return "person"


def _title(
    policy: VerificationPolicy,
    titles: Mapping[tuple[str, str], str],
    department: str,
    tool: str | None,
) -> str | None:
    """A tool's own title: the one given, else the policy's (from the tool's description)."""
    if tool is None:
        return None
    given = titles.get((department, tool))
    if given is not None:
        return given
    found = policy.departments.get(department)
    entry = found.tools.get(tool) if found is not None else None
    return entry.title if entry is not None else None


def _row(
    key: RowKey,
    found: _Row,
    policy: VerificationPolicy,
    confidence: float,
    titles: Mapping[tuple[str, str], str],
) -> VerificationRow:
    department, kind, tool = key
    risk = risk_of(policy, department, kind, tool)
    tolerance = policy.risk_classes[risk].tolerance
    tiers = tuple(
        TierShare(
            tier=tier,
            measured=True,
            flagged=share.flagged,
            failures=share.on,
            missed_upper=exact_upper(found.failures - share.flagged, found.decisions, confidence),
            unattributed=share.unattributed,
        )
        if share.measured
        else TierShare(tier=tier, measured=False)
        for tier, share in found.tiers.items()
    )
    return VerificationRow(
        department=department,
        kind=kind,
        tool=tool,
        title=_title(policy, titles, department, tool),
        risk=risk,
        tolerance=tolerance,
        decisions=found.decisions,
        failures=found.failures,
        failure_upper=exact_upper(found.failures, found.decisions, confidence),
        tiers=tiers,
        recommendation=recommend(
            found.decisions,
            found.failures,
            tiers,
            tolerance,
            confidence,
            policy.minimum_decisions,
        ),
        missing=found.missing,
        unlocated=found.unlocated,
    )


def verification_map(
    episodes: Iterable[GradedEpisodeChecks],
    policy: VerificationPolicy,
    *,
    run: str,
    confidence: float,
    experiment: str | None = None,
    titles: Mapping[tuple[str, str], str] | None = None,
    synthetic: bool = False,
) -> VerificationMap:
    """B145.16: the map of a run's graded episodes, one row per department, decision kind and
    tool (none for the final reply), in a stable order; the same episodes in any order and the
    same policy give the same map. `titles` are the tools' own titles by department and tool.
    A decision the policy does not map raises `UnmappedDecisionError`, naming it."""
    ordered = sorted(episodes, key=lambda e: e.episode_id)
    rows: dict[RowKey, _Row] = {}
    for episode in ordered:
        _fold_episode(rows, episode, policy)
    named = titles or {}
    return VerificationMap(
        run=run,
        experiment=experiment,
        confidence=confidence,
        episodes=len(ordered),
        policy_digest=policy_digest(policy),
        episodes_digest="sha256:" + sha256_hex(canonical_json([e.episode_id for e in ordered])),
        synthetic=synthetic,
        rows=tuple(
            _row(key, rows[key], policy, confidence, named) for key in sorted(rows, key=_sort_key)
        ),
    )


def changed_rows(before: VerificationMap, after: VerificationMap) -> tuple[ChangedRow, ...]:
    """B145.21 and the stage's last beat: the rows of both maps whose recommendation differs,
    in the maps' row order. A row only one map holds is a decision the other run did not make,
    not a changed check, and is left out."""
    earlier = {(r.department, r.kind, r.tool): r for r in before.rows}
    found: list[ChangedRow] = []
    for row in after.rows:
        old = earlier.get((row.department, row.kind, row.tool))
        if old is None or old.recommendation == row.recommendation:
            continue
        found.append(
            ChangedRow(
                department=row.department,
                kind=row.kind,
                tool=row.tool,
                title=row.title or old.title,
                before=old.recommendation,
                after=row.recommendation,
            )
        )
    return tuple(sorted(found, key=lambda c: _sort_key((c.department, c.kind, c.tool))))


# --- The fold's input from a run's record ----------------------------------------------------

# Profiles whose models are not real (the synthetic world, the stub): their map says so.
SYNTHETIC_PROFILES: Final = frozenset({"synthetic", "stub"})


def kind_of(policy: VerificationPolicy, department: str, tool: str) -> DecisionKind:
    """A tool's decision kind from the policy; Habitat's team hand-over is a hand-over. A
    tool the policy does not map is refused, naming it."""
    found = policy.departments.get(department)
    if found is not None and tool in found.tools:
        return found.tools[tool].kind
    if tool == TEAM_HAND_OVER:
        return "hand_over"
    raise UnmappedDecisionError(
        f"{VERIFICATION_FILE}: the tool {tool!r} of department {department!r} has no risk class"
    )


def _decisions(
    archive: EpisodeArchive, department: str, policy: VerificationPolicy
) -> tuple[DecisionMade, ...]:
    """Every decision of the episode by the agent's action number: each of its tool calls
    (a refused call is a decision too) and the reply that ended the case: its last reply, or
    the action after its last when it never replied."""
    transcript = archive.record.transcript
    actions = agent_actions(transcript)
    made: list[DecisionMade] = []
    last_reply: int | None = None
    for number, index in enumerate(actions, start=1):
        turn = transcript[index]
        if isinstance(turn, ToolCall):
            kind = kind_of(policy, department, turn.name)
            made.append(DecisionMade(kind=kind, tool=turn.name, action=number))
        elif isinstance(turn, Message):
            last_reply = number
    made.append(DecisionMade(kind="final_reply", action=last_reply or len(actions) + 1))
    return tuple(made)


def _failure(
    turn: LocatedTurn | None, department: str, policy: VerificationPolicy
) -> DecisionFailed | None:
    """The grader's located turn (note 141 §1) as the failed decision: a wrong write, a tool
    error's next action and an unwarranted transfer at the decision made; a missing write, and
    a misroute that kept a request instead of handing it over, as a decision due and never
    made; a misroute at a hand-over as that hand-over; a reply as the final reply."""
    if turn is None or turn.kind in ("decisive_write", "kept"):
        return None
    if turn.kind == "missing_write" or (turn.kind == "misroute" and turn.tool != TEAM_HAND_OVER):
        if turn.tool is None:
            return None
        kind = kind_of(policy, department, turn.tool)
        return DecisionFailed(kind=kind, tool=turn.tool, missing=True)
    if turn.tool is None:
        return DecisionFailed(kind="final_reply", action=turn.action)
    kind = kind_of(policy, department, turn.tool)
    return DecisionFailed(kind=kind, tool=turn.tool, action=turn.action)


def _programmatic(archive: EpisodeArchive | None) -> tuple[Flag, tuple[str, ...], bool]:
    """The programmatic tier's signals in an episode's archive: whether anything of the tier
    fired (a middleware's intervention included), the tools a veto or a refused call named,
    and whether the episode ended early. Without an archive: not measured."""
    if archive is None:
        return "not_measured", (), False
    summary = archive.summary
    vetoed = tuple(v.tool for v in summary.vetoes) if summary is not None else ()
    refused = tuple(e.call.name for e in archive.record.calls if e.effect is not None)
    tools = tuple(sorted({*vetoed, *refused}))
    premature = archive.record.termination in PREMATURE
    intervened = summary is not None and any(n > 0 for n in summary.interventions.values())
    fired = bool(tools) or premature or intervened
    return ("flagged" if fired else "quiet"), tools, premature


def _judge(score: float | None, threshold: float) -> Flag:
    if score is None:
        return "not_measured"
    return "flagged" if score < threshold else "quiet"


def _person(review: str | None, to_person: bool) -> Flag:
    if review == "rework" or to_person:
        return "flagged"
    return "not_measured" if review is None else "quiet"


def graded_checks(
    log: Sequence[Envelope],
    archives: Mapping[str, EpisodeArchive],
    policy: VerificationPolicy,
) -> tuple[GradedEpisodeChecks, ...]:
    """A run's graded episodes as the map reads them, from its log and its episodes' archives
    (by trajectory digest). A pass or a fail is graded; a tamper alarm is a fail the grader
    found; an ungradable episode is left out. The judge tier is a completion judge's lowest
    score of the episode (`EvaluationScored`; judges are off in layer runs and comparisons, so
    it is not measured there); the person tier a review (`EpisodeReviewed`: rework flags, ok or
    a wrong grade does not), a request to a person about the episode, or a hand-over of the
    case to a person."""
    scores: dict[str, float] = {}
    reviews: dict[str, str] = {}
    asked: set[str] = set()
    handed: set[str] = set()
    graded: list[EpisodeGraded] = []
    for envelope in log:
        event = envelope.payload
        if isinstance(event, EpisodeGraded) and event.outcome != "ungradable":
            graded.append(event)
        elif isinstance(event, EvaluationScored) and event.rubric == COMPLETION:
            scores[event.episode_id] = min(event.score, scores.get(event.episode_id, 1.0))
        elif isinstance(event, EpisodeReviewed):
            reviews[event.episode_id] = event.verdict
        elif isinstance(event, PersonRequested) and event.subject.kind == "episode":
            asked.add(event.subject.id)
        elif isinstance(event, EpisodeCompleted) and event.episode_id and event.handed_off:
            handed.add(event.episode_id)
    found: list[GradedEpisodeChecks] = []
    for event in graded:
        archive = archives.get(event.trajectory)
        passed = event.outcome == "pass"
        programmatic, tools, premature = _programmatic(archive)
        if archive is None:
            decisions: tuple[DecisionMade, ...] = (DecisionMade(kind="final_reply", action=1),)
            failure = None
        else:
            decisions = _decisions(archive, event.department, policy)
            failure = None if passed else _failure(archive.grade.turn, event.department, policy)
        to_person = event.episode_id in asked or event.episode_id in handed
        found.append(
            GradedEpisodeChecks(
                episode_id=event.episode_id,
                department=event.department,
                agent=event.agent,
                passed=passed,
                decisions=decisions,
                failure=failure,
                flags=EpisodeFlags(
                    programmatic=programmatic,
                    judge=_judge(scores.get(event.episode_id), policy.judge_threshold),
                    person=_person(reviews.get(event.episode_id), to_person),
                    programmatic_tools=tools,
                    premature=premature,
                ),
            )
        )
    return tuple(found)


def run_facts(log: Sequence[Envelope]) -> tuple[str, str | None, bool]:
    """A run's id, its experiment (a layer experiment's or a comparison's) and whether it ran
    on the synthetic world or the stub."""
    run = log[0].run if log else ""
    experiment: str | None = None
    synthetic = False
    for envelope in log:
        event = envelope.payload
        if isinstance(event, RunStarted | LabPlanned):
            synthetic = synthetic or event.profile in SYNTHETIC_PROFILES
        if isinstance(event, LabPlanned | ComparisonRegistered):
            experiment = experiment or event.experiment
    return run, experiment, synthetic


# --- The report ------------------------------------------------------------------------------

DECISION_WORDS: Final[Mapping[DecisionKind, str]] = {
    "read": "a read",
    "reversible_write": "a reversible write",
    "irreversible_write": "an irreversible write",
    "hand_over": "a hand-over",
    "final_reply": "a final reply",
}
RECOMMENDATION_WORDS: Final[Mapping[Recommendation, str]] = {
    "none": "nothing",
    "programmatic": "a programmatic check",
    "judge": "a judge",
    "person": "a person",
    "person_not_enough_evidence": "a person, not enough evidence",
}
TIER_WORDS: Final[Mapping[CheckTier, str]] = {
    "programmatic": "Programmatic check",
    "judge": "Judge",
    "person": "Person",
}


def _share(share: TierShare) -> str:
    if not share.measured:
        return "not measured"
    text = f"{share.flagged} of {share.failures}"
    return f"{text} (+{share.unattributed} episode only)" if share.unattributed else text


def _decision(row: VerificationRow) -> str:
    if row.kind == "final_reply":
        return "The reply that ends the case"
    return row.title or row.tool or DECISION_WORDS[row.kind]


def render_map(found: VerificationMap) -> str:
    """`<run>/verification-map.md`: the map as a table, its words the panel's."""
    lines = [
        f"# Verification map: {found.run}",
        "",
        f"- Experiment: {found.experiment or 'none'}",
        f"- Graded episodes: {found.episodes}",
        f"- Bounds: exact binomial (Clopper-Pearson), two-sided {found.confidence:.0%}",
        f"- Policy: {found.policy_digest}",
    ]
    if found.synthetic:
        lines.append("- SYNTHETIC: played on the synthetic world or the stub")
    lines += [
        "",
        "| Department | Decision | Kind | Risk | Decisions | Failures | Failure bound | "
        "Programmatic check | Judge | Person | Check needed |",
        "|---|---|---|---|---:|---:|---:|---|---|---|---|",
    ]
    for row in found.rows:
        tiers = {share.tier: share for share in row.tiers}
        shares = [_share(tiers[t]) if t in tiers else "not measured" for t in CHECK_TIERS]
        bound = "" if row.failure_upper is None else f"{row.failure_upper:.1%}"
        failures = str(row.failures)
        notes = [f"{n} missing" for n in (row.missing,) if n] + [
            f"{n} unlocated" for n in (row.unlocated,) if n
        ]
        if notes:
            failures += f" ({', '.join(notes)})"
        lines.append(
            f"| {row.department} | {_decision(row)} | {DECISION_WORDS[row.kind]} | "
            f"{row.risk}, {row.tolerance:.0%} | {row.decisions} | {failures} | {bound} | "
            f"{' | '.join(shares)} | {RECOMMENDATION_WORDS[row.recommendation]} |"
        )
    if not found.rows:
        lines.append("| | No graded episode | | | 0 | 0 | | | | | |")
    return "\n".join(lines) + "\n"
