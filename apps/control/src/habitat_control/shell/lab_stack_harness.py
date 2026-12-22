"""The harness's port on the stack (design note 159, "How step 3 is built").

What a loop of the harness asks of its executor beside the scenarios (`lab_harness.
HarnessExecutor`), answered by the stack: the learn service's four agents through
`shell.agents.run_agent` (admitted against the run's meter, their calls tagged `<agent>-<loop>`,
their spend recorded), the `memory` server's `index` at the address only the tracker is given,
and the class queries counted in the environment's record.

The servers an agent is given come from the environment: the three reading servers
(`HABITAT_DATASET_SERVERS`), `memory` at its reading address with `read` alone for the
diagnostic and the performance agent (`HABITAT_MEMORY_SERVER`), and `memory` at its writing
address for the tracker (`HABITAT_MEMORY_TRACKER_SERVER`).

Steps 4 and 5: the lab agent (`/lab`, work `lab-<loop>-m<move>`) is given the three reading
servers and `memory` at the lab agent's address, `read` alone (`HABITAT_MEMORY_LAB_SERVER`),
the only address that serves its bank; a review (`/review`, work `review-<loop>-m<move>`) is
the diagnostic agent's, with its servers and caps. Under the lab agent every agent's work
carries the move's number, so two asks of one agent in a loop are told apart. Control writes
its own entries with the `memory` server's `remember` and `edit` at the writing address.

Behind the gateway (design note 160): where `HABITAT_HARNESS_SERVERS` is set, as compose sets
it, the servers are targets of the stack's gateway and answer no one else. An agent's servers
then each name the harness's listener at the gateway (`HABITAT_GATEWAY_HARNESS_URL`), the
agent's own key of the keys file and the server's target (B160.11), and control's own `index`,
`remember` and `edit` are called there under control's key (B160.13). The performance agent's
asks hold the `workshop` server there too (B160.40). Without the variable the addresses are the
servers' own, as above: a server run alone, never the stack's.

The workshop's bench is the layer learners' requests as an attempt builds them
(`StackExecutor.attempt_request`), on the class's learning visits, each learner's model sending
the tag of the agent's run that calls it: the learn service retags nothing (B159.58).
"""

import asyncio
import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Final, cast

import mcp_types as types
from habitat_core.classes import class_journeys, specifics
from habitat_core.dataset import ClassCounts, Diagnosis, QueryRefused, record_of
from habitat_core.gateway import harness_key_name, harness_target
from habitat_core.harness_asks import (
    AgentUse,
    Bench,
    ImplementAnswer,
    LabAnswer,
    PlanAnswer,
    ReviewAnswer,
    ServerAddress,
    TrackAnswer,
)
from habitat_core.harness_contract import (
    CONTRACT_PATH,
    HEALTH_FIELD,
    contract_digest,
    contract_problem,
)
from habitat_core.harness_loop import ClassTasks, Counted
from habitat_core.harness_records import AgentCaps as SpecCaps
from habitat_core.harness_records import ChangeLines, MemoryEntry
from habitat_core.lab_types import ChangeSurface, LabConfig, LabLayer
from habitat_core.learning import AttemptResult
from habitat_core.scenarios import failure_points
from pydantic import ValidationError

from habitat_control.shell.agents import (
    AgentCaps,
    AgentRun,
    Post,
    agent_tag,
    learn_get,
    learn_post,
    run_agent,
)
from habitat_control.shell.gateway import HARNESS_SERVERS_ENV
from habitat_control.shell.lab import AttemptAsk
from habitat_control.shell.lab_harness import (
    EXPERIMENT_RUN,
    ChangeAsk,
    ChooseAsk,
    ClassAsk,
    DiagnoseAnswer,
    DiagnoseAsk,
    Implemented,
    Indexed,
    RememberAsk,
    Remembered,
    ReviewQuery,
    TrackQuery,
)
from habitat_control.shell.lab_stack import RefusedError
from habitat_control.shell.runner import EpisodeError

if TYPE_CHECKING:
    from habitat_control.shell.lab_stack_scenarios import ScenariosStackExecutor
    from habitat_control.shell.meter import RunMeter

