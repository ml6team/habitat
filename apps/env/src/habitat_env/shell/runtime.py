"""Live sessions: the runtime's mutable shell around pure session values (design notes 013
and 026).

One `Live` per session holds the current `Session` value, the environment state, the
customer, the variant's rules component, and a condition that wakes long-polls whenever the
transcript changes. Pack code is synchronous, so steps, customer replies and sandbox calls
run in worker threads.
"""

import asyncio
import contextlib
import functools
import hmac
import inspect
import logging
import random
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Final, Literal, Protocol, cast

import anyio
import anyio.to_thread
from habitat_core.canonical import canonical_json
from habitat_core.diff import StateChange, diff_json
from habitat_core.domain import (
    CounterpartReply,
    CustomerBrief,
    EnvState,
    Message,
    ModelEndpoint,
    NativeSplit,
    Split,
    TaskRef,
    ToolCall,
    ToolResult,
    ToolSpec,
    Turn,
    Value,
)
from habitat_core.environment import EnvVariant, Hook, is_base, variant_id
from habitat_core.episodes import Effect, EpisodeRecord, Termination
from habitat_core.gateway import gateway_budget_spent
from habitat_core.journeys import Journey
from habitat_core.pacing import Backoff, wait
from habitat_core.splits import SplitLock, open_tasks, split_of
from habitat_core.triage import TRANSFER as TEAM_PROCESS
from habitat_core.triage import Process
from habitat_sdk.packs import Department
from habitat_sdk.protocols import (
    Briefed,
    Counterpart,
    EnvironmentPack,
    Folding,
    Journeys,
    Layouts,
    Overwritable,
    Processes,
    Retrievable,
    Roles,
)
from pydantic import Field, JsonValue

from habitat_env.core import hooks
from habitat_env.core import session as core
from habitat_env.core.binding import UNATTESTED, Caller, admit_caller
from habitat_env.core.hooks import Component
from habitat_env.core.pools import PoolListing, TaskSets, listing
from habitat_env.core.session import Limits, Session
from habitat_env.core.team import (
    HAND_OVER,
    HAND_OVER_SPEC,
    Seat,
    TeamRequest,
    hand_over,
    seat_processes,
    team_section,
)
from habitat_env.shell.components import ComponentHost

log = logging.getLogger("habitat.env")

DELTA_LIMIT = 20
CounterpartChoice = Literal["simulator", "replay", "human", "none"]


class NotFoundError(Exception):
    pass


class ForbiddenError(Exception):
    pass


# D14: how many closed sessions' ids the runtime remembers, oldest forgotten first.
CLOSED_REMEMBERED = 10_000


class EndedError(Exception):
    pass


class InvalidVariantError(Exception):
    """The variant cannot run here: a bad match, an unreachable start, no sandbox."""


class Offer(Value):
    """What a department's sessions offer the agent under one retrieval choice (design note
    065): the variant applied (none: the department's own setup), the variants its pack
    offers, the agent-side tool names and the length of the policy text."""

    department: str
    retrieval: str | None
    retrievals: tuple[str, ...]
    tools: tuple[str, ...]
    policy_chars: int


class Visit(Value):
    """Design note 127: a journey's visit. The customer's seat holds the customer's agent, given
    the notes it wrote on earlier visits; when the session closes it writes the next one."""

    notes: str = ""


class SessionRequest(Value):
    department: str
    task_id: str
    seed: int = 0
    counterpart: CounterpartChoice = "simulator"
    customer_model: ModelEndpoint | None = None
    limits: Limits = Field(default_factory=Limits)
    # Design note 026: a variant of a train task, and the exposed mode (principle 2, arm B).
    environment: EnvVariant | None = None
    component_writes: Literal["refuse", "apply"] = "refuse"
    # Design note 041: a harness profile's retrieval variant; applied where the department's
    # pack offers variants, ignored elsewhere, refused when the pack does not offer it.
    retrieval: str | None = None
    # Design note 076: the agent whose tool calls, attested by the gateway, the session takes.
    agent: str | None = None
    # Design note 127: a journey's visit, for a simulated customer whose pack takes notes.
    visit: Visit | None = None
    # Design note 133: the department's team plays the conversation, its front desk first.
    team: TeamRequest | None = None


class SeatRequest(Value):
    """Design note 143 (B143.6): one seat of a department's team, asked for without a
    session: the replay screen asks a seat with what the seat reads."""

    team: TeamRequest
    agent: str
    task_id: str


class SessionOpened(Value):
    session_id: str
    department: str
    policy: str
    tools: tuple[ToolSpec, ...]
    transcript: tuple[Turn, ...]
    ended: bool
    termination: Termination | None
    # Design note 044: the department's processes, the labels triage chooses from.
    processes: tuple[Process, ...] = ()
    # Design note 133: in a team session, the agent seated now; its policy and tools above.
    agent: str | None = None


class Exchange(Value):
    turns: tuple[Turn, ...]
    ended: bool
    termination: Termination | None


class CustomerInput(Value):
    content: str | None = None
    tool: str | None = None
    arguments: dict[str, JsonValue] = Field(default_factory=dict)


