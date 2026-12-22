"""The simulated person: what it answers next, who it plays, what it reads and how its answers
are read (design notes 083 and 084). Pure.

In the lab a simulated person answers requests in a person's place, on the routes the
constitution lets it answer, through the entry point every answerer uses. It answers from a
scripted person's fixture (note 061) or as a persona: a workspace file naming its model role,
the routes it answers and its prompt. Each answer carries the version that gave it, the
script's or the persona's digest, on its actor. A model's answer that is not a verdict the
subject allows is no answer: the request stays open and the attempt is recorded as failed.
"""

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Annotated, Literal, cast

from pydantic import AwareDatetime, Field, ValidationError, field_validator

from .canonical import canonical_json, sha256_hex
from .domain import Value
from .episode_starts import episode_key, starts_of
from .episodes import EpisodeArchive, Usage
from .events import (
    Actor,
    ArtefactPromoted,
    CaseHandedOff,
    Envelope,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    GateDecided,
    PanelAnswered,
    PanelSplit,
    RequestRoute,
)
from .floor_types import UsageTotals
from .gate import PairedSummary
from .judging import clip, judge_view
from .people import (
    Acknowledge,
    Approve,
    Decline,
    Keep,
    PeopleRouting,
    PersonAnswer,
    Review,
    RollBack,
    ScriptedPerson,
    ScriptRule,
    Skipped,
)
from .problems import Problem, Problems
from .requests import RequestRow, request_rows
from .roles import is_role
from .roles import resolve as resolve_pattern
from .workspace import ModelsManifest, Route

PERSONAS_DIR = "personas"
# The prompt frame's version: part of every persona's digest (note 084).
FRAME_VERSION = 1
# Attempts that failed under one digest before a request is left for a real person (note 083).
FAIL_LIMIT = 3
SEALED_SPLIT = "test"

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]


# --- Attempts (note 083) ---------------------------------------------------------------------

# Design note 103: `gateway_budget` is a call that met the persona's key past its gateway
# budget: never retried in the tick, and it interrupts a layers run the person serves.
AttemptOutcome = Literal["answered", "lost", "refused", "unparsed", "unreachable", "gateway_budget"]
# Only the simulated person's own failures count toward the limit: a race lost to another
# answer, or a model that did not answer, says nothing about the request.
COUNTED: frozenset[str] = frozenset({"refused", "unparsed"})


def _none(value: object) -> bool:
    """Fields added to an attempt line are omitted when unset (note 093)."""
    return value is None


class Attempt(Value):
    """One attempt on a request, kept beside the run's log (`<run>/people/attempts.jsonl`)."""

    request: int = Field(ge=0)
    answerer: str
    digest: str
    outcome: AttemptOutcome
    reason: str = ""
    # The answer's seq in the log, when it was recorded.
    seq: int | None = Field(default=None, ge=0)
    # The model's usage, in model mode.
    usage: UsageTotals | None = None
    at: AwareDatetime
    # Added for v1 (design note 093): in model mode, the persona's model role and the profile
    # the call ran on, so its tokens can be priced; omitted when unset.
    role: str | None = Field(default=None, exclude_if=_none)
    profile: str | None = Field(default=None, exclude_if=_none)


def attempt_usage(attempt: Attempt) -> Usage | None:
    """The tokens one attempt's model call used, on the persona's role (note 093); none when no
    model was called. An attempt recorded before roles were is kept under its answerer, which
    no profile prices."""
    used = attempt.usage
    if used is None:
        return None
    return Usage(
        role=attempt.role or attempt.answerer,
        calls=used.calls,
        input_tokens=used.input_tokens,
        cached_input_tokens=used.cached_input_tokens,
        output_tokens=used.output_tokens,
    )


def failures(attempts: Iterable[Attempt]) -> dict[tuple[int, str], int]:
    """Failed attempts per request and digest."""
    found: dict[tuple[int, str], int] = {}
    for attempt in attempts:
        if attempt.outcome in COUNTED:
            key = (attempt.request, attempt.digest)
            found[key] = found.get(key, 0) + 1
    return found


# --- Personas (note 084) ---------------------------------------------------------------------


