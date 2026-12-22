"""A local server's slots, from the profile's routes and its pacing (design note 124 §1).

Only roles that call repeatedly within an episode gain from a prompt the server keeps: the
agent's resolve loop and the customer simulator. Each gets one sequence per parallel episode.
Roles that call once per episode (triage, the judges, which grade one episode while the next
plays) share one spare sequence per model, so they never evict a repeated role's prompt.

    need(model) = repeated roles on it x the backend's episode slots + (1 if a single-call
                  role is on it)

taken as the largest over the workspace's agents and the departments they hold badges for.

The concurrent plan (note 124, amendment §8) sizes servers that several arms of one run call
at once: each arm's episodes in its own slots, so a server's need is the sum over the arms of
what each arm sends it, the largest over the simulator members (one arm's episodes are split
between them), plus one spare. The memory split gives each vLLM server of a plan its weights
and a share of the rest of the budget in proportion to its need (amendment §2).
"""

import math
import shlex
from collections.abc import Mapping, Sequence
from typing import Final, cast

from pydantic import BaseModel, ConfigDict

from .model_arms import Resolved, arm_modules, resolve_choices
from .problems import Problem, Problems
from .roles import resolve
from .workspace import AgentManifest, ModelsManifest, Route

REPEATED_MODULES = frozenset({"resolve"})
KEEP_ALIVE = "30m"
# Note 124, amendment §2: the memory the vLLM servers that run together share, of what the
# workstation's OS reports (research 08; step 0 replaces it with the measured total), and the
# least cache a server may be left with.
VLLM_BUDGET_GIB: Final = 104.0
VLLM_TOTAL_GIB: Final = 119.7
MIN_CACHE_GIB: Final = 1.0
# Note 124, amendment of 22 Oct 2026 (step 0 on the workstation): what a server spends besides
# its weights and its cache (activations, compiled graphs, a multimodal encoder's budget),
# 3.4 to 3.9 GiB on the four first servers; without it the smaller servers kept 0.3 to 1.2 GiB
# of cache.
VLLM_OVERHEAD_GIB: Final = 4.0