SERVERS_ENV: Final = "HABITAT_DATASET_SERVERS"
DEFAULT_SERVERS: Final = (
    "interactions=http://dataset-interactions:8080/mcp,"
    "traces=http://dataset-traces:8080/mcp,"
    "metrics=http://dataset-metrics:8080/mcp"
)
MEMORY_ENV: Final = "HABITAT_MEMORY_SERVER"
DEFAULT_MEMORY: Final = "http://dataset-memory:8080/mcp"
TRACKER_ENV: Final = "HABITAT_MEMORY_TRACKER_SERVER"
DEFAULT_TRACKER: Final = "http://dataset-memory:8080/mcp/tracker"
# B159.86: the address that serves the lab agent's bank, which the lab agent alone is given.
LAB_ENV: Final = "HABITAT_MEMORY_LAB_SERVER"
DEFAULT_LAB: Final = "http://dataset-memory:8080/mcp/lab"
MEMORY: Final = "memory"
# The layers whose learners the workshop offers in step 3 (B159.66).
BENCH_LAYERS: Final[tuple[LabLayer, ...]] = ("prompt", "harness")
# The agents as the learn service routes them and the meter names their work.
DIAGNOSE: Final = "diagnose"
PLAN: Final = "plan"
IMPLEMENT: Final = "implement"
TRACK: Final = "track"
LAB: Final = "lab"
REVIEW: Final = "review"

# Design note 160: who each ask's agent is at the gateway, and control's own name there.
# Stage B: the harness's own listener at the gateway; the departments' listener
# (`HABITAT_GATEWAY_MCP_URL`) knows no harness key and serves no harness target.
GATEWAY_MCP_ENV: Final = "HABITAT_GATEWAY_HARNESS_URL"
# The servers every agent reads, and the performance agent's bench (note 160 §4).
READING: Final = ("interactions", "traces", "metrics")
WORKSHOP: Final = "workshop"
# What the plan's agent holds of the workshop (B160.40); the implementing agent holds it all.
PLAN_WORKSHOP: Final = ("configuration",)
# Design note 160, stage C: the server the lab agent proposes its moves at.
LAB_SERVER: Final = "lab"
HARNESS_AGENT: Final[Mapping[str, str]] = {
    DIAGNOSE: "diagnostic", REVIEW: "diagnostic", PLAN: "performance",
    IMPLEMENT: "performance", TRACK: "tracker", LAB: "lab",
}  # fmt: skip
CONTROL: Final = "control"

# A tool of the `memory` server at an address: the tool's name and its arguments in, its
# JSON answer out. Raises when the server does not answer or refuses.
MemoryCall = Callable[[str, str, Mapping[str, object]], Mapping[str, object]]

# The `memory` server's `index` at an address: the experiment run and the loop in, its
# answer out. Raises when the server does not answer.
IndexCall = Callable[[str, int, int], Mapping[str, object]]


@dataclass(frozen=True, slots=True)
class HarnessPorts:
    """What the port reaches outside control, each replaceable in a test: the learn service,
    the `memory` server's `index`, and the record's counts of a class query."""

    post: Post
    # The `memory` server's `index`; none: over MCP, behind the gateway under control's key.
    index: IndexCall | None
    counts: Callable[[str], ClassCounts | QueryRefused]
    tasks: Callable[[str, str], ClassTasks | QueryRefused]
    # Steps 4 and 5: the `memory` server's `remember` and `edit`; none: over MCP.
    memory: MemoryCall | None = None
    # B159.113: the learn service's answer at the harness contract's path; none: a port of a
    # test that names no learn service, which holds control's contract.
    contract: Callable[[], Mapping[str, object]] | None = None


def behind_gateway(environ: Mapping[str, str]) -> bool:
    """Whether the harness's servers are the gateway's targets here (design note 160)."""
    return bool(environ.get(HARNESS_SERVERS_ENV, "").strip())


def gateway_address(
    environ: Mapping[str, str], keys: Mapping[str, str], caller: str
) -> tuple[str, str]:
    """The gateway's MCP address and `caller`'s key there; an error that says what is missing
    when the stack names no address or the keys file holds no such key."""
    url = environ.get(GATEWAY_MCP_ENV, "").strip()
    if not url:
        raise EpisodeError(
            f"the harness's servers are behind the gateway and {GATEWAY_MCP_ENV} is not set"
        )
    name = harness_key_name(caller)
    key = keys.get(name)
    if not key:
        raise EpisodeError(
            f"the harness's servers are behind the gateway and the keys file holds no "
            f"{name!r}: render the gateway's configuration again"
        )
    return url, key


def _behind(url: str, key: str, caller: str, server: str, *tools: str) -> ServerAddress:
    target = harness_target(caller, server)
    if target is None:
        raise EpisodeError(f"the gateway grants {caller!r} no target of {server!r}")
    return ServerAddress(
        name=server, url=url, key=key, tools=tools, prefix="" if target == server else target
    )