class Persona(Value):
    """`personas/<name>.yaml`: who a simulated person plays, the routes it answers, its model
    role and its prompt. Disclosed with the workspace."""

    version: Literal[0]
    name: Identifier
    title: str = Field(min_length=1)
    role: str
    routes: tuple[RequestRoute, ...] = Field(min_length=1)
    prompt: str

    @field_validator("role")
    @classmethod
    def _person_role(cls, role: str) -> str:
        # The role grammar's `person.<name>` family (note 070).
        if not (is_role(role) and role.startswith("person.")):
            raise ValueError(f"{role!r} is not a person.* model role")
        return role

    @field_validator("routes")
    @classmethod
    def _routes(cls, routes: tuple[RequestRoute, ...]) -> tuple[RequestRoute, ...]:
        if "plugins" in routes:
            raise ValueError("only real people approve plugins: a persona never answers them")
        if len(set(routes)) != len(routes):
            raise ValueError("a route is named twice")
        return routes

    @field_validator("prompt")
    @classmethod
    def _prompt(cls, prompt: str) -> str:
        if not prompt.strip():
            raise ValueError("a persona's prompt says who it plays; it is empty")
        return prompt

    @property
    def actor_id(self) -> str:
        return f"person.{self.name}"


def _invalid(file: str, error: ValidationError) -> Problems:
    return tuple(
        Problem(
            code="invalid_field",
            message=item["msg"],
            file=file,
            path=".".join(str(part) for part in item["loc"]) or None,
        )
        for item in error.errors(include_input=False, include_url=False)
    )


def persona_problems(file: str, data: object, roles: Iterable[str]) -> Persona | Problems:
    """One persona file, `personas/<stem>.yaml`, parsed and checked against the declared roles
    (B084.1)."""
    where = f"{PERSONAS_DIR}/{file}"
    try:
        persona = Persona.model_validate(data)
    except ValidationError as error:
        return _invalid(where, error)
    stem = file.rsplit(".", 1)[0]
    problems: list[Problem] = []
    if persona.name != stem:
        problems.append(
            Problem(
                code="persona_name",
                message=f"the persona is named {persona.name!r}; its file says {stem!r}",
                file=where,
                path="name",
            )
        )
    if persona.role != persona.actor_id:
        problems.append(
            Problem(
                code="persona_role",
                message=(
                    f"persona {persona.name!r} runs on {persona.role!r}: each persona has its own "
                    f"role, {persona.actor_id!r} (note 122 §3)"
                ),
                file=where,
                path="role",
            )
        )
    if persona.role not in set(roles):
        problems.append(
            Problem(
                code="undeclared_role",
                message=f"person role {persona.role!r} is not declared in models.yaml",
                file=where,
                path="role",
            )
        )
    return tuple(problems) if problems else persona


def persona_digest(persona: Persona, route: Route | None) -> str:
    """The frame's version, the persona and the route its role runs on, hashed (B084.7)."""
    body = {
        "frame": FRAME_VERSION,
        "persona": persona.model_dump(mode="json"),
        "route": None if route is None else route.model_dump(mode="json"),
    }
    return "sha256:" + sha256_hex(canonical_json(body))


# --- What the simulated person answers next (note 083) --------------------------------------


class ScriptAnswerer(Value):
    """The scripted person: answers from its fixture's rules (note 061)."""

    script: ScriptedPerson
    digest: str


class Voice(Value):
    """A persona with its digest under the profile it runs on."""

    persona: Persona
    digest: str


class PersonaAnswerer(Value):
    """Personas answering through their model roles (note 084)."""

    voices: tuple[Voice, ...] = Field(min_length=1)


Answerer = ScriptAnswerer | PersonaAnswerer


class Task(Value):
    """A request to answer: who answers it, with which digest, and the scripted answer (none
    in model mode, where the persona's model answers)."""

    request: int
    answerer: str
    digest: str
    persona: str | None = None
    answer: PersonAnswer | None = None


class PersonPlan(Value):
    tasks: tuple[Task, ...]
    skipped: tuple[Skipped, ...]


def actor_of(task: Task) -> Actor:
    return Actor(kind="simulated_person", id=task.answerer, digest=task.digest)


def _rule_for(script: ScriptedPerson, row: RequestRow) -> ScriptRule | None:
    return next(
        (
            r
            for r in script.rules
            if r.route == row.route
            and (r.reason is None or r.reason == row.reason)
            and (r.agent is None or r.agent == row.agent)
        ),
        None,
    )


