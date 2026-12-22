"""People in the loop: routing, raising requests, answering them (design note 061). Pure.

The constitution's `people.yaml` says what goes to a person on each route, how much of each
agent's work is sampled for review, and which routes a simulated person may answer. Requests
are raised by a fold of the log (`due_requests`), so a crash between an event and its request
is repaired by the next fold; every answer, whoever gives it, becomes an event through
`answer_request`. The scripted person answers from a fixture in tests and offline runs.
"""

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import Field, field_validator

from .approvals import answer as answer_decision
from .approvals import answerable
from .canonical import canonical_json, sha256_hex
from .domain import Value
from .episode_starts import starts_of
from .events import (
    ArtefactPromoted,
    CaseHandedOff,
    Envelope,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeReviewed,
    EpisodeStarted,
    GateDecided,
    Payload,
    PersonKind,
    PersonRequested,
    PluginApproved,
    PluginProposed,
    PluginTested,
    RequestAcknowledged,
    RequestReason,
    RequestRoute,
    RequestSubject,
    RequestWithdrawn,
    ReviewVerdict,
    RolledBack,
)
from .problems import Problem, Problems
from .requests import open_requests, raised_on, request_rows

PEOPLE_FILE = "people.yaml"
SCRIPTED_ID = "person.scripted"
# The person in the agent's seat is not an agent whose work goes to a person.
HUMAN_AGENT = "human"

Fraction = Annotated[float, Field(ge=0, le=1)]
Drafter = Literal["person", "learner", "agent", "simulated_person"]


# --- The routing rules (`constitution/people.yaml`) -------------------------------------------


class ReviewSample(Value):
    """The share of each agent's episodes sampled for a person's review."""

    default: Fraction = 0.0
    agents: dict[str, Fraction] = Field(default_factory=dict[str, Fraction])

    def rate(self, agent: str) -> float:
        return self.agents.get(agent, self.default)


class ReviewDeskRoute(Value):
    handoffs: bool = True
    sample: ReviewSample = ReviewSample()
    simulated: bool = False


class GateRoute(Value):
    decisions: bool = True
    promotion_reviews: bool = True
    simulated: bool = False


class PluginsRoute(Value):
    approvals: bool = True
    simulated: bool = False

    @field_validator("simulated")
    @classmethod
    def _real_people_only(cls, simulated: bool) -> bool:
        if simulated:
            raise ValueError(
                "routes.plugins.simulated must be false: only real people approve plugins"
            )
        return simulated


class AlarmsRoute(Value):
    tamper: bool = True
    simulated: bool = False


class Routes(Value):
    review_desk: ReviewDeskRoute = ReviewDeskRoute()
    gate: GateRoute = GateRoute()
    plugins: PluginsRoute = PluginsRoute()
    alarms: AlarmsRoute = AlarmsRoute()


class Origination(Value):
    """Who drafted the constitution's graders (by path) and sealed tasks (by department);
    an entry not recorded was drafted by a person (note 059, B059.9)."""

    graders: dict[str, Drafter] = Field(default_factory=dict[str, Drafter])
    sealed_tasks: dict[str, Drafter] = Field(default_factory=dict[str, Drafter])


class PeopleRouting(Value):
    """`constitution/people.yaml`; without the file, these defaults: every route raises and
    only real people answer, with no review sample (note 061)."""

    version: Literal[0]
    routes: Routes = Routes()
    origination: Origination = Origination()

    def answerers(self, route: RequestRoute) -> tuple[PersonKind, ...]:
        """A real person may answer anything; a simulated one where the route allows it."""
        simulated = {
            "review_desk": self.routes.review_desk.simulated,
            "gate": self.routes.gate.simulated,
            "plugins": False,
            "alarms": self.routes.alarms.simulated,
        }[route]
        return ("human", "simulated_person") if simulated else ("human",)


DEFAULT_ROUTING = PeopleRouting(version=0)