def reading_servers(
    environ: Mapping[str, str], agent: str | None = None, keys: Mapping[str, str] | None = None
) -> tuple[ServerAddress, ...]:
    """The environment's three reading servers. Behind the gateway, for `agent`: each at the
    gateway's address with the agent's key. Otherwise as `HABITAT_DATASET_SERVERS` names them
    (`name=url`, comma-separated; the servers' own addresses when unset)."""
    if agent is not None and behind_gateway(environ):
        caller = HARNESS_AGENT[agent]
        url, key = gateway_address(environ, keys or {}, caller)
        return tuple(_behind(url, key, caller, name) for name in READING)
    named = environ.get(SERVERS_ENV) or DEFAULT_SERVERS
    return tuple(
        ServerAddress(name=name.strip(), url=url.strip())
        for name, _, url in (item.partition("=") for item in named.split(",") if item.strip())
    )


def agent_servers(
    environ: Mapping[str, str], agent: str, keys: Mapping[str, str] | None = None
) -> tuple[ServerAddress, ...]:
    """B159.57: the servers an agent's tools come from: the three reading servers for all;
    `memory` at its reading address, `read` alone, for the diagnostic and the performance
    agent; `memory` at its writing address for the tracker and no one else. B159.86: the lab
    agent's is the address that serves its bank, `read` alone, under the name `memory`.

    B160.11: behind the gateway each is the gateway's address with the agent's key from
    `keys`, and `memory` names its target where it is not the reading one: `memory-tracker`
    for the tracker, `memory-lab` for the lab agent. B160.40: the performance agent's two
    asks hold `workshop` there too, the plan's narrowed to `configuration`; without the
    gateway the learn service gives that agent its bench's tools in its own process.
    B160.70: the lab agent's ask holds `lab` there, the server its moves are proposed at;
    without the gateway the learn service gives it the same tools in its own process."""
    if behind_gateway(environ):
        caller = HARNESS_AGENT[agent]
        url, key = gateway_address(environ, keys or {}, caller)
        narrowed = () if agent == TRACK else ("read",)
        workshop = (
            (_behind(url, key, caller, WORKSHOP, *(PLAN_WORKSHOP if agent == PLAN else ())),)
            if agent in (PLAN, IMPLEMENT)
            else ()
        )
        moves = (_behind(url, key, caller, LAB_SERVER),) if agent == LAB else ()
        return (
            *reading_servers(environ, agent, keys),
            _behind(url, key, caller, MEMORY, *narrowed),
            *workshop,
            *moves,
        )
    memory = (
        ServerAddress(name=MEMORY, url=environ.get(TRACKER_ENV) or DEFAULT_TRACKER)
        if agent == TRACK
        else ServerAddress(name=MEMORY, url=environ.get(LAB_ENV) or DEFAULT_LAB, tools=("read",))
        if agent == LAB
        else ServerAddress(
            name=MEMORY, url=environ.get(MEMORY_ENV) or DEFAULT_MEMORY, tools=("read",)
        )
    )
    return (*reading_servers(environ), memory)


def mcp_index(
    url: str, experiment_run: int, loop: int, *, key: str | None = None, prefix: str = ""
) -> Mapping[str, object]:
    """The `memory` server's `index` tool called at `url` over MCP: its JSON answer."""
    return mcp_tool(
        url, "index", {"experiment_run": experiment_run, "loop": loop}, key=key, prefix=prefix
    )


def mcp_tool(
    url: str,
    tool: str,
    arguments: Mapping[str, object],
    *,
    key: str | None = None,
    prefix: str = "",
) -> Mapping[str, object]:
    """A tool of the `memory` server called at `url` over MCP: its JSON answer. With `key`
    the address is the gateway's: the key is the call's bearer and the tool is named with its
    target, `<prefix>_<tool>` (B160.13)."""
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    named = f"{prefix}_{tool}" if prefix else tool

    async def call() -> Mapping[str, object]:
        headers = {"authorization": f"Bearer {key}"} if key else {}
        http = create_mcp_http_client(headers=headers)
        async with http, Client(streamable_http_client(url, http_client=http)) as client:
            result = await client.call_tool(named, dict(arguments))
        text = "\n".join(b.text for b in result.content if isinstance(b, types.TextContent))
        if result.is_error:
            raise RuntimeError(text or f"the memory server refused the {tool}")
        found: object = json.loads(text) if text else {}
        return cast(Mapping[str, object], found) if isinstance(found, dict) else {}

    return asyncio.run(call())


@dataclass(frozen=True, slots=True)
class MemoryAddress:
    """Where control calls the `memory` server's writing tools: the address, and behind the
    gateway control's key and the target's name."""

    url: str
    key: str | None = field(default=None, repr=False)
    prefix: str = ""