def _splits(envelopes: Sequence[Envelope]) -> Callable[[Envelope], str | None]:
    """The split of the start each episode event belongs to (note 085): its own start when one
    is open, else the last start of its agent, department and case or task, as before."""
    starts = starts_of(envelopes)
    by_event: dict[int, str] = {}
    last_of_key: dict[tuple[str, str, str], str] = {}
    for envelope in envelopes:
        match envelope.payload:
            case EpisodeStarted() as p:
                last_of_key[episode_key(p.agent, p.department, p.task_id, p.case)] = p.split
            case EpisodeGraded() | EpisodeCompleted() | CaseHandedOff() as p:
                start = starts.get(envelope.seq)
                split = (
                    start.payload.split
                    if start is not None and isinstance(start.payload, EpisodeStarted)
                    else last_of_key.get(episode_key(p.agent, p.department, p.task_id, p.case))
                )
                if split is not None:
                    by_event[envelope.seq] = split
            case _:
                pass
    return lambda envelope: by_event.get(envelope.seq)


def sealed_subjects(log: Iterable[Envelope]) -> frozenset[str]:
    """Episode and case ids whose start names the sealed split (B083.3, B085.3)."""
    envelopes = tuple(log)
    split_of = _splits(envelopes)
    found: set[str] = set()
    for envelope in envelopes:
        match envelope.payload:
            case EpisodeGraded() | EpisodeCompleted() | CaseHandedOff() as p:
                if split_of(envelope) == SEALED_SPLIT:
                    found.update(i for i in (p.episode_id, p.case) if i is not None)
            case _:
                pass
    return frozenset(found)


def panel_of(voices: Iterable[Voice], route: str) -> tuple[Voice, ...]:
    """The panel on a request route (note 122 §3): every persona that answers it, by name."""
    return tuple(
        sorted((v for v in voices if route in v.persona.routes), key=lambda v: v.persona.name)
    )


def _who(
    answerer: Answerer, row: RequestRow, answered: frozenset[str] = frozenset()
) -> Task | tuple[Task, ...] | str:
    """The task (a panel's: one per member yet to answer) for a request this answerer
    answers, or why it does not; `answered` are the panel members who have."""
    match answerer:
        case ScriptAnswerer(script=script, digest=digest):
            rule = _rule_for(script, row)
            if rule is None:
                return "no rule answers it"
            return Task(request=row.seq, answerer=script.id, digest=digest, answer=rule.answer)
        case PersonaAnswerer(voices=voices):
            chosen = panel_of(voices, row.route)
            if not chosen:
                return f"no persona answers the {row.route} route"
            waiting = [v for v in chosen if v.persona.actor_id not in answered]
            if not waiting:
                return "every panel member has answered"
            return tuple(
                Task(
                    request=row.seq, answerer=v.persona.actor_id, digest=v.digest,
                    persona=v.persona.name,
                )
                for v in waiting
            )  # fmt: skip


def plan(
    log: Iterable[Envelope],
    answerer: Answerer,
    failed: Mapping[tuple[int, str], int],
    limit: int = FAIL_LIMIT,
) -> PersonPlan:
    """What the simulated person answers next: every open request it may answer, in the order
    raised, and why it leaves the others (B083.1, B083.3, B083.4, B084.8)."""
    envelopes = tuple(log)
    sealed = sealed_subjects(envelopes)
    split = {e.payload.request for e in envelopes if isinstance(e.payload, PanelSplit)}
    answered: dict[int, frozenset[str]] = {}
    for envelope in envelopes:
        if isinstance(envelope.payload, PanelAnswered):
            seq = envelope.payload.request
            answered[seq] = answered.get(seq, frozenset()) | {envelope.actor.id}
    tasks: list[Task] = []
    skipped: list[Skipped] = []
    for row in request_rows(envelopes):
        if row.state != "open":
            continue
        if "simulated_person" not in row.answerers:
            skipped.append(Skipped(request=row.seq, why="only a real person may answer it"))
            continue
        if row.subject.id in sealed and row.subject.kind in ("episode", "case", "alarm"):
            skipped.append(
                Skipped(request=row.seq, why="sealed episodes stay in the grader's zone")
            )
            continue
        if row.seq in split:
            skipped.append(
                Skipped(request=row.seq, why="the panel split: left for a real person, no vote")
            )
            continue
        found = _who(answerer, row, answered.get(row.seq, frozenset()))
        if isinstance(found, str):
            skipped.append(Skipped(request=row.seq, why=found))
            continue
        for task in found if isinstance(found, tuple) else (found,):
            count = failed.get((row.seq, task.digest), 0)
            if count >= limit:
                skipped.append(
                    Skipped(
                        request=row.seq,
                        why=f"left for a real person: {count} attempts failed under "
                        f"{task.digest.removeprefix('sha256:')[:12]}",
                    )
                )
                continue
            tasks.append(task)
    return PersonPlan(tasks=tuple(tasks), skipped=tuple(skipped))


