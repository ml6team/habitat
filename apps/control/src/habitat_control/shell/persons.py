"""The simulated person in the stack (design notes 083 and 084): one tick over a run, the
attempts kept beside its log, the personas from the workspace, and the model call through
agentgateway.

The pure rules are `habitat_core.simulated`: what to answer next, what a persona reads, how
its answer is parsed. Every answer goes through `shell.people.answer_in_run`, the entry point
every answerer uses, so the log's own checks decide whether it stands: a request a real person
answered first refuses the simulated person's answer, and the attempt is `lost`.

Design note 103: each call sends the meter tag of the episode its request is about, so a run
pays for its simulated people; a call that meets the persona's key past its gateway budget is
not retried, its attempt is `gateway_budget`, and the tick stops.
"""

import fcntl
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx
import yaml
from habitat_core.domain import ModelEndpoint
from habitat_core.episodes import EpisodeArchive
from habitat_core.events import Actor, EpisodeStarted, Log, PanelAnswered
from habitat_core.floor_types import UsageTotals
from habitat_core.gateway import gateway_budget_spent, resolve_routes
from habitat_core.people import PeopleRouting, PersonAnswer, Skipped
from habitat_core.problems import Problem, Problems
from habitat_core.requests import request_rows
from habitat_core.simulated import (
    PERSONAS_DIR,
    Answerer,
    Attempt,
    AttemptOutcome,
    PanelSplitFound,
    PanelUnanimous,
    Persona,
    PersonaAnswerer,
    PersonRequest,
    Task,
    actor_of,
    failures,
    needed_trace,
    panel_family_problems,
    panel_of,
    panel_outcome,
    person_request,
    persona_problems,
    plan,
    verdict,
    verdict_word,
    view_of,
)
from habitat_core.traces import METER_HEADER
from habitat_core.workspace import Route, Workspace
from pydantic import ValidationError

from habitat_control.ports import EventStore
from habitat_control.shell.meter import episode_tag
from habitat_control.shell.people import (
    RoutingError,
    Store,
    answer_in_run,
    load_routing,
    raise_due,
)
from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import log_held, run_archives, run_at, run_log, stores_at

ATTEMPTS = Path("people") / "attempts.jsonl"
# One call per request; a local model answering a long view may take a while.
CALL_TIMEOUT_S = 300.0


# Note 122 §3: the actor that records a panel's split.
PANEL = Actor(kind="system", id="panel")


class PersonaError(Exception):
    """The workspace's personas do not load, or name a persona it lacks."""


# --- Personas from the workspace (note 084) --------------------------------------------------


def personas_dir(root: Path) -> Path:
    return root / PERSONAS_DIR


@dataclass(frozen=True, slots=True)
class PersonaFiles:
    personas: tuple[Persona, ...]
    problems: Problems


def read_personas(root: Path, workspace: Workspace) -> PersonaFiles | None:
    """Every persona file of the workspace; none when it has no personas directory."""
    directory = personas_dir(root)
    if not directory.is_dir():
        return None
    found: list[Persona] = []
    problems: list[Problem] = []
    for path in sorted(directory.glob("*.yaml")):
        where = f"{PERSONAS_DIR}/{path.name}"
        try:
            data: object = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as error:
            problems.append(Problem(code="invalid_yaml", message=str(error)[:200], file=where))
            continue
        parsed = persona_problems(path.name, data, workspace.models.roles)
        if isinstance(parsed, Persona):
            found.append(parsed)
        else:
            problems.extend(parsed)
    try:
        routing = load_routing(root / workspace.habitat.constitution)
    except RoutingError as error:
        problems.append(Problem(code="invalid_routing", message=str(error)[:300]))
    else:
        # Note 122 §3: a panel reaches outside the judges' family where the rule applies.
        problems.extend(panel_family_problems(workspace.models, tuple(found), routing))
    return PersonaFiles(personas=tuple(found), problems=tuple(problems))


def check_lines(root: Path, workspace: Workspace) -> tuple[bool, tuple[str, ...]]:
    """`habitat person check`, and its stage in `habitat validate` (B084.1)."""
    found = read_personas(root, workspace)
    if found is None:
        return True, ("ok    personas (none: no personas/, no simulated person in model mode)",)
    if found.problems:
        return False, (*(p.render() for p in found.problems), "FAIL  personas")
    return True, (f"ok    personas ({', '.join(p.name for p in found.personas)})",)