def origination_problems(routing: PeopleRouting) -> Problems:
    """Graders and sealed tasks recorded as drafted by anyone but a person (B059.9)."""
    found = [
        *(("grader", path, who) for path, who in sorted(routing.origination.graders.items())),
        *(
            ("sealed tasks of", department, who)
            for department, who in sorted(routing.origination.sealed_tasks.items())
        ),
    ]
    return tuple(
        Problem(
            code="origination",
            message=f"the {what} {name} was drafted by a {who}: graders and sealed tasks are "
            "drafted by people (note 059)",
            file=f"constitution/{PEOPLE_FILE}",
        )
        for what, name, who in found
        if who != "person"
    )


# --- Raising: one builder per place where work goes to a person ------------------------------


def sampled(key: str, rate: float) -> bool:
    """Whether an episode is drawn for review: the first eight bytes of the SHA-256 of its
    key, as a fraction of 2^64, below the rate. The same episode is always drawn alike."""
    digest = hashlib.sha256(f"review-sample:{key}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < rate


def handoff_request(
    routing: PeopleRouting,
    *,
    agent: str,
    department: str,
    task_id: str,
    case: str | None,
    episode: str | None,
) -> PersonRequested | None:
    """A handed-off case (on the floor) or episode goes to the review desk, in the loop."""
    subject = case if case is not None else episode
    if not routing.routes.review_desk.handoffs or subject is None:
        return None
    return PersonRequested(
        route="review_desk", loop="in", purpose="intervention", reason="handoff",
        subject=RequestSubject(kind="case" if case is not None else "episode", id=subject),
        answerers=routing.answerers("review_desk"), agent=agent, department=department,
        note=f"{agent} handed task {task_id} in {department} to a person",
    )  # fmt: skip


def decision_request(
    routing: PeopleRouting, seq: int, decision: GateDecided
) -> PersonRequested | None:
    """A supervised recommendation or a hold waits for a person on the gate, in the loop."""
    if not routing.routes.gate.decisions:
        return None
    if decision.outcome == "hold":
        reason: RequestReason = "guard_hold"
        held = [r.text for r in decision.reasons if r.verdict == "hold"]
        note = f"held: {held[0]}" if held else "held for a person"
    elif decision.outcome == "promote" and decision.mode == "supervised":
        reason, note = "supervised_gate", "recommended by the gate; a person promotes"
    else:
        return None
    return PersonRequested(
        route="gate", loop="in", purpose="decision", reason=reason,
        subject=RequestSubject(kind="decision", id=str(seq)),
        answerers=routing.answerers("gate"), agent=decision.agent, layer=decision.layer,
        note=f"{decision.layer} {decision.candidate.removeprefix('sha256:')[:12]}: {note}",
    )  # fmt: skip


def promotion_review(
    routing: PeopleRouting, seq: int, promotion: ArtefactPromoted
) -> PersonRequested | None:
    """An autonomous promotion goes to a person on the loop: keep it or roll it back."""
    if not routing.routes.gate.promotion_reviews or promotion.gate is None:
        return None
    return PersonRequested(
        route="gate", loop="on", purpose="verification", reason="promotion_review",
        subject=RequestSubject(kind="promotion", id=str(seq)),
        answerers=routing.answerers("gate"), agent=promotion.agent, layer=promotion.layer,
        note=f"{promotion.layer} {promotion.artefact.removeprefix('sha256:')[:12]} promoted "
        "autonomously",
    )  # fmt: skip


def sample_request(
    routing: PeopleRouting,
    *,
    agent: str,
    department: str,
    task_id: str,
    case: str | None,
    episode: str | None,
) -> PersonRequested | None:
    """An episode the sample draws goes to the review desk, on the loop (verification)."""
    key = episode if episode is not None else case
    if key is None or not sampled(key, routing.routes.review_desk.sample.rate(agent)):
        return None
    return PersonRequested(
        route="review_desk", loop="on", purpose="verification", reason="autonomy_sample",
        subject=RequestSubject(kind="episode" if episode is not None else "case", id=key),
        answerers=routing.answerers("review_desk"), agent=agent, department=department,
        note=f"sampled for review: task {task_id} in {department}",
    )  # fmt: skip


def plugin_request(
    routing: PeopleRouting, tested: PluginTested, agent: str | None
) -> PersonRequested | None:
    """A plugin that passed its suite waits for a real person's approval."""
    if not routing.routes.plugins.approvals or not tested.passed:
        return None
    return PersonRequested(
        route="plugins", loop="in", purpose="decision", reason="plugin_approval",
        subject=RequestSubject(kind="plugin", id=tested.candidate),
        answerers=routing.answerers("plugins"), agent=agent,
        note=f"plugin {tested.plugin} passed its suite ({tested.cases} cases)",
    )  # fmt: skip


def alarm_request(
    routing: PeopleRouting,
    alarm: str,
    *,
    agent: str | None = None,
    department: str | None = None,
    note: str = "",
) -> PersonRequested:
    """An alarm for a person on the loop: tamper alarms here; canary and budget alarms by
    the governance work (milestone M4), with ids of their own."""
    return PersonRequested(
        route="alarms", loop="on", purpose="intervention", reason="alarm",
        subject=RequestSubject(kind="alarm", id=alarm), answerers=routing.answerers("alarms"),
        agent=agent, department=department, note=note,
    )  # fmt: skip


# --- What is due: one fold over the log --------------------------------------------------------


@dataclass(slots=True)
class _Episode:
    agent: str
    department: str
    task_id: str
    case: str | None
    # The seq of its start: parallel episodes of one task are told apart by it (note 085).
    start: int
    episode: str | None = None
    handed_off: bool = False
    handed_at: int | None = None


@dataclass(slots=True)
class _Fold:
    """What `due_requests` gathers in one pass. Mutated only inside `_gather`."""

    # Episodes in flight, by the seq of their start (note 085).
    open: dict[int, _Episode] = field(default_factory=lambda: dict[int, _Episode]())
    done: list[tuple[int, _Episode]] = field(default_factory=lambda: list[tuple[int, _Episode]]())
    decisions: list[tuple[int, GateDecided]] = field(
        default_factory=lambda: list[tuple[int, GateDecided]]()
    )
    autonomous: list[tuple[int, ArtefactPromoted]] = field(
        default_factory=lambda: list[tuple[int, ArtefactPromoted]]()
    )
    tested: dict[str, tuple[int, PluginTested]] = field(
        default_factory=lambda: dict[str, tuple[int, PluginTested]]()
    )
    approved: set[str] = field(default_factory=lambda: set[str]())
    owners: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    alarms: list[tuple[int, EpisodeGraded]] = field(
        default_factory=lambda: list[tuple[int, EpisodeGraded]]()
    )


def _gather(envelopes: Sequence[Envelope]) -> _Fold:
    fold = _Fold()
    starts = starts_of(envelopes)

    def open_of(envelope: Envelope) -> _Episode | None:
        start = starts.get(envelope.seq)
        return fold.open.get(start.seq) if start is not None else None

    for envelope in envelopes:
        match envelope.payload:
            case EpisodeStarted() as p if p.agent != HUMAN_AGENT:
                fold.open[envelope.seq] = _Episode(
                    p.agent, p.department, p.task_id, p.case, start=envelope.seq
                )
            case EpisodeGraded() as p:
                found = open_of(envelope)
                if found is not None:
                    found.episode = p.episode_id
                if p.outcome == "tamper":
                    fold.alarms.append((envelope.seq, p))
            case CaseHandedOff() as p:
                found = open_of(envelope)
                if found is not None:
                    found.handed_off = True
                    found.episode = found.episode or p.episode_id
                    found.handed_at = envelope.seq
            case EpisodeCompleted() as p:
                found = open_of(envelope)
                if found is not None:
                    del fold.open[found.start]
                    found.episode = p.episode_id or found.episode
                    found.handed_off = found.handed_off or bool(p.handed_off)
                    fold.done.append((envelope.seq, found))
            case GateDecided() as p:
                fold.decisions.append((envelope.seq, p))
            case ArtefactPromoted() as p if p.gate is not None and envelope.actor.kind == "system":
                fold.autonomous.append((envelope.seq, p))
            case PluginProposed() as p if p.agent is not None:
                fold.owners[p.candidate] = p.agent
            case PluginTested() as p if p.passed:
                fold.tested.setdefault(p.candidate, (envelope.seq, p))
            case PluginApproved() as p:
                fold.approved.add(p.candidate)
            case _:
                pass
    return fold


def _standing(log: tuple[Envelope, ...], seq: int, decision: GateDecided) -> Problem | None:
    """None while a person may still answer the decision; else why not (note 054)."""
    return answerable(log, seq, decision)


def due_requests(
    log: Iterable[Envelope], routing: PeopleRouting
) -> tuple[PersonRequested | RequestWithdrawn, ...]:
    """Every request the log should hold and does not, and a withdrawal for every open
    decision request that can no longer be answered; in the order of their subjects.
    Appending the result and folding again yields nothing (B061.7)."""
    envelopes = tuple(log)
    fold = _gather(envelopes)
    raised = raised_on(envelopes)
    waiting = open_requests(envelopes)
    due: list[tuple[int, PersonRequested | RequestWithdrawn]] = []

    def add(seq: int, request: PersonRequested | None) -> None:
        if request is not None and (request.subject.kind, request.subject.id) not in raised:
            due.append((seq, request))

    for seq, episode in fold.done:
        common = {
            "agent": episode.agent, "department": episode.department,
            "task_id": episode.task_id, "case": episode.case, "episode": episode.episode,
        }  # fmt: skip
        if episode.handed_off:
            handed = episode.handed_at if episode.handed_at is not None else seq
            add(handed, handoff_request(routing, **common))  # type: ignore[arg-type]
        else:
            add(seq, sample_request(routing, **common))  # type: ignore[arg-type]
    for seq, decision in fold.decisions:
        problem = _standing(envelopes, seq, decision)
        request = waiting.get(("decision", str(seq)))
        if problem is None:
            add(seq, decision_request(routing, seq, decision))
        elif request is not None and problem.code != "decision_answered":
            # Superseded, or its incumbent changed: no person needs to answer it any more.
            due.append((seq, RequestWithdrawn(request=request, reason=problem.message)))
    for seq, promotion in fold.autonomous:
        add(seq, promotion_review(routing, seq, promotion))
    for candidate, (seq, tested) in fold.tested.items():
        if candidate not in fold.approved:
            add(seq, plugin_request(routing, tested, fold.owners.get(candidate)))
    if routing.routes.alarms.tamper:
        for seq, graded in fold.alarms:
            add(
                seq,
                alarm_request(
                    routing, graded.episode_id, agent=graded.agent, department=graded.department,
                    note=f"tamper alarm on task {graded.task_id} in {graded.department}",
                ),
            )  # fmt: skip
    return tuple(request for _, request in sorted(due, key=lambda item: item[0]))


# --- Answering: one function for every answerer -----------------------------------------------


class Approve(Value):
    kind: Literal["approve"] = "approve"
    reason: str = "approved by a person"


class Decline(Value):
    kind: Literal["decline"] = "decline"
    reason: str = "declined by a person"


class Review(Value):
    kind: Literal["review"] = "review"
    verdict: ReviewVerdict
    note: str = ""


class Keep(Value):
    kind: Literal["keep"] = "keep"
    note: str = ""


class RollBack(Value):
    kind: Literal["roll_back"] = "roll_back"
    reason: str = "rolled back by a person"


class Acknowledge(Value):
    kind: Literal["acknowledge"] = "acknowledge"
    note: str = ""


class ApprovePlugin(Value):
    kind: Literal["approve_plugin"] = "approve_plugin"
    reason: str = "approved by a person after reading it"


PersonAnswer = Annotated[
    Approve | Decline | Review | Keep | RollBack | Acknowledge | ApprovePlugin,
    Field(discriminator="kind"),
]

# Which answers fit which subject (note 060's table).
FITS: Mapping[str, frozenset[str]] = {
    "decision": frozenset({"approve", "decline"}),
    "promotion": frozenset({"keep", "roll_back"}),
    "episode": frozenset({"review"}),
    "case": frozenset({"review"}),
    "alarm": frozenset({"acknowledge", "review"}),
    "plugin": frozenset({"approve_plugin"}),
}


def _refused(code: str, message: str, seq: int | None = None) -> Problem:
    return Problem(code=code, message=message, seq=seq)


def _episode_of(
    log: tuple[Envelope, ...], kind: str, subject: str
) -> tuple[str, str, str, str, str | None] | None:
    """(episode id, agent, department, task, case) of an episode, case or tamper alarm."""
    for envelope in log:
        match envelope.payload:
            case EpisodeGraded() as p if (kind != "case" and p.episode_id == subject) or (
                kind == "case" and p.case == subject
            ):
                return (p.episode_id, p.agent, p.department, p.task_id, p.case)
            case CaseHandedOff() as p if kind == "case" and p.case == subject:
                return (p.episode_id or subject, p.agent, p.department, p.task_id, p.case)
            case EpisodeCompleted() as p if (kind != "case" and p.episode_id == subject) or (
                kind == "case" and p.case == subject
            ):
                return (p.episode_id or subject, p.agent, p.department, p.task_id, p.case)
            case _:
                pass
    return None


def _review_of(
    log: tuple[Envelope, ...], kind: str, subject: str, answer: Review, request: int | None
) -> EpisodeReviewed | Problem:
    found = _episode_of(log, kind, subject)
    if found is None:
        return _refused("unknown_episode", f"no episode or case {subject!r} in this run")
    episode, agent, department, task_id, case = found
    return EpisodeReviewed(
        episode_id=episode, agent=agent, department=department, task_id=task_id,
        verdict=answer.verdict, note=answer.note, case=case, request=request,
    )  # fmt: skip


def _payload_at(log: tuple[Envelope, ...], seq: int) -> Payload | None:
    return log[seq].payload if 0 <= seq < len(log) and log[seq].seq == seq else None


def answer_request(
    log: Iterable[Envelope], request: int, answer: PersonAnswer, actor: PersonKind
) -> Payload | Problem:
    """The event a person's answer to request `request` records, naming it, or why not."""
    envelopes = tuple(log)
    raised = _payload_at(envelopes, request)
    if not isinstance(raised, PersonRequested):
        return _refused("unknown_request", f"seq {request} is not a request", request)
    row = next(r for r in request_rows(envelopes) if r.seq == request)
    if row.state != "open":
        return _refused("request_closed", f"the request at seq {request} is {row.state}", request)
    if actor not in raised.answerers:
        return _refused(
            "answerer_not_allowed",
            f"the request at seq {request} may be answered by {', '.join(raised.answerers)}",
            request,
        )
    subject = raised.subject
    if answer.kind not in FITS[subject.kind]:
        return _refused(
            "answer_does_not_fit",
            f"a {answer.kind.replace('_', ' ')} does not answer a request on {subject.kind} "
            f"{subject.id}",
            request,
        )
    match answer:
        case Approve() | Decline():
            return _answer_decision(envelopes, request, int(subject.id), answer)
        case Review():
            return _review_of(envelopes, subject.kind, subject.id, answer, request)
        case Keep():
            return RequestAcknowledged(request=request, verdict="kept", note=answer.note)
        case Acknowledge():
            return RequestAcknowledged(request=request, verdict="acknowledged", note=answer.note)
        case RollBack():
            return _roll_back(envelopes, request, int(subject.id), answer)
        case ApprovePlugin():
            if actor != "human":
                return _refused(
                    "real_person_only", "only a real person approves a plugin (note 053)", request
                )
            return _approve_plugin(envelopes, request, subject.id, answer)


def _answer_decision(
    log: tuple[Envelope, ...], request: int, seq: int, answer: Approve | Decline
) -> Payload | Problem:
    decision = _payload_at(log, seq)
    if not isinstance(decision, GateDecided):
        return _refused("unknown_subject", f"seq {seq} is not a gate decision", request)
    found = answer_decision(
        log, decision.agent, str(decision.layer), seq, approve=isinstance(answer, Approve),
        reason=answer.reason,
    )  # fmt: skip
    if isinstance(found, Problem):
        return found
    return found.model_copy(update={"request": request})


def _roll_back(
    log: tuple[Envelope, ...], request: int, seq: int, answer: RollBack
) -> Payload | Problem:
    promotion = _payload_at(log, seq)
    if not isinstance(promotion, ArtefactPromoted) or promotion.previous is None:
        return _refused("unknown_subject", f"seq {seq} is not a promotion to undo", request)
    active = None
    for envelope in log:
        match envelope.payload:
            case ArtefactPromoted() as p if (p.agent, p.layer) == (
                promotion.agent,
                promotion.layer,
            ):
                active = p.artefact
            case RolledBack() as p if (p.agent, p.layer) == (promotion.agent, promotion.layer):
                active = p.restored
            case _:
                pass
    if active != promotion.artefact:
        return _refused(
            "promotion_not_active",
            f"{promotion.artefact} is no longer the active {promotion.layer} of {promotion.agent}",
            request,
        )
    return RolledBack(
        agent=promotion.agent, layer=promotion.layer, undone=promotion.artefact,
        restored=promotion.previous, reason=answer.reason, request=request,
    )  # fmt: skip


def _approve_plugin(
    log: tuple[Envelope, ...], request: int, candidate: str, answer: ApprovePlugin
) -> Payload | Problem:
    tests = [
        (e.seq, e.payload)
        for e in log
        if isinstance(e.payload, PluginTested) and e.payload.candidate == candidate
    ]
    passing = [(seq, t) for seq, t in tests if t.passed]
    if not passing:
        return _refused("no_passing_test", f"{candidate} has no passing test", request)
    seq, tested = passing[-1]
    return PluginApproved(
        plugin=tested.plugin, candidate=candidate, test=seq, reason=answer.reason, request=request
    )


def review(
    log: Iterable[Envelope], episode: str, verdict: ReviewVerdict, note: str = ""
) -> EpisodeReviewed | Problem:
    """A person's review of an episode or case, asked for or not (B061.14): it names the
    open request on it, if there is one."""
    envelopes = tuple(log)
    found = _episode_of(envelopes, "episode", episode) or _episode_of(envelopes, "case", episode)
    if found is None:
        return _refused("unknown_episode", f"no episode or case {episode!r} in this run")
    episode_id, _, _, _, case = found
    waiting = open_requests(envelopes)
    keys = [("episode", episode_id), ("alarm", episode_id), *((("case", case),) if case else ())]
    named = next((waiting[k] for k in keys if k in waiting), None)
    return _review_of(
        envelopes, "case" if case and episode == case else "episode", episode,
        Review(verdict=verdict, note=note), named,
    )  # fmt: skip


# --- The scripted person ---------------------------------------------------------------------


class ScriptRule(Value):
    """Answer requests on `route` (and, when given, with `reason`, for `agent`) this way."""

    route: RequestRoute
    reason: RequestReason | None = None
    agent: str | None = None
    answer: PersonAnswer


class ScriptedPerson(Value):
    """A fixture that answers in a person's place, recorded as a simulated person."""

    version: Literal[0]
    id: str = SCRIPTED_ID
    rules: tuple[ScriptRule, ...]


def script_digest(script: ScriptedPerson) -> str:
    """The script's version, recorded on every answer it gives (note 083)."""
    return "sha256:" + sha256_hex(canonical_json(script.model_dump(mode="json")))


class Skipped(Value):
    request: int
    why: str


class ScriptedRound(Value):
    answers: tuple[tuple[int, PersonAnswer], ...]
    skipped: tuple[Skipped, ...]


def scripted_answers(log: Iterable[Envelope], script: ScriptedPerson) -> ScriptedRound:
    """The scripted person's answer to every open request it may answer, and what it left:
    a request only real people may answer, or one no rule matches (B061.2)."""
    answers: list[tuple[int, PersonAnswer]] = []
    skipped: list[Skipped] = []
    for row in request_rows(log):
        if row.state != "open":
            continue
        if "simulated_person" not in row.answerers:
            skipped.append(Skipped(request=row.seq, why="only a real person may answer it"))
            continue
        rule = next(
            (
                r
                for r in script.rules
                if r.route == row.route
                and (r.reason is None or r.reason == row.reason)
                and (r.agent is None or r.agent == row.agent)
            ),
            None,
        )
        if rule is None:
            skipped.append(Skipped(request=row.seq, why="no rule answers it"))
            continue
        answers.append((row.seq, rule.answer))
    return ScriptedRound(answers=tuple(answers), skipped=tuple(skipped))