class _Value(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ModelNeed(_Value):
    """One model a plan reaches: its backend, the kinds of role one episode sends it, and the
    sequences it needs."""

    backend: str
    model: str
    roles: tuple[str, ...]
    need: int


class ServingPlan(_Value):
    profile: str
    option: str | None
    needs: tuple[ModelNeed, ...]
    # Design note 122 §2: the simulator pool's member replacing the customer's route.
    simulator: str | None = None


class ServerSetting(_Value):
    """What one backend's server must hold for a plan."""

    backend: str
    parallel: int
    loaded: int


def _kind(role: str) -> str:
    """The kind of a role for the plan: the agent's module, `customer` or `judge`."""
    parts = role.split(".")
    if parts[0] == "agent" and len(parts) == 3:
        return parts[2]
    return parts[0]


def _repeated(kind: str) -> bool:
    return kind in REPEATED_MODULES or kind == "customer"


def _episode_roles(
    models: ModelsManifest, agent: AgentManifest, department: str
) -> tuple[str, ...]:
    judges = tuple(r for r in models.roles if r.startswith("judge."))
    return (
        *(f"agent.{agent.id}.{m}" for m in agent.modules),
        f"customer.{department}",
        *judges,
    )


def _route(
    models: ModelsManifest,
    profile: str,
    role: str,
    option: Route | None,
    simulator: Route | None = None,
) -> Route | Problem:
    if option is not None and role.startswith("agent."):
        return option
    if simulator is not None and role.startswith("customer."):
        return simulator
    routes = models.profiles[profile]
    pattern = resolve(role, tuple(routes))
    if pattern is None:
        return Problem(
            code="unrouted_role",
            message=f"role {role!r} has no route in profile {profile!r}",
            file="models.yaml",
            path=f"profiles.{profile}",
        )
    return routes[pattern]


def serving_plan(
    models: ModelsManifest,
    agents: Sequence[AgentManifest],
    profile: str,
    option: str | None = None,
    *,
    simulator: str | None = None,
) -> ServingPlan | Problems:
    """The sequences each model needs under `profile`, with `option` (if any) replacing the
    agent modules' routes and `simulator` (if any, note 122 §2) the customer's."""
    if profile not in models.profiles:
        return (
            Problem(
                code="unknown_profile",
                message=f"profile {profile!r} is not declared",
                file="models.yaml",
            ),
        )
    chosen: Route | None = None
    if option is not None:
        chosen = models.options.get(profile, {}).get(option)
        if chosen is None:
            return (
                Problem(
                    code="unknown_option",
                    message=f"profile {profile!r} declares no option {option!r}",
                    file="models.yaml",
                    path=f"options.{profile}",
                ),
            )
    member: Route | None = None
    if simulator is not None:
        member = models.simulators.get(profile, {}).get(simulator)
        if member is None:
            return (
                Problem(
                    code="unknown_simulator",
                    message=f"profile {profile!r} declares no simulator {simulator!r}",
                    file="models.yaml",
                    path=f"simulators.{profile}",
                ),
            )
    best: dict[tuple[str, str], tuple[int, frozenset[str]]] = {}
    for agent in agents:
        for department in agent.badges:
            counts: dict[tuple[str, str], tuple[int, bool, set[str]]] = {}
            for role in _episode_roles(models, agent, department):
                if role not in models.roles:
                    continue
                route = _route(models, profile, role, chosen, member)
                if isinstance(route, Problem):
                    return (route,)
                key = (route.backend, route.model)
                repeated, single, kinds = counts.get(key, (0, False, set[str]()))
                kind = _kind(role)
                counts[key] = (
                    repeated + (1 if _repeated(kind) else 0),
                    single or not _repeated(kind),
                    kinds | {kind},
                )
            for key, (repeated, single, kinds) in counts.items():
                pacing = models.backends[key[0]].pacing
                episodes = pacing.slots if pacing is not None else 1
                need = repeated * episodes + (1 if single else 0)
                seen, seen_kinds = best.get(key, (0, frozenset[str]()))
                best[key] = (max(seen, need), seen_kinds | frozenset(kinds))
    return ServingPlan(
        profile=profile,
        option=option,
        simulator=simulator,
        needs=tuple(
            ModelNeed(backend=backend, model=model, roles=tuple(sorted(kinds)), need=need)
            for (backend, model), (need, kinds) in sorted(best.items())
        ),
    )


def server_settings(plan: ServingPlan) -> tuple[ServerSetting, ...]:
    """Per backend: the largest need of its models, and how many distinct models it serves."""
    backends = sorted({n.backend for n in plan.needs})
    return tuple(
        ServerSetting(
            backend=backend,
            parallel=max(n.need for n in plan.needs if n.backend == backend),
            loaded=len({n.model for n in plan.needs if n.backend == backend}),
        )
        for backend in backends
    )


def _plan_problems(models: ModelsManifest, plan: ServingPlan) -> Problems:
    where = (
        f"options.{plan.profile}.{plan.option}"
        if plan.option
        else f"simulators.{plan.profile}.{plan.simulator}"
        if plan.simulator
        else f"profiles.{plan.profile}"
    )
    label = (
        f"profile {plan.profile!r}"
        + (f" with option {plan.option!r}" if plan.option else "")
        + (f" with simulator {plan.simulator!r}" if plan.simulator else "")
    )
    problems: list[Problem] = []
    for setting in server_settings(plan):
        server = models.backends[setting.backend].server
        if server is None:
            continue
        for need in plan.needs:
            if server.parallel is None:
                break  # a vLLM server's sequences are the concurrent plan's need
            if need.backend == setting.backend and need.need > server.parallel:
                problems.append(
                    Problem(
                        code="server_slots",
                        message=(
                            f"{label}: model {need.model!r} needs {need.need} sequences on "
                            f"{setting.backend!r}, which declares {server.parallel}"
                        ),
                        file="models.yaml",
                        path=where,
                    )
                )
        if setting.loaded > (server.loaded or 1):
            problems.append(
                Problem(
                    code="server_loaded",
                    message=(
                        f"{label}: {setting.backend!r} needs {setting.loaded} loaded models, "
                        f"which declares {server.loaded or 1}"
                    ),
                    file="models.yaml",
                    path=where,
                )
            )
    return tuple(problems)


def server_problems(models: ModelsManifest, agents: Sequence[AgentManifest]) -> Problems:
    """B124.1: every profile, and every option of it, whose local backend declares a server
    that cannot hold its plan; B122.16: every simulator of it, on the profile's own agent
    routes (a crossed pool's parallel episodes meet each member)."""
    problems: list[Problem] = []
    for profile in sorted(models.profiles):
        options = (None, *sorted(models.options.get(profile, {})))
        members = sorted(models.simulators.get(profile, {}))
        plans = (
            *(serving_plan(models, agents, profile, o) for o in options),
            *(serving_plan(models, agents, profile, simulator=m) for m in members),
        )
        for found in plans:
            if isinstance(found, ServingPlan):
                problems.extend(_plan_problems(models, found))
    return tuple(problems)


def ollama_env(setting: ServerSetting) -> Mapping[str, str]:
    """The Ollama server's settings for a plan (design note 124 §1)."""
    return {
        "OLLAMA_NUM_PARALLEL": str(setting.parallel),
        "OLLAMA_MAX_LOADED_MODELS": str(setting.loaded),
        "OLLAMA_KEEP_ALIVE": KEEP_ALIVE,
    }


def llama_server_args(
    setting: ServerSetting, context_window: int, *, thinking_off: bool = False
) -> tuple[str, ...]:
    """`llama-server` flags for one model of a plan (research 08): a sequence slot per need in
    one unified cache of the route's window per slot, and cache checkpoints near each
    prompt's end, which is how hybrid and sliding-window models reuse a prompt
    (`--cache-reuse` is switched off for them). Note 156, D12: when every route on the server
    runs without reasoning, its chat template is told so, as the vLLM servers are; llama.cpp
    ignores a request's `reasoning_effort`."""
    return (
        "-np",
        str(setting.parallel),
        "--kv-unified",
        "-c",
        str(setting.parallel * context_window),
        "--ctx-checkpoints",
        "4",
        "--cache-ram",
        "2048",
        *(
            ("--chat-template-kwargs", shlex.quote('{"enable_thinking": false}'))
            if thinking_off
            else ()
        ),
    )


class Arm(_Value):
    """A model choice for the concurrent plan: every agent module on `option`, and each module
    in `modules` on its own option over it; neither is the profile's own routes."""

    option: str | None = None
    modules: tuple[tuple[str, str], ...] = ()

    def picked(self, module: str) -> str | None:
        return dict(self.modules).get(module, self.option)

    @property
    def label(self) -> str:
        if not self.option and not self.modules:
            return "the profile's routes"
        parts = ([self.option] if self.option else []) + [f"{m}={o}" for m, o in self.modules]
        return ", ".join(parts)


class ConcurrentPlan(_Value):
    profile: str
    arms: tuple[Arm, ...]
    # None: the profile's own customer route.
    members: tuple[str | None, ...]
    needs: tuple[ModelNeed, ...]


class MemoryShare(_Value):
    """One vLLM server's share of the budget: its weights, its overhead and its cache, in GiB,
    and the `--gpu-memory-utilization` that gives it that share of what the OS reports."""

    backend: str
    need: int
    weights_gib: float
    overhead_gib: float = VLLM_OVERHEAD_GIB
    cache_gib: float
    share_gib: float
    utilisation: float


def _problem(code: str, message: str, path: str | None = None) -> Problem:
    return Problem(code=code, message=message, file="models.yaml", path=path)


def _counts(
    models: ModelsManifest,
    agent: AgentManifest,
    department: str,
    profile: str,
    arm: Arm,
    member: Route | None,
) -> dict[tuple[str, str], tuple[int, bool, set[str]]] | Problem:
    """Per model one episode reaches: its repeated roles, whether a single-call role is on
    it, and the kinds of role."""
    options = models.options.get(profile, {})
    counts: dict[tuple[str, str], tuple[int, bool, set[str]]] = {}
    for role in _episode_roles(models, agent, department):
        if role not in models.roles:
            continue
        picked = arm.picked(role.split(".")[2]) if role.startswith("agent.") else None
        route = _route(models, profile, role, options[picked] if picked else None, member)
        if isinstance(route, Problem):
            return route
        key = (route.backend, route.model)
        repeated, single, kinds = counts.get(key, (0, False, set[str]()))
        kind = _kind(role)
        counts[key] = (
            repeated + (1 if _repeated(kind) else 0),
            single or not _repeated(kind),
            kinds | {kind},
        )
    return counts


def _arm_problems(models: ModelsManifest, profile: str, arms: Sequence[Arm]) -> Problems:
    declared = models.options.get(profile, {})
    named = sorted(
        {o for a in arms for o in (a.option, *(o for _, o in a.modules)) if o is not None}
    )
    return tuple(
        _problem(
            "unknown_option",
            f"profile {profile!r} declares no option {option!r}",
            f"options.{profile}",
        )
        for option in named
        if option not in declared
    )


def concurrent_plan(
    models: ModelsManifest,
    agents: Sequence[AgentManifest],
    profile: str,
    arms: Sequence[Arm],
    members: Sequence[str | None] = (),
) -> ConcurrentPlan | Problems:
    """B124.22: the sequences each model needs when `arms` play at once under `profile`, each
    arm's episodes meeting the simulator `members` (none: the profile's own customer route).
    B124.15: a plan of several arms that reaches a server marked `alone`, or a vLLM server
    that would serve two models, is refused."""
    if profile not in models.profiles:
        return (_problem("unknown_profile", f"profile {profile!r} is not declared"),)
    problems = _arm_problems(models, profile, arms)
    pool = models.simulators.get(profile, {})
    chosen = tuple(members) or (None,)
    unknown = sorted(m for m in chosen if m is not None and m not in pool)
    problems = (
        *problems,
        *(
            _problem(
                "unknown_simulator",
                f"profile {profile!r} declares no simulator {m!r}",
                f"simulators.{profile}",
            )
            for m in unknown
        ),
    )
    if problems:
        return problems
    planned = tuple(arms) or (Arm(),)
    total: dict[tuple[str, str], int] = {}
    single: set[tuple[str, str]] = set()
    kinds: dict[tuple[str, str], set[str]] = {}
    reached: dict[Arm, set[str]] = {}
    for arm in planned:
        largest: dict[tuple[str, str], int] = {}
        for member in chosen:
            for agent in agents:
                for department in agent.badges:
                    found = _counts(
                        models, agent, department, profile, arm,
                        pool[member] if member is not None else None,
                    )  # fmt: skip
                    if isinstance(found, Problem):
                        return (found,)
                    for key, (repeated, alone_call, seen) in found.items():
                        pacing = models.backends[key[0]].pacing
                        sequences = repeated * (pacing.slots if pacing is not None else 1)
                        largest[key] = max(largest.get(key, 0), sequences)
                        if alone_call:
                            single.add(key)
                        kinds.setdefault(key, set()).update(seen)
                        reached.setdefault(arm, set()).add(key[0])
        for key, sequences in largest.items():
            total[key] = total.get(key, 0) + sequences
    label = f"profile {profile!r} with {len(planned)} arms"
    if len(planned) > 1:
        for arm in planned:
            for backend in sorted(reached.get(arm, set())):
                server = models.backends[backend].server
                if server is not None and server.alone:
                    problems = (
                        *problems,
                        _problem(
                            "server_alone",
                            f"{label}: arm {arm.label} reaches {backend!r}, which runs alone; "
                            "plan it as an experiment of its own",
                            f"backends.{backend}.server",
                        ),
                    )
    keys = sorted(set(total) | single)
    for backend in sorted({b for b, _ in keys}):
        served = sorted({m for b, m in keys if b == backend})
        if models.vllm_backend(backend) and len(served) > 1:
            problems = (
                *problems,
                _problem(
                    "server_models",
                    f"{label}: vllm server {backend!r} would serve "
                    f"{' and '.join(map(repr, served))}; one vLLM process serves one model",
                    f"backends.{backend}.server",
                ),
            )
    if problems:
        return problems
    return ConcurrentPlan(
        profile=profile,
        arms=planned,
        members=chosen,
        needs=tuple(
            ModelNeed(
                backend=backend,
                model=model,
                roles=tuple(sorted(kinds.get((backend, model), set()))),
                need=total.get((backend, model), 0) + (1 if (backend, model) in single else 0),
            )
            for backend, model in keys
        ),
    )


def profile_arms(
    models: ModelsManifest, profile: str
) -> tuple[tuple[Arm, ...], tuple[str | None, ...]]:
    """The whole profile at once (amendment §3): its own routes and every option, each with
    every simulator member and the profile's own customer route; an option on a server that
    runs alone is left out, to be planned by itself."""
    options = models.options.get(profile, {})

    def alone(route: Route) -> bool:
        server = models.backends[route.backend].server
        return server is not None and server.alone

    arms = (Arm(), *(Arm(option=o) for o in sorted(options) if not alone(options[o])))
    return arms, (None, *sorted(models.simulators.get(profile, {})))


class ExperimentArms(_Value):
    """An experiment file's profile, its arms and its simulator pool (none: the profile's own
    customer route)."""

    profile: str
    arms: tuple[Arm, ...]
    members: tuple[str | None, ...]


def experiment_arms(
    data: object, models: ModelsManifest, profile: str | None, file: str
) -> ExperimentArms | Problems:
    """An experiment file's profile, its arms (each a model choice of the modules its scope
    names) and its simulator pool, read through `model_arms.resolve_choices` (note 123)."""
    resolved = resolve_choices(data, models, profile, file)
    if not isinstance(resolved, Resolved):
        return resolved
    spec = cast(dict[str, object], data) if isinstance(data, dict) else {}
    named = str(spec.get("profile") or profile or "")
    if not named or named not in models.profiles:
        return (_problem("unknown_profile", f"{file}: no profile {named!r}"),)
    modules = arm_modules(spec)
    arms: list[Arm] = []
    for found in resolved.arms:
        if found.option is None:
            arm = Arm()
        else:
            scope = modules.get(found.scope)
            arm = (
                Arm(option=found.option)
                if scope is None
                else Arm(modules=tuple((m, found.option) for m in scope))
            )
        if arm not in arms:
            arms.append(arm)
    customers = spec.get("customers")
    pool: list[str | None] = []
    if isinstance(customers, dict):
        listed = cast(dict[str, object], customers).get("pool")
        if isinstance(listed, list):
            pool = [str(m) for m in cast(list[object], listed)]
    return ExperimentArms(
        profile=named, arms=tuple(arms) or (Arm(),), members=tuple(pool) or (None,)
    )


class MemorySplit(_Value):
    """A plan's vLLM servers and their shares; none when the plan has no vLLM server."""

    shares: tuple[MemoryShare, ...]


def memory_split(models: ModelsManifest, plan: ConcurrentPlan) -> MemorySplit | Problems:
    """B124.23: each vLLM server of the plan gets its weights and its overhead, and the rest of
    the budget in proportion to its need; B124.15: refused when the weights and overheads
    leave less than 1 GiB of cache per server."""
    needs: dict[str, int] = {}
    for need in plan.needs:
        if models.vllm_backend(need.backend):
            needs[need.backend] = needs.get(need.backend, 0) + need.need
    if not needs:
        return MemorySplit(shares=())
    weights: dict[str, float] = {}
    for backend in needs:
        server = models.backends[backend].server
        assert server is not None  # a vLLM backend declares its server
        assert server.weights_gib is not None  # B124.14
        weights[backend] = server.weights_gib
    fixed = sum(weights.values()) + VLLM_OVERHEAD_GIB * len(needs)
    cache = VLLM_BUDGET_GIB - fixed
    if cache < MIN_CACHE_GIB * len(needs):
        return (
            _problem(
                "server_memory",
                f"profile {plan.profile!r}: the weights of {', '.join(sorted(needs))} "
                f"({sum(weights.values()):g} GiB) and their overheads "
                f"({VLLM_OVERHEAD_GIB:g} GiB each) leave {cache:g} GiB of the "
                f"{VLLM_BUDGET_GIB:g} GiB budget, less than {MIN_CACHE_GIB:g} GiB of cache "
                "per server",
            ),
        )
    total = sum(needs.values())
    shares: list[MemoryShare] = []
    for backend in sorted(needs):
        part = cache * needs[backend] / total
        share = weights[backend] + VLLM_OVERHEAD_GIB + part
        shares.append(
            MemoryShare(
                backend=backend,
                need=needs[backend],
                weights_gib=weights[backend],
                cache_gib=part,
                share_gib=share,
                utilisation=math.floor(share / VLLM_TOTAL_GIB * 100) / 100,
            )
        )
    return MemorySplit(shares=tuple(shares))


# Design note 124, amendment §3: the pinned vLLM image, each family's parsers (the names
# registered in v0.32.0's source), and how long a bring-up waits for one server to answer.
VLLM_IMAGE: Final = "vllm/vllm-openai:v0.32.0"
VLLM_PARSERS: Final[Mapping[str, tuple[str, str]]] = {
    "qwen": ("qwen3_coder", "qwen3"),
    "gemma": ("gemma4", "gemma4"),
    "gpt-oss": ("openai", "openai_gptoss"),
}
DEFAULT_WINDOW: Final = 16384
STARTUP_MINUTES: Final = 30
CONTAINER_PREFIX: Final = "habitat-ws-"
# B124.26: every file the servers write on the workstation is under one directory, a shell
# word expanded there (`make workstation-up WORKSTATION_DIR=...` sets it).
WORKSTATION_DIR: Final = "${HABITAT_DIR:-$HOME/habitat}"


class VllmServer(_Value):
    """One vLLM server of a plan, with everything its command needs."""

    backend: str
    model: str
    weights: str
    port: int
    family: str
    quantization: str | None
    need: int
    window: int
    utilisation: float
    thinking_off: bool

    @property
    def container(self) -> str:
        return CONTAINER_PREFIX + self.backend.removeprefix("ws_").replace("_", "-")


def plan_routes(models: ModelsManifest, plan: ConcurrentPlan) -> list[Route]:
    """Every route an episode of the plan may take: the profile's, the arms' options and the
    members'."""
    options = models.options.get(plan.profile, {})
    pool = models.simulators.get(plan.profile, {})
    chosen = {o for a in plan.arms for o in (a.option, *(o for _, o in a.modules)) if o}
    return [
        *models.profiles[plan.profile].values(),
        *(options[o] for o in sorted(chosen)),
        *(pool[m] for m in plan.members if m is not None),
    ]


class VllmPlan(_Value):
    servers: tuple[VllmServer, ...]


def vllm_servers(models: ModelsManifest, plan: ConcurrentPlan) -> VllmPlan | Problems:
    """The plan's vLLM servers, sized by its needs and its memory split (B124.16)."""
    found_split = memory_split(models, plan)
    if not isinstance(found_split, MemorySplit):
        return found_split
    split = {s.backend: s for s in found_split.shares}
    routes = plan_routes(models, plan)
    found: list[VllmServer] = []
    for need in plan.needs:
        if need.backend not in split:
            continue
        server = models.backends[need.backend].server
        assert server is not None  # a vLLM backend declares its server
        assert server.weights is not None  # B124.14
        assert server.port is not None
        assert server.family is not None
        mine = [r for r in routes if r.backend == need.backend]
        found.append(
            VllmServer(
                backend=need.backend,
                model=need.model,
                weights=server.weights,
                port=server.port,
                family=server.family,
                quantization=server.quantization,
                need=split[need.backend].need,
                window=max((r.context_window or 0 for r in mine), default=0) or DEFAULT_WINDOW,
                utilisation=split[need.backend].utilisation,
                thinking_off=all(r.reasoning_effort == "none" for r in mine),
            )
        )
    return VllmPlan(servers=tuple(found))


def vllm_args(server: VllmServer) -> tuple[str, ...]:
    """B124.16: one server's `docker run` words, bound to the workstation's loopback."""
    tool, reasoning = VLLM_PARSERS[server.family]
    return (
        "docker", "run", "-d", "--name", server.container, "--restart", "unless-stopped",
        "--gpus", "all", "--ipc=host", "-p", f"127.0.0.1:{server.port}:8000",
        "-v", f'"{WORKSTATION_DIR}/huggingface:/root/.cache/huggingface"', "-e", "HF_TOKEN",
        VLLM_IMAGE, server.weights,
        "--served-model-name", shlex.quote(server.model),
        "--max-num-seqs", str(server.need),
        "--max-model-len", str(server.window),
        "--gpu-memory-utilization", f"{server.utilisation:.2f}",
        "--enable-prefix-caching", "--enable-prompt-tokens-details",
        "--enable-auto-tool-choice", "--tool-call-parser", tool, "--reasoning-parser", reasoning,
        *(("--quantization", server.quantization) if server.quantization else ()),
        *(
            ("--default-chat-template-kwargs", shlex.quote('{"enable_thinking": false}'))
            if server.thinking_off
            else ()
        ),
    )  # fmt: skip


def tunnel_command(host: str, ports: Sequence[int]) -> tuple[str, ...]:
    """B124.17: one `ssh -N` forwarding each port from `host`'s loopback to this machine's."""
    forwards = [w for p in sorted(set(ports)) for w in ("-L", f"{p}:127.0.0.1:{p}")]
    return (
        "ssh", "-N", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=30",
        *forwards, host,
    )  # fmt: skip


def bring_up_script(servers: Sequence[VllmServer]) -> str:
    """The workstation's bring-up (amendment §3): its directory made and entered (B124.26), the
    page cache dropped, the running servers removed, then each server started after the
    previous one answers (vLLM#46307), and each one's maximum concurrency from its log beside
    its need."""
    lines = [
        "#!/usr/bin/env bash",
        "# Written by `habitat serve-plan --script` (design note 124, amendment §3).",
        "set -euo pipefail",
        f'HABITAT_DIR="{WORKSTATION_DIR}"',
        'mkdir -p "$HABITAT_DIR/huggingface"',
        'cd "$HABITAT_DIR"',
        "sudo -n sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches' 2>/dev/null \\",
        "  || echo 'could not drop the page cache: run sudo sh -c \"sync; echo 3 > "
        "/proc/sys/vm/drop_caches\" first' >&2",
        f"old=$(docker ps -aq --filter name='^{CONTAINER_PREFIX}')",
        'if [ -n "$old" ]; then docker rm -f $old >/dev/null; fi',
        "wait_for() {  # name port",
        f"  for _ in $(seq 1 {STARTUP_MINUTES * 6}); do",
        '    if curl -sf "http://127.0.0.1:$2/v1/models" >/dev/null; then echo "$1 up"; '
        "return 0; fi",
        '    if [ "$(docker inspect -f "{{.State.Running}}" "$1")" != true ]; then',
        '      echo "$1 stopped:" >&2; docker logs --tail 40 "$1" >&2; return 1',
        "    fi",
        "    sleep 10",
        "  done",
        f'  echo "$1 did not answer within {STARTUP_MINUTES} minutes" >&2; return 1',
        "}",
    ]
    for server in servers:
        lines.append(f"# {server.backend}: {server.model}, {server.need} sequences")
        lines.append(" ".join(vllm_args(server)) + " >/dev/null")
        lines.append(f"wait_for {server.container} {server.port}")
    for server in servers:
        lines.append(
            f'echo "{server.backend} needs {server.need}: $(docker logs {server.container} 2>&1 '
            "| grep -i 'maximum concurrency' | tail -1)\""
        )
    return "\n".join(lines) + "\n"