def route_of(workspace: Workspace, profile: str, role: str) -> Route | None:
    """The route the profile maps a role to, for the persona's digest."""
    routes = resolve_routes(workspace.models, profile)
    if isinstance(routes, tuple):
        return None
    pattern = routes.get(role)
    return None if pattern is None else workspace.models.profiles[profile][pattern]


def chosen_personas(root: Path, workspace: Workspace, names: Sequence[str]) -> tuple[Persona, ...]:
    """The named personas, or every one the workspace has when none is named."""
    found = read_personas(root, workspace)
    if found is None:
        raise PersonaError(f"the workspace has no {PERSONAS_DIR}/: no persona to answer as")
    if found.problems:
        raise PersonaError("; ".join(p.render() for p in found.problems))
    if not names:
        return found.personas
    by_name = {p.name: p for p in found.personas}
    missing = [n for n in names if n not in by_name]
    if missing:
        raise PersonaError(f"no persona {', '.join(missing)} in {PERSONAS_DIR}/")
    return tuple(by_name[n] for n in names)


# --- Attempts beside the log (note 083) ------------------------------------------------------


def read_attempts(run_dir: Path) -> tuple[Attempt, ...]:
    path = run_dir / ATTEMPTS
    if not path.is_file():
        return ()
    found: list[Attempt] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            found.append(Attempt.model_validate_json(line))
        except ValidationError:
            continue  # a line cut by a crash says nothing about an attempt
    return tuple(found)


def record_attempt(run_dir: Path, attempt: Attempt) -> None:
    path = run_dir / ATTEMPTS
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(attempt.model_dump_json() + "\n")
        handle.flush()


# --- The model call (note 084) -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Reply:
    text: str
    usage: UsageTotals | None = None


@dataclass(frozen=True, slots=True)
class BudgetSpent:
    """The gateway refused the call: the persona's key is past its budget (note 103 §6)."""

    text: str


Complete = Callable[[PersonRequest], Reply | BudgetSpent | str]


def request_tag(log: Log, run: str, request: int) -> str:
    """The meter tag a call about `request` sends (note 103 §1): the tag of the episode the
    request is about, in the work the episode ran for; else the run's `people` work."""
    row = next((r for r in request_rows(log) if r.seq == request), None)
    if row is None or row.subject.kind != "episode":
        return episode_tag(run, "people")
    episode = row.subject.id
    started = next(
        (
            e.payload
            for e in log
            if isinstance(e.payload, EpisodeStarted) and e.payload.episode_id == episode
        ),
        None,
    )
    work = (started.round if started is not None else None) or "play"
    return episode_tag(run, work, episode)


def _chat_target(endpoint: ModelEndpoint) -> tuple[str, str]:
    """(URL, model name) of an OpenAI-compatible chat completion for a LiteLLM-style endpoint:
    through the gateway the role is the model; Ollama directly serves `/v1` beside its API."""
    provider, _, model = endpoint.model.partition("/")
    base = endpoint.base_url.rstrip("/")
    if provider == "ollama_chat":
        return f"{base}/v1/chat/completions", model
    return f"{base}/chat/completions", model


def chat(
    endpoint: ModelEndpoint, request: PersonRequest, client: httpx.Client
) -> Reply | BudgetSpent | str:
    """One chat completion; the reply's text and usage, a spent gateway budget, or why there
    is none (`unreachable`). The request's meter tag is sent with it."""
    url, model = _chat_target(endpoint)
    params = {
        k: v
        for k, v in endpoint.params.items()
        if k in ("temperature", "max_tokens", "reasoning_effort")
    }
    body = {
        "model": model,
        "messages": [m.model_dump(mode="json") for m in request.messages],
        **params,
    }
    headers = {"authorization": f"Bearer {endpoint.api_key}"} if endpoint.api_key else {}
    if request.meter is not None:
        headers[METER_HEADER] = request.meter
    try:
        response = client.post(url, json=body, headers=headers)
    except httpx.HTTPError as error:
        return f"the model is unreachable: {type(error).__name__}"
    if gateway_budget_spent(response.status_code, response.text):
        return BudgetSpent(
            f"{request.role}'s key is past its gateway budget: {response.text[:200]}"
        )
    if response.status_code != 200:
        return f"the model answered {response.status_code}: {response.text[:200]}"
    try:
        data: object = response.json()
        text: object = cast(dict[str, list[dict[str, dict[str, object]]]], data)["choices"][0][
            "message"
        ]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        return "the model's reply is not a chat completion"
    if not isinstance(text, str):
        return "the model's reply holds no text"
    return Reply(text=text, usage=_usage(cast(dict[str, object], data).get("usage")))