# --- What it reads (note 084) ------------------------------------------------------------------

VERDICTS: Mapping[str, tuple[str, ...]] = {
    "episode": ("ok", "rework", "grade_wrong"),
    "case": ("ok", "rework", "grade_wrong"),
    "decision": ("approve", "decline"),
    "promotion": ("keep", "roll_back"),
    "alarm": ("acknowledge", "rework"),
    "plugin": (),
}
MEANINGS: Mapping[str, str] = {
    "ok": "the work stands as it was done",
    "rework": "a person had to step in or redo the work",
    "grade_wrong": "the grader's verdict on this episode is wrong",
    "approve": "promote the candidate: it becomes the active version",
    "decline": "keep the active version; the candidate does not go live",
    "keep": "the promotion holds up; it stays",
    "roll_back": "undo the promotion: the previous version is restored",
    "acknowledge": "you looked into it and let the work stand",
}
ROUTE_WORDS: Mapping[str, str] = {
    "review_desk": "the review desk",
    "gate": "the promotion gate",
    "plugins": "plugin approval",
    "alarms": "an alarm",
}
REASON_WORDS: Mapping[str, str] = {
    "handoff": "an agent handed the case to a person",
    "supervised_gate": "the gate recommends a candidate and a person promotes",
    "guard_hold": "a guard held the gate's decision for a person",
    "autonomy_sample": "the episode was drawn in the review sample",
    "promotion_review": "a candidate was promoted without a person, for review",
    "plugin_approval": "a plugin passed its suite",
    "alarm": "an alarm was raised",
}


class PersonView(Value):
    """What the simulated person reads for one request, and the verdicts it may give."""

    request: int
    route: RequestRoute
    reason: str
    subject: str
    verdicts: tuple[str, ...]
    lines: tuple[str, ...]


class EpisodeFacts(Value):
    """An episode or case as the log records it."""

    episode_id: str | None
    agent: str
    department: str
    task_id: str
    case: str | None
    split: str
    outcome: str | None
    passed: bool | None
    handed_off: bool
    trajectory: str | None


def episode_facts(log: Iterable[Envelope], kind: str, subject: str) -> EpisodeFacts | None:
    """The episode an `episode` or `alarm` subject names by its id, or a `case` by its case."""
    envelopes = tuple(log)
    split_of = _splits(envelopes)
    found: EpisodeFacts | None = None
    for envelope in envelopes:
        p = envelope.payload
        if not isinstance(p, EpisodeGraded | EpisodeCompleted | CaseHandedOff):
            continue
        named = p.case if kind == "case" else p.episode_id
        if named != subject:
            continue
        base = found or EpisodeFacts(
            episode_id=p.episode_id, agent=p.agent, department=p.department,
            task_id=p.task_id, case=p.case,
            split=split_of(envelope) or "free_play",
            outcome=None, passed=None, handed_off=False, trajectory=None,
        )  # fmt: skip
        if isinstance(p, EpisodeGraded):
            found = base.model_copy(
                update={
                    "outcome": p.outcome,
                    "trajectory": p.trajectory,
                    "episode_id": p.episode_id,
                }
            )
        elif isinstance(p, CaseHandedOff):
            found = base.model_copy(
                update={"handed_off": True, "episode_id": base.episode_id or p.episode_id}
            )
        else:
            found = base.model_copy(
                update={
                    "passed": p.passed,
                    "handed_off": base.handed_off or bool(p.handed_off),
                    "episode_id": base.episode_id or p.episode_id,
                }
            )
    return found


def needed_trace(log: Iterable[Envelope], request: int) -> str | None:
    """The archive digest a request's view reads, if its subject is a graded episode."""
    rows = {r.seq: r for r in request_rows(log)}
    row = rows.get(request)
    if row is None or row.subject.kind not in ("episode", "case", "alarm"):
        return None
    facts = episode_facts(log, row.subject.kind, row.subject.id)
    return None if facts is None else facts.trajectory