def control_memory(environ: Mapping[str, str], keys: Mapping[str, str]) -> MemoryAddress:
    """B160.13: the gateway's address under control's key behind the gateway; the `memory`
    server's own writing address otherwise."""
    if behind_gateway(environ):
        url, key = gateway_address(environ, keys, CONTROL)
        target = harness_target(CONTROL, MEMORY)
        assert target is not None, "control is granted the memory server's writing target"
        return MemoryAddress(url=url, key=key, prefix=target)
    return MemoryAddress(url=environ.get(TRACKER_ENV) or DEFAULT_TRACKER)


def _memory(executor: "ScenariosStackExecutor") -> MemoryAddress:
    return control_memory(_environ(executor), executor.settings.keys)


def _servers(executor: "ScenariosStackExecutor", agent: str) -> list[dict[str, object]]:
    """An agent's servers as its ask holds them. Behind the gateway, with its address or the
    agent's key missing, an `EpisodeError` that says so: the ask is then not sent, and its
    answer holds the reason as the agent's error."""
    found = agent_servers(_environ(executor), agent, executor.settings.keys)
    return [s.model_dump(mode="json") for s in found]


def _environ(executor: "ScenariosStackExecutor") -> dict[str, str]:
    return {**os.environ, **executor.settings.environ}


def stack_ports(executor: "ScenariosStackExecutor") -> HarnessPorts:
    """The ports on the running stack: the registry's learn service, the `memory` server at
    its writing address, and the environment's database."""
    from habitat_control.shell.pg import database_of
    from habitat_control.shell.pg.dataset import class_counts, class_tasks

    environ = _environ(executor)
    learn = executor.services.services.get("learn")
    if learn is None:
        raise EpisodeError("the harness needs the learn service, and the registry names none")
    return HarnessPorts(
        post=learn_post(learn.url),
        contract=partial(learn_get(learn.url), CONTRACT_PATH),
        index=None,
        counts=lambda query: class_counts(database_of(environ), query),
        tasks=lambda query, department: class_tasks(database_of(environ), query, department),
    )


def learn_contract_problem(ask: Callable[[], Mapping[str, object]]) -> str | None:
    """B159.113, B159.114: the learn service's harness contract against control's, read from
    its answer at the contract's path: nothing when they agree; else why no loop may start.
    A service that does not answer is a problem too, said as such."""
    try:
        answer = ask()
    except Exception as error:
        return (
            f"the learn service did not answer when asked for its harness contract "
            f"({type(error).__name__}): no loop of the harness can start (design note 159)"
        )
    stated = answer.get(HEALTH_FIELD)
    return contract_problem(contract_digest(), stated if isinstance(stated, str) else None)


def contract_problem_of(executor: "ScenariosStackExecutor") -> str | None:
    """The stack's learn service checked before a loop of the harness (B159.113)."""
    try:
        ports = _ports(executor)
    except EpisodeError as error:
        return str(error)
    return learn_contract_problem(ports.contract) if ports.contract is not None else None


def _ports(executor: "ScenariosStackExecutor") -> HarnessPorts:
    return executor.harness_ports or stack_ports(executor)


def _meter(executor: "ScenariosStackExecutor") -> "RunMeter | None":
    return executor.settings.meter if executor.metered_on() else None


def _caps(caps: SpecCaps) -> AgentCaps:
    return AgentCaps(
        tokens=caps.tokens, iterations=caps.iterations,
        second_model_calls=caps.second_model_calls,
    )  # fmt: skip


def _spec_caps(executor: "ScenariosStackExecutor", agent: str) -> SpecCaps:
    harness = executor.spec.harness
    assert harness is not None, "the harness's port serves a spec with `harness`"
    if agent in (DIAGNOSE, REVIEW):
        return harness.diagnostic
    if agent == LAB:
        assert harness.lab is not None, "the lab agent is asked under `harness.lab`"
        return harness.lab.caps
    return harness.tracker if agent == TRACK else harness.performance


def _work(loop: int, move: int, attempt: int = 1) -> str:
    """An agent's work within its loop: the loop alone in the fixed order; with the move's
    number under the lab agent, where an agent may be asked more than once a loop."""
    named = f"{loop}-m{move}" if move else str(loop)
    return named if attempt == 1 else f"{named}-a{attempt}"


def _ask(
    executor: "ScenariosStackExecutor", agent: str, loop: str, body: Mapping[str, object]
) -> AgentRun:
    """One start of an agent beside the run: admitted against its meter, tagged, its spend
    recorded (B159.42, B159.45). A profile that serves it no model is its error."""
    try:
        return run_agent(
            executor.settings, _meter(executor), agent=agent, loop=loop,
            caps=_caps(_spec_caps(executor, agent)), body=body, post=_ports(executor).post,
        )  # fmt: skip
    except EpisodeError as error:
        return AgentRun(work=f"{agent}-{loop}", error=str(error))