def _count(value: object) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _usage(found: object) -> UsageTotals | None:
    """The OpenAI-shaped usage: prompt (with its cached part) and completion tokens."""
    if not isinstance(found, dict):
        return None
    usage = cast(dict[str, object], found)
    details = usage.get("prompt_tokens_details")
    cached = (
        cast(dict[str, object], details).get("cached_tokens") if isinstance(details, dict) else 0
    )
    return UsageTotals(
        calls=1,
        input_tokens=_count(usage.get("prompt_tokens")),
        cached_input_tokens=_count(cached),
        output_tokens=_count(usage.get("completion_tokens")),
    )


def model_complete(
    endpoints: Mapping[str, ModelEndpoint], client: Callable[[], httpx.Client] | None = None
) -> Complete:
    """Answers each request on its persona's role endpoint (the gateway, with the role's key)."""
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(CALL_TIMEOUT_S, connect=10)))

    def complete(request: PersonRequest) -> Reply | BudgetSpent | str:
        endpoint = endpoints.get(request.role)
        if endpoint is None:
            return f"no endpoint for {request.role}"
        with connect() as http:
            return chat(endpoint, request, http)

    return complete


# --- One tick over a run (note 083) ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Mind:
    """What model mode needs beyond the plan: the personas, the call, and the department
    policies a view shows."""

    personas: Mapping[str, Persona]
    complete: Complete
    policies: Callable[[], Mapping[str, str]] = lambda: {}
    # Design note 093: the profile the calls run on, recorded with each attempt's role so the
    # attempts file can be priced.
    profile: str | None = None


@dataclass(slots=True)
class TickReport:
    answered: list[tuple[int, int, str]] = field(
        default_factory=lambda: list[tuple[int, int, str]]()
    )
    lost: list[int] = field(default_factory=lambda: list[int]())
    failed: list[tuple[int, AttemptOutcome, str]] = field(
        default_factory=lambda: list[tuple[int, AttemptOutcome, str]]()
    )
    skipped: tuple[Skipped, ...] = ()
    held: bool = False
    missing: bool = False


def _archives(run_dir: Path, digest: str | None) -> dict[str, EpisodeArchive]:
    """The archive by its digest among the run's (`run_dir` is the address of a run of the
    store, design note 150 §8); none when it is absent or does not read."""
    if digest is None:
        return {}
    try:
        found = run_archives(*run_at(run_dir)).read(digest)
    except StoreError:
        return {}
    return {} if found is None else {digest: found}


def _model_answer(
    store: Store, run_dir: Path, task: Task, mind: Mind
) -> tuple[PersonAnswer | None, AttemptOutcome, str, UsageTotals | None]:
    """The persona's answer, or the outcome and reason of an attempt that gave none."""
    log = store.read()
    if not any(r.seq == task.request and r.state == "open" for r in request_rows(log)):
        # Answered or withdrawn since the plan was read: no call for a closed request.
        return None, "lost", "answered or withdrawn first", None
    persona = mind.personas.get(task.persona or "")
    if persona is None:
        return None, "refused", f"no persona {task.persona!r}", None
    view = view_of(log, task.request, _archives(run_dir, needed_trace(log, task.request)),
                   mind.policies())  # fmt: skip
    if isinstance(view, Problem):
        return None, "refused", view.message, None
    asked = person_request(persona, task.digest, view).model_copy(
        update={"meter": request_tag(log, run_dir.name, task.request)}
    )
    reply = mind.complete(asked)
    if isinstance(reply, BudgetSpent):
        return None, "gateway_budget", reply.text, None
    if isinstance(reply, str):
        return None, "unreachable", reply, None
    kind = view.subject.split(" ", 1)[0]
    parsed = verdict(reply.text, kind)
    if isinstance(parsed, str):
        return None, "unparsed", parsed, reply.usage
    return parsed, "answered", "", reply.usage


def _panel(answerer: Answerer, store: Store, request: int) -> tuple[str, ...]:
    """The panel on the request's route: its members' persona names; none for a script."""
    if not isinstance(answerer, PersonaAnswerer):
        return ()
    row = next((r for r in request_rows(store.read()) if r.seq == request), None)
    if row is None:
        return ()
    return tuple(v.persona.name for v in panel_of(answerer.voices, row.route))