def _request_lines(row: RequestRow) -> tuple[str, ...]:
    loop = "in the loop: the work waits" if row.loop == "in" else "on the loop: the work goes on"
    note = f" Note: {row.note}" if row.note else ""
    return (
        f"The request: {ROUTE_WORDS[row.route]}, {loop}. Why: "
        f"{REASON_WORDS.get(row.reason, row.reason)} ({row.reason}).{note}",
    )


def _episode_lines(
    facts: EpisodeFacts, archive: EpisodeArchive | None, policy: str
) -> tuple[str, ...]:
    case = f", case {facts.case}" if facts.case else ""
    if facts.outcome is not None:
        graded = facts.outcome
    elif facts.passed is not None:
        graded = "pass" if facts.passed else "fail"
    else:
        graded = "not recorded"
    head = (
        f"Agent {facts.agent} in {facts.department}, task {facts.task_id}{case}.",
        f"The grader's verdict: {graded}.",
        f"Handed off to a person: {'yes' if facts.handed_off else 'no'}.",
        "",
        "Policy:",
        policy or "(no policy)",
        "",
        "Conversation:",
    )
    if archive is None:
        return (*head, "(no conversation was recorded for this episode)")
    seen = judge_view(archive, policy, "free_play")
    return (
        *head,
        *(seen.conversation or ("(no conversation)",)),
        "",
        f"The conversation ended: {seen.termination}.",
    )


def _short(artefact: str) -> str:
    return artefact.removeprefix("sha256:")[:12]


def _summary_line(label: str, summary: PairedSummary) -> str:
    return (
        f"{label}: candidate {summary.candidate.rate:.0%} against {summary.incumbent.rate:.0%} "
        f"over {summary.n} tasks x {summary.repeats}, gain {summary.diff:+.3f} "
        f"[{summary.low:+.3f}, {summary.high:+.3f}]; handoffs {summary.candidate.handoff_rate:.0%} "
        f"against {summary.incumbent.handoff_rate:.0%}; tokens per episode "
        f"{summary.candidate.tokens:,.0f} against {summary.incumbent.tokens:,.0f}."
    )


def _decision_lines(decision: GateDecided) -> tuple[str, ...]:
    validation, sealed = decision.validation, decision.sealed
    return (
        f"Agent: {decision.agent}. Layer: {decision.layer}.",
        f"Candidate {_short(decision.candidate)} against the active {_short(decision.incumbent)}.",
        f"The gate's outcome: {decision.outcome}, {decision.mode}.",
        "Its reasons:",
        *(f"- {r.verdict} {r.rule}: {r.text}" for r in decision.reasons),
        *(() if validation is None else (_summary_line("Validation", validation),)),
        *(() if sealed is None else (_summary_line("Sealed", sealed.pooled),)),
    )


def _payload_at(log: tuple[Envelope, ...], seq: int) -> object:
    return log[seq].payload if 0 <= seq < len(log) and log[seq].seq == seq else None


def view_of(
    log: Iterable[Envelope],
    request: int,
    archives: Mapping[str, EpisodeArchive],
    policies: Mapping[str, str],
) -> PersonView | Problem:
    """What the simulated person reads for a request (B084.3, B084.5, B084.6): a trace the log
    names that the archive lacks gives no view."""
    envelopes = tuple(log)
    row = next((r for r in request_rows(envelopes) if r.seq == request), None)
    if row is None:
        return Problem(code="unknown_request", message=f"seq {request} is not a request")
    kind, subject = row.subject.kind, row.subject.id
    verdicts = VERDICTS[kind]
    if not verdicts:
        return Problem(code="real_person_only", message=f"a {kind} is a real person's to answer")
    lines: tuple[str, ...]
    if kind in ("episode", "case", "alarm"):
        facts = episode_facts(envelopes, kind, subject)
        if facts is None:
            return Problem(code="unknown_episode", message=f"no episode or case {subject!r}")
        if facts.split == SEALED_SPLIT:
            return Problem(code="sealed", message="sealed episodes stay in the grader's zone")
        archive = None
        if facts.trajectory is not None:
            archive = archives.get(facts.trajectory)
            if archive is None:
                return Problem(
                    code="missing_trace",
                    message=f"the trace {facts.trajectory} is not in the run's archive",
                )
        lines = _episode_lines(facts, archive, policies.get(facts.department, ""))
    elif kind == "decision":
        decision = _payload_at(envelopes, int(subject))
        if not isinstance(decision, GateDecided):
            return Problem(code="unknown_subject", message=f"seq {subject} is not a decision")
        lines = _decision_lines(decision)
    else:
        promotion = _payload_at(envelopes, int(subject))
        if not isinstance(promotion, ArtefactPromoted) or promotion.gate is None:
            return Problem(code="unknown_subject", message=f"seq {subject} is not a promotion")
        decision = _payload_at(envelopes, promotion.gate)
        previous = _short(promotion.previous) if promotion.previous else "none"
        lines = (
            f"Promoted without a person: {_short(promotion.artefact)} replaced {previous} as "
            f"{promotion.agent}'s {promotion.layer}.",
            *(_decision_lines(decision) if isinstance(decision, GateDecided) else ()),
        )
    return PersonView(
        request=request, route=row.route, reason=row.reason, subject=f"{kind} {subject}",
        verdicts=verdicts, lines=(*_request_lines(row), *lines),
    )  # fmt: skip