def _failed(ran: AgentRun) -> str | None:
    """Why an agent's run returned nothing: not admitted, or the service did not answer."""
    if not ran.admitted:
        return ran.reason
    return (ran.error or "the learn service returned nothing") if ran.result is None else None


def use_of(result: Mapping[str, object], ran: AgentRun) -> AgentUse:
    """An agent's use from the learn service's answer: its steps, and what its second model
    cost (design note 164, B164.6)."""

    def whole(name: str) -> int:
        found = result.get(name)
        return found if isinstance(found, int) and not isinstance(found, bool) else 0

    seconds = result.get("second_model_seconds")
    return AgentUse(
        iterations=whole("iterations"), second_model_calls=whole("second_model_calls"),
        second_model_seconds=float(seconds)
        if isinstance(seconds, int | float) and not isinstance(seconds, bool) and seconds > 0
        else 0.0,
        second_model_cut_off=whole("second_model_cut_off"),
        usage=ran.usage, error=ran.error,
    )  # fmt: skip


# --- index, diagnose, the class's tasks ----------------------------------------------------------


def index_loop(
    executor: "ScenariosStackExecutor", loop: int, experiment_run: int = EXPERIMENT_RUN
) -> Indexed:
    """Move 2: the `memory` server's `index`, called by control at the writing address, the
    rows stamped with the loop's experiment run (B159.95)."""
    try:
        at = _memory(executor)
        index = _ports(executor).index or partial(mcp_index, key=at.key, prefix=at.prefix)
        found = index(at.url, experiment_run, loop)
    except Exception as error:
        # An index that fails is said, and the loop goes on.
        return Indexed(error=f"the memory server did not index: {error}")
    episodes, rows = found.get("episodes"), found.get("rows")
    return Indexed(
        episodes=episodes if isinstance(episodes, int) else 0,
        rows=rows if isinstance(rows, int) else 0,
    )


def diagnose_body(
    scope: str, question: str, servers: list[dict[str, object]], strategy: str = ""
) -> dict[str, object]:
    """What a `diagnose` posts beside the two models and the caps, which `run_agent` adds."""
    return {
        "scope": scope,
        "question": question,
        "servers": servers,
        **({"strategy": strategy} if strategy else {}),
    }


def diagnose_frame(executor: "ScenariosStackExecutor") -> dict[str, object]:
    """B160.70: what a `diagnose` will post beside its scope and its question, for the lab
    server to read a proposal's whole request with (design note 160, "How stage C is built",
    decision 3): the diagnostic agent's servers, built by the function `diagnose_loop` posts
    them with, and its caps. No key is in it: the lab agent's run has no use for another
    agent's, and the request's shape is checked without one."""
    servers = [
        {name: value for name, value in server.items() if name != "key"}
        for server in _servers(executor, DIAGNOSE)
    ]
    body = diagnose_body("", "", servers)
    frame = {name: value for name, value in body.items() if name not in ("scope", "question")}
    return {**frame, "caps": _caps(_spec_caps(executor, DIAGNOSE)).payload()}


def diagnose_loop(executor: "ScenariosStackExecutor", ask: DiagnoseAsk) -> DiagnoseAnswer:
    """B159.62: the diagnostic agent on the learn service, then each diagnosis it returned
    counted on both partitions (B159.36). A diagnosis whose class query does not run is
    refused with the reason; the loop records the others in its own run."""
    try:
        servers = _servers(executor, DIAGNOSE)
    except EpisodeError as error:
        return DiagnoseAnswer(use=AgentUse(error=str(error)))
    body = diagnose_body(ask.scope, ask.question, servers, ask.strategy)
    ran = _ask(executor, DIAGNOSE, _work(ask.loop, ask.move), body)
    failed = _failed(ran)
    if failed is not None or ran.result is None:
        return DiagnoseAnswer(use=AgentUse(usage=ran.usage, error=failed))
    result = ran.result
    refused: list[str] = []
    said = result.get("refused")
    for item in cast(list[object], said) if isinstance(said, list) else []:
        if isinstance(item, dict):
            row = cast(Mapping[str, object], item)
            refused.append(f"item {row.get('item')}: {row.get('reason')}")
        else:
            refused.append(str(item))
    found: list[Counted] = []
    counts = _ports(executor).counts
    raw = result.get("diagnoses")
    for item in cast(list[Any], raw) if isinstance(raw, list) else []:
        try:
            diagnosis = Diagnosis.model_validate(item)
        except ValidationError as error:
            refused.append(f"a diagnosis that is not one: {error.errors()[0]['msg']}")
            continue
        counted = counts(diagnosis.class_query)
        if isinstance(counted, QueryRefused):
            refused.append(f'"{diagnosis.failure_class}": {counted.reason}')
            continue
        found.append(
            Counted(record=record_of(diagnosis), diagnosis=diagnosis, counts=counted, loop=ask.loop)
        )
    return DiagnoseAnswer(diagnoses=tuple(found), refused=tuple(refused), use=use_of(result, ran))


