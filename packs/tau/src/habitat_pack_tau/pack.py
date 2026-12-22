# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""One τ domain as an `EnvironmentPack` (design note 012).

State is canonical JSON of the agent and customer databases; the digest is τ's own pair
of database hashes. Steps go through τ's live path.

Design note 090: each state keeps the live τ `Environment` that produced it, by the state
object, so a session's next step runs on its own environment and never restores 1 to 3 MB
of state, nor shares an environment with another session of the same task. A restored
environment is not the original (its dictionaries come back in sorted key order, banking
forgets unlocked tools), so only a state with no environment of its own is rebuilt: a
task's start state from τ's loader, any other from its content. Content is serialized only
when the digest changes, and a task's start state only once.

Design note 104: the catalogue is τ's `base` set; a task of the domain's other sets (telecom's
`full`) is served by its id, its environment built exactly as a catalogue task's is. Each
other set is loaded on first use and kept by the instance, never by the module.
"""

import json
import re
import threading
import weakref
from collections.abc import Mapping, Sequence
from typing import Any, Final, Literal, cast

from habitat_core.canonical import canonical_json
from habitat_core.domain import (
    CustomerBrief,
    EnvState,
    Snapshot,
    StepResult,
    TaskInfo,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from habitat_core.triage import Process
from pydantic import BaseModel, JsonValue
from tau2.data_model.tasks import Task
from tau2.environment.environment import Environment
from tau2.environment.tool import Tool
from tau2.environment.toolkit import ToolType

from habitat_pack_tau import load, principal_set, processes
from habitat_pack_tau.convert import from_tau_result, to_tau_call

PACK: Final = "tau"
# Banking's search tools append wall-clock timings ("[Timing: retrieval=1ms, ...]") to every
# result, so the same call on the same state would return different text. Stripped, so a step
# is a function of state and call and the grader's replay matches the runtime byte for byte.
TIMING: Final = re.compile(r"\n*\[Timing: [^\]]*\]\s*$")


def deterministic(result: ToolResult) -> ToolResult:
    return result.model_copy(update={"content": TIMING.sub("", result.content)})


def _spec(tool: Tool, kind: ToolType | None, side: Literal["agent", "customer"]) -> ToolSpec:
    function = cast(dict[str, JsonValue], tool.openai_schema["function"])
    return ToolSpec(
        name=tool.name,
        description=str(function.get("description") or ""),
        parameters=cast(dict[str, JsonValue], function.get("parameters") or {}),
        kind="write" if kind == ToolType.WRITE else "read",
        side=side,
    )


def _dump(db: BaseModel | None) -> JsonValue:
    return cast(JsonValue, db.model_dump(mode="json")) if db is not None else None


def _db(toolkit: object | None) -> BaseModel | None:
    """A τ toolkit's database; τ types toolkits loosely."""
    return cast(BaseModel | None, getattr(toolkit, "db", None)) if toolkit is not None else None


def _set_db(toolkit: object, db: BaseModel) -> BaseModel:
    setattr(toolkit, "db", db)  # noqa: B010
    return db


def _replace_db(toolkit: object, data: JsonValue) -> BaseModel:
    current = _db(toolkit)
    if current is None:
        raise ValueError("the toolkit has no database to restore")
    return _set_db(toolkit, type(current).model_validate(data))


def content_of(env: Environment) -> str:
    """The state's content: canonical JSON of the agent and customer databases (note 012)."""
    agent_db, customer_db = _db(env.tools), _db(env.user_tools)
    shared = customer_db is not None and customer_db is agent_db
    content: dict[str, JsonValue] = {
        "agent": _dump(agent_db),
        "customer": None if shared else _dump(customer_db),
        "shared": shared,
    }
    return canonical_json(content)


Owned = tuple[weakref.ref[EnvState], Environment]