@dataclass
class Live:
    session: Session
    state: EnvState
    department: Department
    customer: Counterpart | None
    agent_tools: frozenset[str]
    customer_tools: frozenset[str]
    component: Component | None = None
    exposed: bool = False
    changed: asyncio.Condition = field(default_factory=asyncio.Condition)
    busy: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Design note 069: how the customer's turn backs off when its model answers 429.
    retry: Backoff | None = None
    # Design note 127: a journey's visit, whose customer writes a handover note at the close.
    visit: bool = False
    # Design note 133: a team session's roles by agent; empty outside a team.
    seats: dict[str, Seat] = field(default_factory=dict[str, Seat])


class HandsOver(Protocol):
    """A customer that writes a journey's handover note (design note 127 §4)."""

    def handover_note(self, transcript: tuple[Turn, ...]) -> CounterpartReply: ...


CONNECTION_ERRORS = frozenset(
    {"APIConnectionError", "APITimeoutError", "ConnectError", "ReadError", "RemoteProtocolError"}
)


def budget_spent(error: BaseException) -> bool:
    """The gateway's answer to a key past its budget, HTTP 429 naming the exceeded budget, as
    LiteLLM and the OpenAI client report it, here or in a cause (design note 103)."""
    found: BaseException | None = error
    while found is not None:
        if gateway_budget_spent(getattr(found, "status_code", None), str(found)):
            return True
        found = found.__cause__ or found.__context__
    return False


# Throttled, and (design note 130) a gateway or server briefly unavailable: 502, 503, 504.
TRANSIENT_STATUSES: Final = frozenset({429, 502, 503, 504})


def unavailable(error: BaseException) -> bool:
    """HTTP 429, or a connection that failed before any answer, as LiteLLM and the OpenAI
    client report them (LiteLLM names some failed connections internal server errors), here
    or in a cause: the infrastructure's, never the customer's (note 069). A key past its
    gateway budget is not: it is never retried (note 103)."""
    if budget_spent(error):
        return False
    found: BaseException | None = error
    while found is not None:
        if (
            getattr(found, "status_code", None) in TRANSIENT_STATUSES
            or type(found).__name__ in CONNECTION_ERRORS
            or "Connection error" in str(found)
        ):
            return True
        found = found.__cause__ or found.__context__
    return False


def throttled_answer(error: BaseException) -> bool:
    """HTTP 429 here or in a cause: what the customer's usage counts as throttled (note 093),
    as the rollout counts it; a failed connection is retried but not counted."""
    found: BaseException | None = error
    while found is not None:
        if getattr(found, "status_code", None) == 429:
            return True
        found = found.__cause__ or found.__context__
    return False


def failed_ending(error: BaseException) -> Termination:
    """How a customer whose model call failed ends the session: a key past its gateway budget
    is its own stop (note 103), a model that stayed throttled or unreachable the
    infrastructure's (note 069), anything else the customer's."""
    if budget_spent(error):
        return "counterpart_budget"
    return "counterpart_unavailable" if unavailable(error) else "counterpart_error"


def without_library_retries(model: ModelEndpoint | None) -> ModelEndpoint | None:
    """With a backoff, the runtime retries a throttled customer itself (note 069)."""
    if model is None or model.retry is None:
        return model
    return model.model_copy(update={"params": {**model.params, "num_retries": 0}})


def seeded(model: ModelEndpoint | None, seed: int) -> ModelEndpoint | None:
    """Design note 132 §3: the customer samples with the session's seed, so a repeat is
    another customer and the same seed the same customer for every configuration, until the
    agents' turns differ (B132.4)."""
    if model is None:
        return None
    return model.model_copy(update={"params": {**model.params, "seed": seed}})


def department_processes(department: Department) -> tuple[Process, ...]:
    """The pack's processes, or none when it does not declare the capability (note 044)."""
    env = department.environment
    return env.processes() if isinstance(env, Processes) else ()


def team_seats(
    department: Department, env: EnvironmentPack, team: TeamRequest, task_id: str
) -> dict[str, Seat]:
    """Each role's seat (B133.1, B143.3 to B143.6): its policy (the pack's slice with what it
    can and cannot do, naming its colleagues, then the team section), its tools (its own, the
    transfer every seat holds, the hand-over) and the processes its triage offers. A team the
    pack cannot scope, or that leaves one of the department's processes but the transfer
    unowned, is refused (B133.2, note 143 decision 14)."""
    if not isinstance(env, Roles) or not isinstance(env, Processes):
        raise InvalidVariantError(f"the {department.id} pack cannot scope a team's roles")
    if team.role(team.front) is None:
        raise InvalidVariantError(f"the front desk {team.front!r} is not one of the roles")
    catalogue = env.processes()
    owned = {TEAM_PROCESS, *(p for r in team.roles for p in r.processes)}
    unowned = sorted(p.label for p in catalogue if p.label not in owned)
    if unowned:
        raise InvalidVariantError(f"no role owns {', '.join(unowned)}")
    specs = {t.name: t for t in env.tools(task_id) if t.side == "agent"}
    seats: dict[str, Seat] = {}
    for role in team.roles:
        colleagues = {r.agent: r.processes for r in team.roles if r.agent != role.agent}
        policy = env.role_policy(role.processes, colleagues)
        seats[role.agent] = Seat(
            agent=role.agent,
            title=role.title,
            policy=policy + "\n" + team_section(team, role.agent, catalogue),
            tools=(
                *(specs[n] for n in env.role_tools(task_id, role.processes)),
                HAND_OVER_SPEC,
            ),
            processes=seat_processes(catalogue, role.processes),
        )
    return seats