def class_tasks(
    executor: "ScenariosStackExecutor", query: str, department: str
) -> ClassTasks | QueryRefused:
    return _ports(executor).tasks(query, department)


# --- The workshop's bench, plan and implement ----------------------------------------------------


def _attempt_ask(ask: ClassAsk, layer: LabLayer, scoped: "ScenariosStackExecutor") -> AttemptAsk:
    """The attempt a layer's learner is asked for on the class's learning visits: one
    variant, as the learners read a class loop's diagnosis (B158.19)."""
    journeys = class_journeys(ask.learning)
    incumbent = ask.config.of_agent(ask.agent)
    diagnosed = scoped.diagnosed_from(journeys, incumbent, failure_points(journeys, ask.agent))
    return AttemptAsk(
        layer=layer, step=0, attempt=1, of=1, incumbent=incumbent, diagnosed=diagnosed,
        loop=ask.loop, earlier=ask.earlier, variants=1, settings_only=True,
    )  # fmt: skip


def bench_of(executor: "ScenariosStackExecutor", ask: ClassAsk, work: str) -> Bench:
    """B159.66: the workshop's state for one ask: the context and the harness learner's
    requests on the class's learning visits (settings only: no code is written in step 3),
    their reflection model tagged with the agent's own work `work`; the department's policy
    and tools in words; the agent's model; and the specifics a change may not carry."""
    scoped = executor.for_agent(ask.agent, ask.store)
    tag = agent_tag(_meter(executor), work)
    attempts: dict[str, Any] = {}
    for layer in BENCH_LAYERS:
        if getattr(executor.spec.layers, layer) is None:
            continue
        attempt = _attempt_ask(ask, layer, scoped)
        named = scoped.round_id(0, f"{work}-{layer}")
        built = scoped.attempt_bench(attempt, named, code=False)
        attempts[layer] = scoped.attempt_request(
            attempt, named, built, earlier=attempt.earlier, tag=tag
        )
    texts, allowed = executor.leak_texts(ask.learning)
    return Bench(
        attempts=attempts, policy=allowed,
        model=ask.config.pieces(ask.agent).option or "",
        leaks=tuple(sorted(specifics(texts, allowed))),
    )  # fmt: skip


def _plan_body(
    executor: "ScenariosStackExecutor", ask: ClassAsk, agent: str, work: str
) -> dict[str, object]:
    """A `PlanAsk`'s own fields (the models and the caps are `run_agent`'s to add), and
    nothing else: the learn service forbids a field it does not know."""
    return {
        "servers": _servers(executor, agent),
        "experiment": ask.experiment,
        "loop": ask.loop,
        "agent": ask.agent,
        "department": ask.store,
        "diagnosis": ask.diagnosis.model_dump(mode="json"),
        "record": ask.record,
        "counts": ask.counts.model_dump(mode="json"),
        # The class's learning cases: the survey visits of its learning tasks (B159.56).
        "learning_cases": [v.episode for v in ask.learning],
        "bench": bench_of(executor, ask, work).model_dump(mode="json"),
        "earlier": list(ask.earlier),
        # B159.97: the strategy's part for the performance agent, when it has one.
        **({"strategy": ask.strategy} if ask.strategy else {}),
    }


def plan_change(executor: "ScenariosStackExecutor", ask: ClassAsk) -> PlanAnswer:
    """B159.64: the performance agent's plan for the diagnosis."""
    loop = _work(ask.loop, ask.move)
    try:
        body = _plan_body(executor, ask, PLAN, f"{PLAN}-{loop}")
    except EpisodeError as error:
        return PlanAnswer(error=f"the workshop's bench could not be built: {error}")
    ran = _ask(executor, PLAN, loop, body)
    failed = _failed(ran)
    if failed is not None or ran.result is None:
        return PlanAnswer(usage=ran.usage, error=failed)
    try:
        return PlanAnswer.model_validate(dict(ran.result))
    except ValidationError as error:
        return PlanAnswer(usage=ran.usage, error=f"the plan is not one: {error.errors()[0]['msg']}")


def _lines(change: AttemptResult) -> ChangeLines:
    surface: ChangeSurface = change.surface or "playbook"
    return ChangeLines(surface=surface, lines=change.lines)