def view_text(view: PersonView) -> str:
    return "\n".join(view.lines)


# --- The request and the verdict (note 084) ---------------------------------------------------


class PersonMessage(Value):
    role: Literal["system", "user"]
    content: str


class PersonRequest(Value):
    """The two messages a persona's model receives, and whose answer they ask for; `meter` is
    the meter tag the call sends (design note 103), the tag of the episode the request is
    about. Omitted when unset."""

    persona: str
    digest: str
    role: str
    messages: tuple[PersonMessage, ...]
    meter: str | None = Field(default=None, exclude_if=_none)


def person_frame(persona: Persona, view: PersonView) -> str:
    """The persona's prompt, then what the request is and how to answer. No braces."""
    verdicts = "\n".join(f"- {v}: {MEANINGS[v]}" for v in view.verdicts)
    return (
        f"{persona.prompt.strip()}\n\n"
        "In this lab you answer, in a person's place, one request that was routed to a person: "
        f"{ROUTE_WORDS[view.route]}, about the {view.subject}. Your answer is recorded as a "
        "simulated person's and is counted apart from real people's answers.\n\n"
        "Read what the request is about and answer as this person would. The verdicts you may "
        f"give:\n{verdicts}\n\n"
        "Answer with one JSON object and nothing else. It has two keys: verdict, one of "
        f"{', '.join(view.verdicts)}, and note, one to three sentences on why, citing what "
        "you read."
    )


def person_request(persona: Persona, digest: str, view: PersonView) -> PersonRequest:
    return PersonRequest(
        persona=persona.name,
        digest=digest,
        role=persona.role,
        messages=(
            PersonMessage(role="system", content=person_frame(persona, view)),
            PersonMessage(role="user", content=view_text(view)),
        ),
    )


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def _json_object(text: str) -> dict[str, object] | None:
    candidates = [m.group(1) for m in _FENCE.finditer(text)]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            found: object = json.loads(candidate.strip())
        except ValueError:
            continue
        if isinstance(found, dict):
            # JSON object keys are strings.
            return cast(dict[str, object], found)
    return None


def answer_of(word: str, note: str, kind: str) -> PersonAnswer:
    """The entry point's answer for a verdict the subject allows (B084.9)."""
    match word:
        case "approve":
            return Approve(reason=note) if note else Approve()
        case "decline":
            return Decline(reason=note) if note else Decline()
        case "keep":
            return Keep(note=note)
        case "roll_back":
            return RollBack(reason=note) if note else RollBack()
        case "acknowledge":
            return Acknowledge(note=note)
        case "ok" | "rework" | "grade_wrong":
            return Review(verdict=word, note=note)
        case _:
            raise ValueError(f"{word!r} is not a verdict on a {kind}")


def _article(kind: str) -> str:
    return "an" if kind[0] in "aeiou" else "a"


def verdict(text: str, kind: str) -> PersonAnswer | str:
    """The answer a model's text gives to a request on a `kind` subject, or the reason it gives
    none (B084.2). Never a verdict the text does not contain (B084.4)."""
    found = _json_object(text)
    if found is None:
        return "the answer holds no JSON object"
    word = found.get("verdict")
    if not isinstance(word, str) or not word:
        return "the answer holds no verdict"
    if word not in VERDICTS[kind]:
        return f"{word!r} is not a verdict on {_article(kind)} {kind}"
    note = found.get("note")
    return answer_of(word, clip(note.strip()) if isinstance(note, str) else "", kind)