def _panel_answer(
    store: Store, task: Task, answer: PersonAnswer, members: Sequence[str], routing: PeopleRouting
) -> int:
    """Record a panel member's answer (note 122 §3), then apply the panel's outcome once every
    member has answered: the agreed answer under the first member's actor, or the split, never
    a vote. The seq of the member's recorded answer."""
    note = getattr(answer, "note", "") or getattr(answer, "reason", "") or ""
    store.append(
        PanelAnswered(request=task.request, verdict=verdict_word(answer), note=note),
        actor_of(task),
        datetime.now(UTC),
    )
    seq = store.read()[-1].seq
    match panel_outcome(store.read(), task.request, members):
        case PanelUnanimous(answer=agreed, actor=first):
            answer_in_run(store, task.request, agreed, first, routing)
        case PanelSplitFound(split=split):
            store.append(split, PANEL, datetime.now(UTC))
        case None:
            pass
    return seq


def tick(
    run_dir: Path,
    store: Store,
    answerer: Answerer,
    routing: PeopleRouting,
    mind: Mind | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    stop: Callable[[], bool] = lambda: False,
) -> TickReport:
    """Raise what is due in the run, then answer every request the plan gives this answerer,
    each through the one entry point, until asked to stop; every attempt is kept beside the
    log. `run_dir` is the run's address, its stores and name (design note 150 §8); the
    attempts are kept in it on every store, as the meter's records are."""
    report = TickReport()
    stores, run = run_at(run_dir)
    if stores.runs.log(run) is None:
        report.missing = True
        return report
    if log_held(stores, run):
        report.held = True
        return report
    raise_due(store, routing)
    planned = plan(store.read(), answerer, failures(read_attempts(run_dir)))
    report.skipped = planned.skipped
    for task in planned.tasks:
        if stop():
            break
        usage: UsageTotals | None = None
        role: str | None = None
        profile: str | None = None
        if task.answer is not None:
            answer: PersonAnswer | None = task.answer
            outcome: AttemptOutcome = "answered"
            reason = ""
        elif mind is None:
            answer, outcome, reason = None, "refused", "model mode without a model"
        else:
            answer, outcome, reason, usage = _model_answer(store, run_dir, task, mind)
            persona = mind.personas.get(task.persona or "")
            role = persona.role if persona is not None else None
            profile = mind.profile
        seq: int | None = None
        members = _panel(answerer, store, task.request)
        if answer is not None and len(members) > 1:
            seq = _panel_answer(store, task, answer, members, routing)
        elif answer is not None:
            result = answer_in_run(store, task.request, answer, actor_of(task), routing)
            if isinstance(result, int):
                seq = result
            else:
                still_open = any(
                    r.seq == task.request and r.state == "open" for r in request_rows(store.read())
                )
                outcome, reason = ("refused", result) if still_open else ("lost", result)
        record_attempt(
            run_dir,
            Attempt(
                request=task.request, answerer=task.answerer, digest=task.digest,
                outcome=outcome, reason=reason, seq=seq, usage=usage, at=now(),
                role=role, profile=profile,
            ),
        )  # fmt: skip
        if seq is not None:
            report.answered.append((task.request, seq, task.answerer))
        elif outcome == "lost":
            report.lost.append(task.request)
        else:
            report.failed.append((task.request, outcome, reason))
        if outcome == "gateway_budget":
            break  # B103.5: no further call on a spent key in this tick
    return report


def budget_stop(run_dir: Path, since: datetime) -> str | None:
    """B103.5: the simulated person's last call since `since` that met a spent gateway
    budget, for the run it serves to stop on; none when there was none."""
    spent = [a for a in read_attempts(run_dir) if a.outcome == "gateway_budget" and a.at >= since]
    if not spent:
        return None
    last = spent[-1]
    return f"the simulated person's model call ({last.role or last.answerer}): {last.reason}"


def store_for(data_dir: Path, run: str) -> EventStore:
    """The run's log in the store `HABITAT_STORE` names at `data_dir` (design note 150 §8)."""
    return run_log(stores_at(data_dir), run)


def policies_from(fetch: Callable[[], Mapping[str, str]]) -> Callable[[], Mapping[str, str]]:
    """Department policies for views, fetched once they can be; none until then."""
    cache: dict[str, str] = {}

    def policies() -> Mapping[str, str]:
        if not cache:
            try:
                cache.update(fetch())
            except (httpx.HTTPError, ValueError, KeyError, OSError):
                return {}
        return cache

    return policies