def register_changes(
    executor: "ScenariosStackExecutor", ask: ChangeAsk, changes: Sequence[AttemptResult]
) -> tuple[LabConfig | None, str]:
    """B159.65: a change set's candidate, registered one surface after another, each on the
    one before it, through the registration an attempt's change goes through; or why it was
    refused (a setting outside the envelope, an artefact that is not valid)."""
    of = ask.of
    scoped = executor.for_agent(of.agent, of.store)
    incumbent = of.config.of_agent(of.agent)
    for change in changes:
        if change.refused or change.surface is None:
            return None, change.refused or "a change names no surface"
        named = scoped.round_id(ask.step, f"{IMPLEMENT}-a{ask.attempt}-{change.surface}")
        layer: LabLayer = "harness" if change.surface in ("settings", "code") else "prompt"
        attempt = AttemptAsk(
            layer=layer, step=ask.step, attempt=ask.attempt, of=2, incumbent=incumbent,
            diagnosed=None, loop=of.loop, settings_only=True,
        )  # fmt: skip
        try:
            built = scoped.attempt_bench(attempt, named, code=False)
            incumbent = scoped.register_change(
                attempt, named, change, built.context, built.profile, ()
            )
        except RefusedError as refused:
            return None, str(refused)
        except EpisodeError as error:
            return None, f"the change on {change.surface} was not registered: {error}"
    return incumbent, ""


def implement_change(executor: "ScenariosStackExecutor", ask: ChangeAsk) -> Implemented:
    """B159.65: the performance agent's change set for the plan, its candidate registered."""
    of = ask.of
    loop = _work(of.loop, of.move, ask.attempt)
    try:
        body = {
            **_plan_body(executor, of, IMPLEMENT, f"{IMPLEMENT}-{loop}"),
            # B159.93: from a diagnosis directly there is no plan, and `like` holds the
            # lines of the adopted change set to start from.
            "plan": ask.plan.model_dump(mode="json") if ask.plan is not None else None,
            "plan_record": ask.plan_record,
            "refused": ask.refused,
            **({"like": list(ask.like)} if ask.like and ask.plan is None else {}),
        }
    except EpisodeError as error:
        return Implemented(
            agent=of.agent,
            use=AgentUse(error=f"the workshop's bench could not be built: {error}"),
        )
    ran = _ask(executor, IMPLEMENT, loop, body)
    failed = _failed(ran)
    if failed is not None or ran.result is None:
        return Implemented(agent=of.agent, use=AgentUse(usage=ran.usage, error=failed))
    try:
        answer = ImplementAnswer.model_validate(dict(ran.result))
    except ValidationError as error:
        return Implemented(
            agent=of.agent,
            use=AgentUse(
                usage=ran.usage, error=f"the change set is not one: {error.errors()[0]['msg']}"
            ),
        )
    use = AgentUse(
        iterations=answer.iterations, second_model_calls=answer.second_model_calls,
        second_model_seconds=answer.second_model_seconds,
        second_model_cut_off=answer.second_model_cut_off,
        usage=answer.usage or ran.usage, error=answer.error,
    )  # fmt: skip
    if not answer.changes:
        return Implemented(agent=of.agent, summary=answer.summary, use=use)
    candidate, refused = register_changes(executor, ask, answer.changes)
    return Implemented(
        agent=of.agent, changes=tuple(_lines(c) for c in answer.changes), candidate=candidate,
        refused=refused, summary=answer.summary, use=use,
    )  # fmt: skip


# --- track ---------------------------------------------------------------------------------------


def track_loop(executor: "ScenariosStackExecutor", ask: TrackQuery) -> TrackAnswer:
    """B159.70, B159.57: the tracker agent, the only one given `memory` at its writing
    address. The entries the server acknowledged are returned beside an error."""
    try:
        servers = _servers(executor, TRACK)
    except EpisodeError as error:
        return TrackAnswer(error=str(error))
    body: dict[str, object] = {
        "servers": servers,
        "experiment": ask.experiment,
        "experiment_run": ask.experiment_run,
        "loop": ask.loop,
        "agent": ask.agent,
        "department": ask.store,
        # B159.98: an experiment run's end names no diagnosis.
        "diagnosis": ask.diagnosis.model_dump(mode="json") if ask.diagnosis is not None else None,
        "record": ask.record,
        "plan": ask.plan.model_dump(mode="json") if ask.plan is not None else None,
        "change_lines": list(ask.change_lines),
        "result": ask.result.model_dump(mode="json"),
        "figures": dict(ask.figures),
        **({"strategy": ask.strategy} if ask.strategy else {}),
    }
    ran = _ask(executor, TRACK, _work(ask.loop, ask.move), body)
    failed = _failed(ran)
    if failed is not None or ran.result is None:
        return TrackAnswer(usage=ran.usage, error=failed)
    try:
        return TrackAnswer.model_validate(dict(ran.result))
    except ValidationError as error:
        return TrackAnswer(
            usage=ran.usage, error=f"the tracker's answer is not one: {error.errors()[0]['msg']}"
        )