# --- Panels across families (note 122 §3) ------------------------------------------------------


class PanelUnanimous(Value):
    """Every member answered alike: the answer, applied under the first member's actor."""

    answer: PersonAnswer
    actor: Actor


class PanelSplitFound(Value):
    """The members answered differently: the split to record, never resolved by a vote."""

    split: PanelSplit


PanelOutcome = PanelUnanimous | PanelSplitFound | None


def verdict_word(answer: PersonAnswer) -> str:
    """One word per answer, for comparing panel members: a review's verdict, else its kind."""
    return answer.verdict if isinstance(answer, Review) else answer.kind


def panel_outcome(log: Iterable[Envelope], request: int, members: Sequence[str]) -> PanelOutcome:
    """B122.7, B122.8: once every member (persona names) has answered an open request, its
    verdict when they agree, or the split when they do not; none while one has not answered,
    after a split, or once the request is closed."""
    envelopes = tuple(log)
    row = next((r for r in request_rows(envelopes) if r.seq == request), None)
    if row is None or row.state != "open":
        return None
    if any(isinstance(e.payload, PanelSplit) and e.payload.request == request for e in envelopes):
        return None
    latest: dict[str, Envelope] = {}
    for envelope in envelopes:
        if isinstance(envelope.payload, PanelAnswered) and envelope.payload.request == request:
            latest[envelope.actor.id] = envelope
    ids = [f"person.{m}" for m in sorted(members)]
    if any(i not in latest for i in ids):
        return None
    words = {i.removeprefix("person."): cast(PanelAnswered, latest[i].payload).verdict for i in ids}
    if len(set(words.values())) > 1:
        return PanelSplitFound(split=PanelSplit(request=request, verdicts=words))
    first = latest[ids[0]]
    said = cast(PanelAnswered, first.payload)
    kind = row.subject.kind
    return PanelUnanimous(answer=answer_of(said.verdict, said.note, kind), actor=first.actor)


def panel_family_problems(
    models: ModelsManifest, personas: Sequence[Persona], routing: PeopleRouting
) -> Problems:
    """B122.6, B122.21: on every profile whose judges' route declares a family, each judge
    route and each persona route a simulated request route reaches declares one, and each
    such route's panel has a member outside the judges' families."""
    problems: list[Problem] = []
    judges = tuple(r for r in models.roles if r.startswith("judge."))
    simulated = sorted(
        {r for p in personas for r in p.routes if "simulated_person" in routing.answerers(r)}
    )
    for profile, table in sorted(models.profiles.items()):

        def route_of(role: str, table: Mapping[str, Route] = table) -> Route | None:
            found = resolve_pattern(role, tuple(table))
            return table[found] if found is not None else None

        judge_routes = [(j, route_of(j)) for j in judges]
        families = {r.family for _, r in judge_routes if r is not None and r.family is not None}
        if not families:
            continue  # B122.21: the rule applies where the judges declare a family
        where = f"profiles.{profile}"
        for role, route in judge_routes:
            if route is not None and route.family is None:
                problems.append(_no_family(profile, role, where))
        for request_route in simulated:
            panel = [p for p in personas if request_route in p.routes]
            if not panel:
                continue
            outside = False
            for member in panel:
                route = route_of(member.role)
                if route is None or route.family is None:
                    problems.append(_no_family(profile, member.role, where))
                elif route.family not in families:
                    outside = True
            if not outside and all(
                (r := route_of(m.role)) is not None and r.family is not None for m in panel
            ):
                problems.append(
                    Problem(
                        code="panel_family",
                        message=(
                            f"profile {profile!r}: the panel on the {request_route} route "
                            f"({', '.join(sorted(m.name for m in panel))}) is entirely in the "
                            f"judges' family ({', '.join(sorted(families))}); at least one "
                            "member comes from another (note 122 §3)"
                        ),
                        file="models.yaml",
                        path=where,
                    )
                )
    return tuple(problems)


def _no_family(profile: str, role: str, where: str) -> Problem:
    return Problem(
        code="no_family",
        message=(
            f"profile {profile!r}: role {role!r} routes to a model without a family, where the "
            "family rule applies (note 122 §3)"
        ),
        file="models.yaml",
        path=where,
    )