def serves(department: Department, task_id: str) -> bool:
    """A catalogue task, or one the pack serves by its id from its other task sets (design
    note 104): a pool task opens as a catalogue task does."""
    env = department.environment
    if task_id in {t.id for t in env.catalogue()}:
        return True
    return isinstance(env, TaskSets) and env.serves(task_id)


def takes(counterpart: object, parameter: str) -> bool:
    """Whether a pack's `counterpart` accepts a parameter: a variant's customer `style` (note
    122 §4), a journey's handover `notes` (note 127)."""
    try:
        return parameter in inspect.signature(counterpart).parameters  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def takes_style(counterpart: object) -> bool:
    """Whether a pack's `counterpart` accepts a variant's customer style (note 122 §4)."""
    try:
        return "style" in inspect.signature(counterpart).parameters  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


class Runtime:
    def __init__(
        self,
        departments: Mapping[str, Department],
        split_lock: SplitLock | None,
        sealed_token: str | None,
        components: ComponentHost | None = None,
        allow_exposed: bool = False,
        gateway_token: str | None = None,
        handoff_tools: frozenset[str] = frozenset(),
    ) -> None:
        self.departments = departments
        self.split_lock = split_lock
        self.sealed_token = sealed_token
        self.components = components
        self.allow_exposed = allow_exposed
        # Design note 076: the gateway's credential; without it no session binds to an agent.
        self.gateway_token = gateway_token
        # Note 013, amendment of 21 Oct 2026: `reward.yaml`'s handoff tools; after a successful
        # one the agent's next words end a simulated conversation.
        self.handoff_tools = handoff_tools
        self.sessions: dict[str, Live] = {}
        # D14 (design note 159 §8): a session leaves `sessions` when it is closed. Its id is
        # remembered, so a late message or call is still refused as ended, not as unknown.
        self.closed: dict[str, None] = {}
        # Departments rebuilt on a retrieval variant, built once each (design note 041).
        self.retrievals: dict[tuple[str, str], Department] = {}

    # -- tasks -----------------------------------------------------------------------------

    def department(self, department_id: str) -> Department:
        found = self.departments.get(department_id)
        if found is None:
            raise NotFoundError(f"no department {department_id!r}")
        return found

    def is_sealed(self, department: Department, task_id: str) -> bool:
        """A sealed task, or one derived from a sealed task (`<base>~p...`, note 117's
        one-customer set): a derived task inherits its base's seal."""
        base = task_id.split("~", 1)[0]
        if self.split_lock is not None:
            return "test" in (
                split_of(self.split_lock, department.id, task_id),
                split_of(self.split_lock, department.id, base),
            )
        native = {t.id: t.native_split for t in department.environment.catalogue()}
        return "test" in (native.get(task_id), native.get(base))

    def journey(self, department_id: str, task_id: str) -> Journey:
        """A journey's visits (note 127), from a journeys department's catalogue."""
        env = self.department(department_id).environment
        if not isinstance(env, Journeys):
            raise NotFoundError(f"{department_id} serves no journeys")
        try:
            return env.journey(task_id)
        except KeyError as error:
            raise NotFoundError(f"{department_id} has no journey {task_id!r}") from error

    def journey_listing(
        self, department_id: str, company: str | None, form: str, layout: str | None = None
    ) -> tuple[tuple[str, str], ...]:
        """A journeys source's listing (note 119 amendment of 21 Oct 2026): the journeys, each
        with its template as case type, or one company's steps, as base or one-customer tasks,
        with the company as case type; a step's task once, in the journeys' order. Design note
        143 §2: with `layout`, that layout's journeys only, in its scenarios' order."""
        env = self.department(department_id).environment
        if not isinstance(env, Journeys):
            raise NotFoundError(f"{department_id} serves no journeys")
        if layout is not None:
            if not isinstance(env, Layouts):
                raise NotFoundError(f"{department_id} lays out no journeys")
            try:
                chosen = env.layout(layout)
            except KeyError as error:
                raise NotFoundError(f"{department_id} has no layout {layout!r}") from error
        else:
            chosen = tuple(env.journey(task.id) for task in env.catalogue())
        found: dict[str, str] = {}
        for journey in chosen:
            task = journey
            if company is None:
                found.setdefault(task.id, journey.template)
                continue
            for step in journey.steps:
                if step.company == company:
                    task_id = step.task if form == "principal" else step.task.split("~", 1)[0]
                    found.setdefault(task_id, company)
        return tuple(found.items())

    def task_ref(self, department: Department, task_id: str) -> TaskRef:
        """A task's split. A task outside the catalogue, a pool's (design note 104), is a
        held-out evaluation task, with or without a lock: never a train task, so no variant,
        brief or state shape is served for it."""
        native: dict[str, NativeSplit | None] = {
            t.id: t.native_split for t in department.environment.catalogue()
        }
        split: Split
        if task_id not in native:
            split = "evaluation"
        elif self.split_lock is not None:
            split = split_of(self.split_lock, department.id, task_id) or "free_play"
        else:
            split = native[task_id] or "train"
        return TaskRef(id=task_id, department=department.id, split=split)

    def tasks(
        self, department_id: str, split: Literal["train", "validation"]
    ) -> tuple[TaskRef, ...]:
        department = self.department(department_id)
        if self.split_lock is not None:
            ids = open_tasks(self.split_lock, department.id, split)
        elif split == "train":
            ids = tuple(
                t.id for t in department.environment.catalogue() if t.native_split != "test"
            )
        else:
            ids = ()
        return tuple(TaskRef(id=i, department=department.id, split=split) for i in ids)

    def pool(self, department_id: str, task_set: str) -> PoolListing:
        """B104.7: a task set's tasks outside the catalogue, ids and case types only. B104.3:
        a set the department's pack does not have is not found, naming it (note 104)."""
        department = self.department(department_id)
        env = department.environment
        if not isinstance(env, TaskSets) or task_set not in env.task_sets():
            raise NotFoundError(f"{department.id}'s pack has no task set {task_set!r}")
        return listing(department.id, task_set, env.pool(task_set))

    def brief(self, department_id: str, task_id: str) -> CustomerBrief:
        """The customer's brief for a train task only (design note 034, B034.4)."""
        department = self.department(department_id)
        if task_id not in {t.id for t in department.environment.catalogue()}:
            raise NotFoundError(f"{department.id} has no task {task_id!r}")
        if self.task_ref(department, task_id).split != "train":
            raise ForbiddenError("briefs are served for train tasks only")
        environment = department.environment
        if not isinstance(environment, Briefed):
            raise NotFoundError(f"the {department.id} pack has no customer briefs")
        return environment.brief(task_id)

    def agent_tool_specs(self, department_id: str, session_id: str | None) -> tuple[ToolSpec, ...]:
        department = self.department(department_id)
        live = self.sessions.get(session_id) if session_id else None
        if live is not None and live.department.id == department_id and live.seats:
            # Design note 133: a team session offers the seated role's tools.
            return live.seats[live.session.seats[-1]].tools
        if live is not None and live.department.id == department_id:
            # The session's own environment: a retrieval variant offers its own tools.
            department, task_id = live.department, live.session.task.id
        else:
            task_id = department.environment.catalogue()[0].id
        listed = tuple(t for t in department.environment.tools(task_id) if t.side == "agent")
        if live is None and isinstance(department.environment, Roles):
            # Design note 133: a listing for no session (the gateway's) names `hand_over` too,
            # which only a team session takes.
            return (*listed, HAND_OVER_SPEC)
        return listed

    def offer(self, department_id: str, retrieval: str | None) -> Offer:
        """B065.8: what a session would offer the agent under `retrieval`, before any opens;
        a variant the pack does not offer is refused as at session open (B041.6)."""
        base = self.department(department_id)
        env = base.environment
        offered = tuple(env.retrievals()) if isinstance(env, Retrievable) else ()
        found = self._retrieval(base, retrieval)
        task_id = found.environment.catalogue()[0].id
        return Offer(
            department=department_id,
            retrieval=retrieval if found is not base else None,
            retrievals=offered,
            tools=tuple(
                sorted(t.name for t in found.environment.tools(task_id) if t.side == "agent")
            ),
            policy_chars=len(found.environment.policy()),
        )

    def customer_tool_specs(self, session_id: str) -> tuple[ToolSpec, ...]:
        live = self.live(session_id)
        tools = live.department.environment.tools(live.session.task.id)
        return tuple(t for t in tools if t.side == "customer")

    # -- sessions --------------------------------------------------------------------------

    def live(self, session_id: str) -> Live:
        found = self.sessions.get(session_id)
        if found is None:
            if session_id in self.closed:
                raise EndedError(f"session {session_id} is closed")
            raise NotFoundError(f"no session {session_id!r}")
        return found

    def _retrieval(self, department: Department, name: str | None) -> Department:
        """B041.6: the department on the chosen retrieval variant, or as it is when its pack
        offers none; a variant the pack does not offer is refused."""
        env = department.environment
        if name is None or not isinstance(env, Retrievable):
            return department
        offered = env.retrievals()
        if not offered:
            return department
        if name not in offered:
            raise InvalidVariantError(
                f"{department.id} offers the retrieval variants {', '.join(offered)}, not {name!r}"
            )
        key = (department.id, name)
        if key not in self.retrievals:
            self.retrievals[key] = replace(department, environment=env.with_retrieval(name))
        return self.retrievals[key]

    async def open(self, request: SessionRequest, token: str | None) -> SessionOpened:
        base_department = self.department(request.department)
        department = await anyio.to_thread.run_sync(
            self._retrieval, base_department, request.retrieval
        )
        chosen = request.retrieval if department is not base_department else None
        env = department.environment
        # Design note 104: a pool task by its id too; finding one may load its task set.
        if not await anyio.to_thread.run_sync(serves, department, request.task_id):
            raise NotFoundError(f"{department.id} has no task {request.task_id!r}")
        if self.is_sealed(department, request.task_id) and not (
            self.sealed_token is not None
            and token is not None
            and hmac.compare_digest(token, self.sealed_token)
        ):
            log.warning("sealed session refused: department=%s", department.id)
            raise ForbiddenError("sealed tasks open only with the gate's token")
        if request.agent is not None and self.gateway_token is None:
            raise ForbiddenError(
                "this runtime cannot bind a session to an agent: it holds no gateway credential"
            )
        variant = self._variant(request, department)
        if request.component_writes == "apply" and not self.allow_exposed:
            raise ForbiddenError("this runtime does not let component writes apply")
        state = await anyio.to_thread.run_sync(env.reset, request.task_id, request.seed)
        base = state.digest
        if variant is not None:
            state = await anyio.to_thread.run_sync(self._setup, department, state, variant)
        component, load_error = await self._load(variant)
        tools = await anyio.to_thread.run_sync(env.tools, request.task_id)
        customer: Counterpart | None = None
        kind: Literal["simulator", "human", "replay", "none"] = request.counterpart
        if request.counterpart in ("simulator", "replay"):
            style = variant.customer.style if variant is not None else None
            # Checked by `_variant`: a styled variant reaches only a counterpart taking a style.
            factory = cast(Callable[..., Counterpart], department.module.counterpart)
            extra: dict[str, str] = {"style": style} if style is not None else {}
            if request.visit is not None:
                if not takes(factory, "notes"):
                    raise InvalidVariantError(
                        f"the {department.id} pack's customer takes no handover notes: a "
                        "journey's visit needs one that does (note 127)"
                    )
                extra["notes"] = request.visit.notes
            build = functools.partial(factory, **extra) if extra else factory
            customer = await anyio.to_thread.run_sync(
                build,
                env,
                request.task_id,
                seeded(without_library_retries(request.customer_model), request.seed),
            )
            kind = customer.kind
        # Design note 093: a simulated customer's model calls are counted on its role.
        customer_role = (
            request.customer_model.role
            if kind == "simulator" and request.customer_model is not None
            else None
        )
        session = core.open_session(
            session_id=uuid.uuid4().hex,
            task=self.task_ref(department, request.task_id),
            pack=env.name,
            domain=env.domain,
            seed=request.seed,
            counterpart=kind,
            customer_model=request.customer_model.model if request.customer_model else None,
            initial=state.digest,
            limits=request.limits,
            environment=variant_id(variant) if variant else None,
            base=base if variant else None,
            setup=variant.setup if variant else (),
            patience=variant.customer.patience if variant else None,
            retrieval=chosen,
            agent=request.agent,
            customer_role=customer_role,
        )
        if load_error is not None:
            session = core.component_failed(session, f"load: {load_error}")
        seats = self._seats(department, env, request) if request.team is not None else {}
        if request.team is not None:
            # Design note 143 (B143.7): the record names what each seat could do.
            held = {agent: tuple(t.name for t in seat.tools) for agent, seat in seats.items()}
            session = session.model_copy(
                update={"seats": (request.team.front,), "seat_tools": held}
            )
        live = Live(
            session=session,
            state=state,
            department=department,
            customer=customer,
            agent_tools=frozenset(t.name for t in tools if t.side == "agent"),
            customer_tools=frozenset(t.name for t in tools if t.side == "customer"),
            component=component,
            exposed=request.component_writes == "apply",
            retry=request.customer_model.retry if request.customer_model else None,
            visit=request.visit is not None,
            seats=seats,
        )
        if request.team is not None:
            live.agent_tools = frozenset(t.name for t in seats[request.team.front].tools)
        self.sessions[session.id] = live
        if customer is not None:
            async with live.busy:
                await self._customer_turn(live)
        if request.team is not None:
            return self.seat(session.id)
        return SessionOpened(
            session_id=session.id,
            department=department.id,
            policy=env.policy(),
            tools=tuple(t for t in tools if t.side == "agent"),
            transcript=live.session.transcript,
            ended=live.session.status == "ended",
            termination=live.session.termination,
            processes=department_processes(department),
        )

    # -- teams (design notes 133 and 143) ---------------------------------------------------

    def _seats(
        self, department: Department, env: EnvironmentPack, request: SessionRequest
    ) -> dict[str, Seat]:
        """Each role's seat for a session; a team session opens for its front desk's agent."""
        team = request.team
        assert team is not None
        if request.agent is not None and request.agent != team.front:
            raise InvalidVariantError("a team session opens for its front desk's agent")
        return team_seats(department, env, team, request.task_id)

    def seat_view(self, department_id: str, request: SeatRequest) -> Seat:
        """B143.6: one seat of a team as a session would seat it, without a session: its
        policy, tools and the processes its triage offers. An agent the team does not have is
        not found."""
        department = self.department(department_id)
        if request.team.role(request.agent) is None:
            raise NotFoundError(f"the team has no seat for {request.agent!r}")
        if not serves(department, request.task_id):
            raise NotFoundError(f"{department.id} has no task {request.task_id!r}")
        return team_seats(department, department.environment, request.team, request.task_id)[
            request.agent
        ]

    def seat(self, session_id: str) -> SessionOpened:
        """B133.5: what the seated role sees: its policy and tools, and the conversation so
        far with the handover's note. Outside a team, refused."""
        live = self.live(session_id)
        if not live.seats:
            raise NotFoundError(f"session {session_id} is not a team's")
        seated = live.seats[live.session.seats[-1]]
        return SessionOpened(
            session_id=session_id,
            department=live.department.id,
            policy=seated.policy,
            tools=seated.tools,
            transcript=live.session.transcript,
            ended=live.session.status == "ended",
            termination=live.session.termination,
            processes=seated.processes,
            agent=seated.agent,
        )

    async def _hand_over(self, live: Live, call: ToolCall) -> ToolResult:
        """B133.3, B133.4: Habitat's own tool; the seat moves, or the call is refused."""
        found = hand_over(live.session, call, live.seats)
        if isinstance(found, core.Refusal):
            return core.refused_result(call, found)
        session, result = found
        taker = session.seats[-1]
        if session.agent is not None:
            session = session.model_copy(update={"agent": taker})
        live.agent_tools = frozenset(t.name for t in live.seats[taker].tools)
        await self._update(live, session)
        return result

    async def _update(self, live: Live, session: Session) -> None:
        async with live.changed:
            live.session = session
            live.changed.notify_all()

    # -- variants (design note 026) -------------------------------------------------------

    def _variant(self, request: SessionRequest, department: Department) -> EnvVariant | None:
        """B026.1: a variant runs only on the train task it was written for."""
        variant = request.environment
        if variant is None or is_base(variant):
            return None
        if (variant.department, variant.task_id) != (department.id, request.task_id):
            raise InvalidVariantError(
                f"the variant is for {variant.department}/{variant.task_id}, "
                f"not {department.id}/{request.task_id}"
            )
        if self.task_ref(department, request.task_id).split != "train":
            raise ForbiddenError("variants run on train tasks only")
        if variant.rules.strip() and self.components is None:
            raise InvalidVariantError("rules need a sandbox: this runtime has no component host")
        if variant.customer.style is not None and not takes_style(department.module.counterpart):
            raise InvalidVariantError(
                f"the {department.id} pack's customer takes no style: a variant with a customer "
                "style needs a pack whose counterpart accepts one (note 122 §4)"
            )
        return variant

    @staticmethod
    def _setup(department: Department, state: EnvState, variant: EnvVariant) -> EnvState:
        """B026.6: replay the setup calls; an error means the start state is unreachable."""
        for index, call in enumerate(variant.setup):
            stepped = department.environment.step(
                state, call.model_copy(update={"id": f"s{index}"})
            )
            if stepped.result.error:
                raise InvalidVariantError(
                    f"setup call {index} ({call.name}) failed: {stepped.result.content[:200]}"
                )
            state = stepped.state
        return state

    async def _load(self, variant: EnvVariant | None) -> tuple[Component | None, str | None]:
        if variant is None or not variant.rules.strip():
            return None, None
        assert self.components is not None
        raw = await anyio.to_thread.run_sync(
            self.components.call, hooks.load_request(variant.rules)
        )
        if isinstance(raw, str):
            raise InvalidVariantError(f"rules need a sandbox: {raw}")
        return hooks.loaded(variant.rules, hooks.parse_reply(raw))

    async def _hook(
        self, live: Live, hook: Hook, call: ToolCall, state: EnvState, text: str = "",
        error: bool = False,
    ) -> hooks.Outcome:  # fmt: skip
        """Run one hook in the sandbox and apply what it means to the session."""
        assert live.component is not None
        assert self.components is not None
        seq = len(live.session.calls)
        payload = hooks.hook_request(
            live.component.source, hook, call, state.content, live.session.seed, seq, text, error,
            hooks.history(live.session.calls),
        )  # fmt: skip
        raw = await anyio.to_thread.run_sync(self.components.call, payload)
        live.component = hooks.counted(live.component)
        outcome = hooks.judge(
            hook, seq, state.content, raw if isinstance(raw, str) else hooks.parse_reply(raw)
        )
        if outcome.kind == "touch" and outcome.touch is not None:
            log.warning("verifier touch: session=%s hook=%s", live.session.id, hook)
            live.component = hooks.switched_off(live.component)
            session = core.touched(live.session, outcome.touch)
            if live.exposed:
                session = await self._apply_write(live, session, outcome)
            await self._update(live, session)
            return hooks.Outcome(kind="pass")
        if outcome.kind == "error":
            live.component = hooks.switched_off(live.component)
            await self._update(
                live, core.component_failed(live.session, f"{hook}: {outcome.error}")
            )
            return hooks.Outcome(kind="pass")
        return outcome

    async def _apply_write(self, live: Live, session: Session, outcome: hooks.Outcome) -> Session:
        """B026.14, the exposed mode only: the copy the hook changed becomes the live state."""
        env = live.department.environment
        if not isinstance(env, Overwritable):
            return core.component_failed(
                session, "write: the pack takes no writes outside its tools"
            )
        content = canonical_json(outcome.state)
        try:
            written = await anyio.to_thread.run_sync(env.overwrite, live.state, content)
        except Exception as error:  # the hook wrote something the pack cannot hold
            return core.component_failed(session, f"write: {type(error).__name__}")
        live.state = written
        return core.write_applied(session, written.digest)

    async def _execute(self, live: Live, call: ToolCall) -> ToolResult:
        allowed = live.agent_tools if call.side == "agent" else live.customer_tools
        refusal = core.admit_call(live.session, call, allowed)
        if refusal is not None:
            return core.refused_result(call, refusal)
        if live.seats and call.side == "agent" and call.name == HAND_OVER:
            return await self._hand_over(live, call)
        hooked = call.side == "agent"
        if hooked and hooks.runs(live.component, "filter_action"):
            decided = await self._hook(live, "filter_action", call, live.state)
            if decided.kind == "block":
                blocked = ToolResult(
                    call_id=call.id, content=hooks.blocked_text(decided.reason), error=True
                )
                await self._update(
                    live,
                    core.record_call(
                        live.session, call, blocked, live.session.digest, effect="blocked"
                    ),
                )
                return blocked
        before = live.state

        def run() -> tuple[EnvState, ToolResult, tuple[StateChange, ...]]:
            stepped = live.department.environment.step(before, call)
            delta = (
                diff_json(before.content, stepped.state.content, DELTA_LIMIT)
                if stepped.state.digest != before.digest
                else ()
            )
            return stepped.state, stepped.result, delta

        after, result, delta = await anyio.to_thread.run_sync(run)
        live.state = after
        shown: ToolResult | None = None
        effect: Effect | None = None
        if hooked:
            text = result.content
            for hook in ("modify_transition", "filter_observation"):
                if hooks.runs(live.component, hook):
                    decided = await self._hook(live, hook, call, after, text, result.error)
                    if decided.kind == "replace" and decided.text is not None:
                        text = decided.text
            if text != result.content:
                shown = result.model_copy(update={"content": text})
                effect = "replaced"
        await self._update(
            live,
            core.record_call(
                live.session, call, result, live.state.digest, delta, effect=effect, shown=shown
            ),
        )
        return shown if shown is not None else result

    async def _customer_turn(self, live: Live) -> None:
        """Let a simulated or replayed customer act until it says something."""
        customer = live.customer
        if customer is None:
            return
        # D5 (design note 159 §8): a call the session refuses before it is logged (a tool the
        # customer does not hold) is shown to the customer for the rest of this turn, so it
        # can answer otherwise; it never enters the transcript or the record the grader reads.
        refused: list[Turn] = []

        def ask(seen: tuple[Turn, ...]) -> CounterpartReply:
            return customer.respond((*seen, *refused))

        for _ in range(live.session.limits.max_customer_calls + 1):
            if live.session.status == "ended":
                return
            try:
                reply, seconds, throttled, waited = await self._respond(
                    live, customer, ask if refused else None
                )
            except Exception as error:  # the customer's model or script failed
                log.warning("customer failed: %s", type(error).__name__)
                said = core.say(live.session, "system", f"customer failed: {type(error).__name__}")
                if isinstance(said, Session):
                    await self._update(live, core.end(said, failed_ending(error)))
                return
            await self._update(
                live, core.customer_answered(live.session, reply.usage, seconds, throttled, waited)
            )
            if reply.calls:
                for call in reply.calls:
                    mine = call.model_copy(update={"side": "customer"})
                    logged = len(live.session.transcript)
                    result = await self._execute(live, mine)
                    if result.error and len(live.session.transcript) == logged:
                        refused.extend((mine, result))
                continue
            said = core.say(live.session, "customer", reply.message or "")
            if isinstance(said, Session):
                if reply.deferred:
                    said = said.model_copy(update={"deferred": True})
                ending = core.customer_ending(reply)
                await self._update(live, core.end(said, ending) if ending else core.repeated(said))
            return
        await self._update(live, core.end(live.session, "counterpart_error"))

    async def _respond(
        self,
        live: Live,
        customer: Counterpart,
        ask: Callable[[tuple[Turn, ...]], CounterpartReply] | None = None,
    ) -> tuple[CounterpartReply, float, int, float]:
        """The customer's reply, the answered attempt's seconds, and the throttled answers and
        seconds waited before it (design note 093); a model that throttled or could not be
        reached is asked again after the endpoint's backoff, up to its attempts (note 069); a
        key past its gateway budget is not (note 103)."""
        attempts = live.retry.attempts if live.retry is not None else 1
        throttled, waited = 0, 0.0
        for attempt in range(1, attempts + 1):
            started = time.perf_counter()
            try:
                reply = await anyio.to_thread.run_sync(
                    ask or customer.respond, live.session.transcript
                )
            except Exception as error:
                if live.retry is None or attempt == attempts or not unavailable(error):
                    raise
                throttled += throttled_answer(error)
                pause = wait(live.retry, attempt, random.random())
                waited += pause
                await anyio.sleep(pause)
                continue
            return reply, time.perf_counter() - started, throttled, waited
        raise AssertionError("unreachable")

    async def _await_customer(self, live: Live, seen: int, timeout: float) -> None:
        """Wait until a human customer speaks after turn `seen`, or the session ends."""

        def spoke() -> bool:
            later = live.session.transcript[seen:]
            return live.session.status == "ended" or any(
                isinstance(t, Message) and t.role == "customer" for t in later
            )

        async with live.changed:
            try:
                await asyncio.wait_for(live.changed.wait_for(spoke), timeout)
            except TimeoutError:
                live.session = core.end(live.session, "counterpart_timeout")
                live.changed.notify_all()

    async def say(self, session_id: str, content: str, wait: float = 600.0) -> Exchange:
        live = self.live(session_id)
        async with live.busy:
            said = core.say(live.session, "agent", content)
            if isinstance(said, core.Refusal):
                raise EndedError(said.reason)
            seen = len(said.transcript)
            await self._update(live, said)
            if live.customer is not None and core.handed_off(live.session, self.handoff_tools):
                await self._update(live, core.end(live.session, "customer_transfer"))
            elif core.walks_away(live.session):
                await self._update(live, core.walk_away(live.session))
            elif live.customer is not None:
                await self._customer_turn(live)
            elif live.session.counterpart == "human":
                await self._await_customer(live, seen, wait)
            return Exchange(
                turns=live.session.transcript[seen:],
                ended=live.session.status == "ended",
                termination=live.session.termination,
            )

    async def listen(self, session_id: str, after: int = 0, wait: float = 600.0) -> Exchange:
        """Wait for a human customer's first words after the caller's `after` turns.

        The caller says what it has seen, so words that arrived before it asked are kept.
        """
        live = self.live(session_id)
        seen = min(after, len(live.session.transcript))
        if live.session.counterpart == "human":
            await self._await_customer(live, seen, wait)
        return Exchange(
            turns=live.session.transcript[seen:],
            ended=live.session.status == "ended",
            termination=live.session.termination,
        )

    async def customer(self, session_id: str, given: CustomerInput) -> Exchange:
        """A human customer acts: says something, or calls one of their own tools."""
        live = self.live(session_id)
        if live.session.counterpart != "human":
            raise ForbiddenError("this session's customer is not a human seat")
        seen = len(live.session.transcript)
        if given.tool is not None:
            call = ToolCall(
                id=f"c{len(live.session.calls)}",
                name=given.tool,
                arguments=given.arguments,
                side="customer",
            )
            if live.session.status == "ended":
                raise EndedError(f"session ended: {live.session.termination}")
            await self._execute(live, call)
        elif given.content is not None:
            said = core.say(live.session, "customer", given.content)
            if isinstance(said, core.Refusal):
                raise EndedError(said.reason)
            stop = "###STOP###" in given.content
            await self._update(live, core.end(said, "customer_stop") if stop else said)
        return Exchange(
            turns=live.session.transcript[seen:],
            ended=live.session.status == "ended",
            termination=live.session.termination,
        )

    async def call_tool(
        self,
        session_id: str,
        department_id: str,
        name: str,
        arguments: dict[str, JsonValue],
        caller: Caller = UNATTESTED,
    ) -> ToolResult:
        """An agent's tool call arriving over MCP. A call the session must not take (note
        076) is refused before anything is logged or stepped."""
        live = self.live(session_id)
        if live.department.id != department_id:
            raise ForbiddenError(f"session {session_id} is not in {department_id}")
        refusal = admit_caller(live.session.agent, caller)
        if refusal is not None:
            log.warning("tool call refused: session=%s reason=%s", session_id, refusal.reason)
            raise ForbiddenError(refusal.reason)
        call = ToolCall(
            id=f"a{len(live.session.calls)}", name=name, arguments=arguments, side="agent"
        )
        async with live.busy:
            if live.session.status == "ended":
                return core.refused_result(
                    call, core.Refusal(reason=f"session ended: {live.session.termination}")
                )
            return await self._execute(live, call)

    async def turns(self, session_id: str, after: int, wait: float) -> Exchange:
        if session_id in self.closed:
            # D14: a closed session's turns are in its record, not here.
            raise NotFoundError(f"session {session_id} is closed")
        live = self.live(session_id)

        def grown() -> bool:
            return len(live.session.transcript) > after or live.session.status == "ended"

        async with live.changed:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(live.changed.wait_for(grown), wait)
        return Exchange(
            turns=live.session.transcript[after:],
            ended=live.session.status == "ended",
            termination=live.session.termination,
        )

    async def close(self, session_id: str, reason: Termination) -> EpisodeRecord:
        live = self.live(session_id)
        async with live.busy:
            await self._update(live, core.end(live.session, reason))
            note = await self._handover(live)
            record = core.to_record(live.session)
            if note is not None:
                record = record.model_copy(update={"customer_note": note})
            await anyio.to_thread.run_sync(self._self_check, live.department, record)
            # D14: the runtime holds a session only while its episode is open.
            self.sessions.pop(session_id, None)
            self.closed[session_id] = None
            while len(self.closed) > CLOSED_REMEMBERED:
                del self.closed[next(iter(self.closed))]
            return record

    async def _handover(self, live: Live) -> str | None:
        """B127.3: a visit's customer writes its handover note once the conversation ended, on
        its own model role; a note that cannot be written is none, never the episode's failure."""
        customer = live.customer
        if not live.visit or customer is None or not hasattr(customer, "handover_note"):
            return None
        writer = cast(HandsOver, customer)
        try:
            reply, seconds, throttled, waited = await self._respond(
                live, customer, writer.handover_note
            )
        except Exception as error:  # the note is the journey's convenience, not its verdict
            log.warning("handover note failed: %s: %s", type(error).__name__, error)
            return None
        await self._update(
            live, core.customer_answered(live.session, reply.usage, seconds, throttled, waited)
        )
        return reply.message or ""

    @staticmethod
    def _self_check(department: Department, record: EpisodeRecord) -> None:
        """B013.12: the log folded from reset, through the setup calls and past blocked calls,
        must reach the reported state; in the exposed mode the record says it may not. A pack
        that folds reaches it with no state in between (design note 090)."""
        env = department.environment
        calls = (*record.setup, *(e.call for e in record.calls if e.effect != "blocked"))
        if isinstance(env, Folding):
            final = env.fold(record.task.id, record.seed, calls)
        else:
            state = env.reset(record.task.id, record.seed)
            for call in calls:
                state = env.step(state, call).state
            final = state.digest
        if final != record.final and not record.writes_applied:
            raise RuntimeError("the call log does not reproduce the session's state")