# --- Steps 4 and 5: the lab agent, a review, control's own entries -------------------------------


def choose(executor: "ScenariosStackExecutor", ask: ChooseAsk) -> LabAnswer:
    """B159.90: the lab agent's next move, asked in a fresh run of a few iterations. A run
    that proposed no move the lab server accepted comes back as its error with no move,
    which control treats as B159.82. B160.70: the ask holds the loop's state and what a
    `diagnose` posts, so that a proposal is checked where it is made; the answer's move is
    checked again by its caller, which trusts no agent's word."""
    try:
        servers = _servers(executor, LAB)
        frame = diagnose_frame(executor)
    except EpisodeError as error:
        return LabAnswer(error=str(error))
    body: dict[str, object] = {
        "servers": servers,
        "experiment": ask.experiment,
        "experiment_run": ask.experiment_run,
        "loop": ask.loop,
        "goals": ask.goals,
        "strategy": ask.strategy,
        "strategy_version": ask.strategy_version,
        "position": list(ask.position),
        "moves": list(ask.moves),
        "records": list(ask.records),
        "legal": [item.model_dump(mode="json") for item in ask.legal],
        "refused": ask.refused,
        **({"bank": list(ask.bank)} if ask.bank else {}),
        # B160.70: what the lab server checks a proposal against.
        "state": ask.state.model_dump(mode="json"),
        "asks": {DIAGNOSE: frame},
    }
    ran = _ask(executor, LAB, _work(ask.loop, ask.move), body)
    failed = _failed(ran)
    if failed is not None or ran.result is None:
        return LabAnswer(usage=ran.usage, error=failed)
    try:
        return LabAnswer.model_validate(dict(ran.result))
    except ValidationError as error:
        return LabAnswer(
            usage=ran.usage, error=f"the lab agent's answer is not one: {error.errors()[0]['msg']}"
        )


def review(executor: "ScenariosStackExecutor", ask: ReviewQuery) -> ReviewAnswer:
    """B159.92: the diagnostic agent's review, in a run of its own: the record as recorded,
    the experiment's other diagnoses as "<record id>: <words>", and nothing of its author's
    trajectory."""
    try:
        servers = _servers(executor, REVIEW)
    except EpisodeError as error:
        return ReviewAnswer(error=str(error))
    body: dict[str, object] = {
        "servers": servers,
        "experiment": ask.experiment,
        "loop": ask.loop,
        "record": ask.record,
        "kind": ask.kind,
        "content": dict(ask.content),
        "others": list(ask.others),
        **({"strategy": ask.strategy} if ask.strategy else {}),
    }
    ran = _ask(executor, REVIEW, _work(ask.loop, ask.move), body)
    failed = _failed(ran)
    if failed is not None or ran.result is None:
        return ReviewAnswer(usage=ran.usage, error=failed)
    try:
        return ReviewAnswer.model_validate(dict(ran.result))
    except ValidationError as error:
        return ReviewAnswer(
            usage=ran.usage, error=f"the review is not one: {error.errors()[0]['msg']}"
        )


def remember(executor: "ScenariosStackExecutor", ask: RememberAsk) -> Remembered:
    """B159.97, B159.98: an entry of control's own, written with the `memory` server's
    `remember` at the writing address, as `index` is called; when the bank holds the entry,
    its new version with `edit`. The entry is as the server acknowledged it."""
    written: dict[str, object] = {
        "bank": ask.bank, "entry": ask.entry, "content": ask.content, "about": dict(ask.about),
    }  # fmt: skip
    try:
        at = _memory(executor)
        call = _ports(executor).memory or partial(mcp_tool, key=at.key, prefix=at.prefix)
        try:
            found = call(at.url, "remember", written)
        except RuntimeError as refused:
            if "use edit" not in str(refused):
                raise
            found = call(at.url, "edit", written)
    except Exception as error:
        return Remembered(error=f"the memory server did not write the entry: {error}")
    version = found.get("version")
    return Remembered(
        entry=MemoryEntry(
            bank=ask.bank, entry=ask.entry, about=dict(ask.about), content=ask.content,
            version=version if isinstance(version, int) else 1,
        )
    )  # fmt: skip


__all__ = [
    "HarnessPorts",
    "MemoryAddress",
    "agent_servers",
    "behind_gateway",
    "bench_of",
    "choose",
    "class_tasks",
    "control_memory",
    "diagnose_loop",
    "gateway_address",
    "implement_change",
    "index_loop",
    "mcp_index",
    "mcp_tool",
    "plan_change",
    "reading_servers",
    "register_changes",
    "remember",
    "review",
    "stack_ports",
    "track_loop",
]
