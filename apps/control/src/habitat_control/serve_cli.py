"""`habitat serve-plan`'s commands, tunnel and bring-up script (design note 124 §6 and
amendment §3): which servers a profile or an experiment calls, sized by its concurrent plan.

Without an experiment the plan is the whole profile, every option and simulator member at
once; an option on a server that runs alone is planned by itself. With one, it is the
experiment's arms and pool on the experiment's own profile.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml
from habitat_core.problems import Problem, Problems
from habitat_core.serving import (
    Arm,
    ConcurrentPlan,
    ExperimentArms,
    ServerSetting,
    VllmPlan,
    VllmServer,
    concurrent_plan,
    experiment_arms,
    llama_server_args,
    plan_routes,
    profile_arms,
    vllm_args,
    vllm_servers,
)
from habitat_core.workspace import Workspace

EXPERIMENTS = "experiments"


def _problem(message: str) -> Problem:
    return Problem(code="serve_plan", message=message, file="models.yaml")


def experiment_file(found: Workspace, root: Path, name: str) -> Path:
    """A path as given, or `constitution/experiments/<name>.yaml`."""
    given = Path(name)
    if given.suffix in (".yaml", ".yml") and given.is_file():
        return given
    return root / found.habitat.constitution / EXPERIMENTS / f"{name}.yaml"


@dataclass(frozen=True)
class Planned:
    """The profile, and the plans whose servers run."""

    profile: str
    plans: tuple[ConcurrentPlan, ...]


def plans(
    found: Workspace, root: Path, profile: str | None, experiment: str | None
) -> Planned | Problems:
    """The profile and the plans whose servers run: an experiment's one plan (B124.24), or the
    whole profile's and one per option on a server that runs alone."""
    models = found.models
    if experiment is not None:
        path = experiment_file(found, root, experiment)
        if not path.is_file():
            return (_problem(f"no experiment {experiment!r}: no {path.name} in {path.parent}"),)
        data: object = yaml.safe_load(path.read_text(encoding="utf-8"))
        spec = cast(dict[str, object], data) if isinstance(data, dict) else {}
        named = spec.get("profile")
        if profile is not None and named is not None and named != profile:
            return (
                _problem(
                    f"the experiment {experiment!r} is for the profile {named!r}, not {profile!r}"
                ),
            )
        read = experiment_arms(spec, models, profile, path.name)
        if not isinstance(read, ExperimentArms):
            return read
        plan = concurrent_plan(models, found.agents, read.profile, read.arms, read.members)
        return plan if isinstance(plan, tuple) else Planned(read.profile, (plan,))
    chosen = profile or "local_fast"
    if chosen not in models.profiles:
        return (_problem(f"profile {chosen!r} is not declared"),)
    arms, members = profile_arms(models, chosen)
    whole = concurrent_plan(models, found.agents, chosen, arms, members)
    if isinstance(whole, tuple):
        return whole
    found_plans = [whole]
    for option in sorted(models.options.get(chosen, {})):
        if Arm(option=option) in arms:
            continue
        alone = concurrent_plan(models, found.agents, chosen, (Arm(option=option),), members)
        if isinstance(alone, tuple):
            return alone
        found_plans.append(alone)
    return Planned(chosen, tuple(found_plans))


def servers(found: Workspace, chosen: tuple[ConcurrentPlan, ...]) -> list[VllmServer] | Problems:
    """Every vLLM server of the plans, each once, from the first plan that reaches it."""
    seen: dict[str, VllmServer] = {}
    for plan in chosen:
        found_servers = vllm_servers(found.models, plan)
        if not isinstance(found_servers, VllmPlan):
            return found_servers
        for server in found_servers.servers:
            seen.setdefault(server.backend, server)
    return [seen[b] for b in sorted(seen)]


def llama_lines(found: Workspace, chosen: tuple[ConcurrentPlan, ...]) -> list[str]:
    """`# <backend>` and its `llama-server` command for every llama server the plans reach,
    with its declared slots (B124.13). It asks for no key, so it listens on this machine only
    unless LLAMA_HOST names an address."""
    models = found.models
    routes = [r for plan in chosen for r in plan_routes(found.models, plan)]
    lines: list[str] = []
    for name in sorted({r.backend for r in routes}):
        server = models.backends[name].server
        if (
            server is None
            or server.engine != "llama"
            or server.weights is None
            or server.port is None
            or server.parallel is None
            or server.loaded is None
        ):
            continue
        mine = [r for r in routes if r.backend == name]
        window = max((r.context_window or 0 for r in mine), default=0) or 16384
        setting = ServerSetting(backend=name, parallel=server.parallel, loaded=server.loaded)
        lines.append(f"# {name} ({mine[0].model})")
        lines.append(
            " ".join(
                (
                    "llama-server", "-hf", server.weights, "--alias", mine[0].model,
                    "--host", "${LLAMA_HOST:-127.0.0.1}", "--port", str(server.port),
                    *llama_server_args(
                        setting,
                        window,
                        thinking_off=all(r.reasoning_effort == "none" for r in mine),
                    ),
                    "--jinja", "--metrics",
                )
            )
        )  # fmt: skip
    return lines


def command_lines(found: Workspace, chosen: tuple[ConcurrentPlan, ...]) -> list[str] | Problems:
    """B124.13, B124.16: each server's command, `# <backend>` above it."""
    found_servers = servers(found, chosen)
    if isinstance(found_servers, tuple):
        return found_servers
    lines = llama_lines(found, chosen)
    for server in found_servers:
        lines.append(
            f"# {server.backend} ({server.model}): {server.need} sequences, "
            f"--gpu-memory-utilization {server.utilisation:.2f}"
        )
        lines.append(" ".join(vllm_args(server)))
    return lines


def ports(found: Workspace, chosen: tuple[ConcurrentPlan, ...]) -> list[int]:
    """Every server port the plans reach (B124.17)."""
    models = found.models
    reached = {r.backend for plan in chosen for r in plan_routes(models, plan)}
    return sorted(
        server.port
        for name in reached
        if (server := models.backends[name].server) is not None and server.port is not None
    )