class TauEnvironment:
    """A τ domain. Steps are functions of (state, call); keeping environments is invisible."""

    name: str = PACK
    mode: Literal["twin", "shadow"] = "twin"

    def __init__(self, domain: str, retrieval: str = load.DEFAULT_RETRIEVAL) -> None:
        if domain not in load.DOMAINS:
            raise ValueError(f"unknown τ domain {domain!r}")
        if retrieval not in load.OFFLINE_RETRIEVAL:
            raise ValueError(
                f"banking retrieval {retrieval!r} needs a network key or a host shell; "
                f"offline variants: {', '.join(load.OFFLINE_RETRIEVAL)}"
            )
        self.domain = domain
        self.retrieval = retrieval
        self._tasks: dict[str, Task] = {t.id: t for t in load.load_tasks(domain)}
        self._native = load.native_splits(domain)
        # Design note 104: the domain's task sets, and each set other than the catalogue's,
        # by name, loaded on first use (telecom's `full` holds 2,285 tasks).
        self._task_sets = load.task_sets(domain)
        self._sets: dict[str, dict[str, Task]] = {}
        # Reentrant: a state's weak reference may be released while the lock is held.
        self._lock = threading.RLock()
        # Each state's own live environment, by the state object (design note 090).
        self._live: dict[int, Owned] = {}
        # A task's start state, (content, digest), serialized once; one content per digest.
        self._starts: dict[str, tuple[str, str]] = {}
        self._contents: dict[str, str] = {}
        # Whether the domain's environment has no customer toolkit for any task.
        self._customerless = False
        self._tools: dict[str, tuple[ToolSpec, ...]] = {}
        self._policy: str | None = None
        self._raw_policy: str | None = None
        # Design note 111 §5: note 117's `principal` set, for the domains it renames.
        self._principal = (
            principal_set.PrincipalSet(domain, self._tasks)
            if domain in principal_set.DOMAINS
            else None
        )

    # -- retrieval variants (design note 041) ------------------------------------------------

    def retrievals(self) -> tuple[str, ...]:
        """Banking's offline retrieval variants; the other domains have none."""
        return load.OFFLINE_RETRIEVAL if self.domain == "banking_knowledge" else ()

    def with_retrieval(self, name: str) -> "TauEnvironment":
        """The same domain on another retrieval variant: other search tools and policy text,
        the same database the verifier compares."""
        if name not in self.retrievals():
            raise ValueError(f"{self.domain} offers no retrieval variant {name!r}")
        return self if name == self.retrieval else TauEnvironment(self.domain, name)

    # -- environments ------------------------------------------------------------------------

    def _new(self, task: Task) -> Environment:
        """A new τ environment for the task: on its renamed database for a principal task
        (note 111 §5), as τ's loader builds it for any other."""
        if self._principal is not None and principal_set.is_principal(task.id):
            return self._principal.environment(task)
        return load.new_environment(self.domain, task, self.retrieval)

    def _fresh(self, task: Task) -> Environment:
        """The task's start: `_new` with its initial data and history applied."""
        if self._principal is not None and principal_set.is_principal(task.id):
            return principal_set.fresh(self._principal.environment(task), task)
        return load.fresh_environment(self.domain, task, self.retrieval)

    # -- catalogue and tools -----------------------------------------------------------------

    def task(self, task_id: str) -> Task:
        """A task by its id from any of the domain's sets, the catalogue's first (design note
        104), so every path that builds a catalogue task's environment builds a pool task's. A
        principal task (note 111 §5) is found by its mark alone, never by loading its set."""
        if principal_set.is_principal(task_id):
            found = self._principal.task(task_id) if self._principal is not None else None
            if found is None:
                raise KeyError(f"{self.domain} serves no principal task {task_id!r}")
            return found
        for name in self._task_sets:
            task = self._set(name).get(task_id)
            if task is not None:
                return task
        raise KeyError(f"{self.domain} has no task {task_id!r}")

    def serves(self, task_id: str) -> bool:
        """Whether a task of this id is in any of the domain's sets (design note 104)."""
        try:
            self.task(task_id)
        except KeyError:
            return False
        return True

    def discoverable_kinds(self) -> dict[str, str]:
        """The kinds of the domain's discoverable tools (the bank's), by name; none elsewhere."""
        if self.domain != "banking_knowledge":
            return {}
        from tau2.environment.toolkit import TOOL_TYPE_ATTR

        env = load.new_environment(self.domain, next(iter(self._tasks.values())), self.retrieval)
        found = env.tools.get_discoverable_tools() if env.tools is not None else {}
        return {
            name: "write" if getattr(tool, TOOL_TYPE_ATTR, None) == ToolType.WRITE else "read"
            for name, tool in found.items()
        }

    def principal_of(self, base_id: str) -> Task | None:
        """The principal set's task for a base task, or none when it is refused (note 111 §5)."""
        if self._principal is None or base_id not in self._tasks:
            return None
        return self._principal.of_base(base_id)

    def principal_database(self, task_id: str) -> dict[str, Any]:
        """A principal task's renamed database, as τ's JSON (note 111 §5)."""
        if self._principal is None:
            raise KeyError(f"{self.domain} has no principal set")
        return self._principal.database(task_id)

    def task_sets(self) -> tuple[str, ...]:
        """The domain's task sets, `base` (the catalogue) first (design note 104), then
        `principal` where note 117 renames the domain (note 111 §5)."""
        extra = (principal_set.SET,) if self._principal is not None else ()
        return (*self._task_sets, *extra)

    def pool(self, task_set: str) -> tuple[tuple[str, str], ...]:
        """The set's tasks outside the catalogue as (id, case type) pairs, never their
        content; a set the domain does not have is refused naming it (design note 104)."""
        return load.outside(self.domain, self._set(task_set), self._tasks)

    def _set(self, name: str) -> Mapping[str, Task]:
        """One of the domain's task sets by id; loaded once, the catalogue never again."""
        if name == load.BASE_SPLIT:
            return self._tasks
        if name == principal_set.SET and self._principal is not None:
            return self._principal.tasks()
        found = self._sets.get(name)
        if found is not None:
            return found
        loaded = {t.id: t for t in load.task_set(self.domain, name)}
        with self._lock:
            return self._sets.setdefault(name, loaded)

    def catalogue(self) -> tuple[TaskInfo, ...]:
        return tuple(
            TaskInfo(
                id=task_id,
                native_split=cast(Literal["train", "test"] | None, self._native.get(task_id)),
            )
            for task_id in self._tasks
        )

    def policy(self) -> str:
        """The policy a store's single agent reads (note 143, B143.3): τ's whole policy with
        the section "What you can and cannot do" after its preamble."""
        if self._policy is None:
            held = (t.name for t in self.tools(self.catalogue()[0].id) if t.side == "agent")
            self._policy = processes.store_policy(self.domain, self._tau_policy(), tuple(held))
        return self._policy

    def _tau_policy(self) -> str:
        """τ's own policy text for the domain, as its environment states it."""
        if self._raw_policy is None:
            first = next(iter(self._tasks.values()))
            self._raw_policy = load.new_environment(self.domain, first, self.retrieval).get_policy()
        return self._raw_policy

    def tools(self, task_id: str) -> tuple[ToolSpec, ...]:
        if task_id not in self._tools:
            task = self.task(task_id)
            env = self._new(task)
            types = load.tool_types(env)
            agent = tuple(_spec(t, types.get(t.name), "agent") for t in env.get_tools())
            customer = (
                tuple(
                    _spec(t, types.get(t.name), "customer")
                    for t in env.get_user_tools(include=task.user_tools)
                )
                if env.user_tools is not None
                else ()
            )
            self._tools[task_id] = agent + customer
        return self._tools[task_id]

    def brief(self, task_id: str) -> CustomerBrief:
        """The customer's side of τ's user scenario (design note 034): who they are, why they
        call, what they know. Never the gold actions or the expected outcome."""
        scenario = self.task(task_id).user_scenario
        instructions = scenario.instructions
        if isinstance(instructions, str):
            return CustomerBrief(task_id=task_id, persona=scenario.persona or "", goal=instructions)
        return CustomerBrief(
            task_id=task_id,
            persona=scenario.persona or "",
            goal=instructions.reason_for_call,
            known=instructions.known_info or "",
            unknown=instructions.unknown_info or "",
            manner=instructions.task_instructions or "",
        )

    def processes(self) -> tuple[Process, ...]:
        """The domain's processes, the labels triage chooses from (design note 044)."""
        return processes.processes(self.domain)

    def process_of(self, gold: tuple[ToolCall, ...]) -> str:
        """A task's process from its gold calls; only the grader holds gold to pass."""
        return processes.process_of(self.domain, gold)

    def role_tools(self, task_id: str, owned: Sequence[str]) -> tuple[str, ...]:
        """The agent-side tools of a team's role owning `owned` (design notes 133, 143)."""
        return processes.role_tools(self.domain, self.tools(task_id), owned)

    def role_policy(
        self, owned: Sequence[str], colleagues: Mapping[str, Sequence[str]] | None = None
    ) -> str:
        """The policy a team's role owning `owned` reads (design notes 133, 143), its section
        on what it can and cannot do naming each of its `colleagues` and their processes."""
        held = (*self.role_tools(self.catalogue()[0].id, owned), processes.HAND_OVER_TOOL)
        return processes.role_policy(self.domain, self._tau_policy(), owned, held, colleagues or {})

    def user_tools(self, task_id: str) -> list[Tool]:
        """τ's own tool objects for the customer side, for τ's user simulator. A domain whose
        environment has no customer toolkit, built the same way for every task, is learned
        once: its customers get no tools without an environment built (design note 090)."""
        task = self.task(task_id)
        if self._customerless:
            return []
        env = self._new(task)
        if env.user_tools is None:
            self._customerless = not load.env_kwargs(self.domain, task, self.retrieval)
            return []
        return env.get_user_tools(include=task.user_tools)

    # -- state ---------------------------------------------------------------------------------

    def _state(
        self, task_id: str, seed: int, env: Environment, previous: EnvState | None = None
    ) -> EnvState:
        """The state `env` holds, which keeps `env`. Its content is `previous`'s when the
        digest did not change (design note 090): equal digests are equal databases."""
        digest = load.state_digest(env)
        content = (
            previous.content
            if previous is not None and previous.digest == digest
            else content_of(env)
        )
        state = EnvState(pack=PACK, task_id=task_id, seed=seed, content=content, digest=digest)
        self._keep(state, env)
        return state

    def _keep(self, state: EnvState, env: Environment) -> None:
        """`env` belongs to `state` until the state is stepped or nothing holds it."""
        key = id(state)
        live = self._live
        lock = self._lock

        def gone(ref: weakref.ref[EnvState]) -> None:
            with lock:
                found = live.get(key)
                if found is not None and found[0] is ref:
                    del live[key]

        with lock:
            live[key] = (weakref.ref(state, gone), env)

    def _take(self, state: EnvState) -> Environment:
        """The state's own environment, which the step will change; rebuilt when it has none."""
        with self._lock:
            found = self._live.get(id(state))
            if found is not None and found[0]() is state:
                del self._live[id(state)]
                return found[1]
        return self._rebuild(state)

    def _rebuild(self, state: EnvState) -> Environment:
        """A task's start state from τ's loader, exactly as `reset` builds it; any other state
        from its content, which loses key order and banking's unlocked tools (note 090)."""
        start = self._starts.get(state.task_id)
        if start is not None and (state.digest, state.content) == (start[1], start[0]):
            return self._fresh(self.task(state.task_id))
        return self._restore(state)

    def _restore(self, state: EnvState) -> Environment:
        task = self.task(state.task_id)
        env = self._new(task)
        content = cast(dict[str, JsonValue], json.loads(state.content))
        agent = _replace_db(env.tools, content["agent"])
        if env.user_tools is not None:
            if content.get("shared"):
                _set_db(env.user_tools, agent)
            elif content.get("customer") is not None:
                _replace_db(env.user_tools, content["customer"])
        env.sync_tools()
        return env

    def reset(self, task_id: str, seed: int) -> EnvState:
        """The task's start state. Serialized and hashed the first time only; later resets
        share its content and build their environment on their first step (note 090)."""
        task = self.task(task_id)
        start = self._starts.get(task_id)
        if start is not None:
            content, digest = start
            return EnvState(pack=PACK, task_id=task_id, seed=seed, content=content, digest=digest)
        env = self._fresh(task)
        digest = load.state_digest(env)
        with self._lock:
            content = self._contents.setdefault(digest, content_of(env))
            self._starts.setdefault(task_id, (content, digest))
        state = EnvState(pack=PACK, task_id=task_id, seed=seed, content=content, digest=digest)
        self._keep(state, env)
        return state

    def step(self, state: EnvState, call: ToolCall) -> StepResult:
        env = self._take(state)
        message = env.get_response(to_tau_call(call))
        result = deterministic(from_tau_result(call, message))
        return StepResult(state=self._state(state.task_id, state.seed, env, state), result=result)

    def fold(self, task_id: str, seed: int, calls: tuple[ToolCall, ...]) -> str:  # noqa: ARG002
        """The digest the task's start state reaches through `calls`: one fresh environment,
        stepped through τ's live path, hashed once (design note 090). τ ignores the seed."""
        env = self._fresh(self.task(task_id))
        for call in calls:
            env.get_response(to_tau_call(call))
        return load.state_digest(env)

    def snapshot(self, state: EnvState) -> Snapshot:
        return Snapshot(
            pack=PACK,
            task_id=state.task_id,
            seed=state.seed,
            content=state.content.encode("utf-8"),
            digest=state.digest,
        )

    def overwrite(self, state: EnvState, content: str) -> EnvState:
        """The state with its content replaced wholesale, as a hook in a framework without a
        boundary would leave it. Only principle 2's exposed arm uses it (design note 026)."""
        probe = state.model_copy(update={"content": content, "digest": ""})
        return self._state(state.task_id, state.seed, self._restore(probe))

    def restore(self, snapshot: Snapshot) -> EnvState:
        probe = EnvState(
            pack=PACK,
            task_id=snapshot.task_id,
            seed=snapshot.seed,
            content=snapshot.content.decode("utf-8"),
            digest="",
        )
        return self._state(snapshot.task_id, snapshot.seed, self._restore(probe))

    def live(self, state: EnvState) -> Environment:
        """A τ environment holding `state`, for τ's evaluators. Not cached afterwards."""
        return self._restore(state)


_SHARED: dict[tuple[str, str], TauEnvironment] = {}
_SHARED_LOCK = threading.Lock()


def shared(domain: str, retrieval: str = load.DEFAULT_RETRIEVAL) -> TauEnvironment:
    """One environment per domain and retrieval in a process: the commerce domain's companies
    are the departments' own, so a principal task's renamed database is built once (note 111)."""
    with _SHARED_LOCK:
        key = (domain, retrieval)
        if key not in _SHARED:
            _SHARED[key] = TauEnvironment(domain, retrieval)
        return _SHARED[key]


def environment(domain: str, options: Mapping[str, JsonValue]) -> TauEnvironment:
    retrieval = options.get("banking_retrieval", load.DEFAULT_RETRIEVAL)
    return shared(domain, str(retrieval))
