"""Experiments name models and reasoning levels, resolved against the profile's routes (design
note 123 §1; plan decision 27). Pure.

An experiment file states its profile, a baseline (the profile's own route, stated) and the
models under test with the reasoning levels to try on each. One pre-pass, run by every loader
of an experiment file before the spec is parsed, resolves each pair to exactly one of the
profile's options and writes the resolved option labels where the runners read them. It
returns the arm table, each arm with its model, reasoning level, option (none for the
baseline) and its route's digest, so a repointed option changes what the registration records.

Where the pairs are, by kind:
- `frontier`: each entry of `roles` (the role is the module searched);
- `layers` and `comparison`: `layers.model` (every module of the agent; a comparison's
  `layers.model.roles` when it names them);
- `configuration_frontier`: each entry of `agents` (its `modules`), whose pairs become its
  `arms`, the baseline first.
"""

import copy
from collections.abc import Iterator, Mapping, Sequence
from typing import Final, Literal, cast

from pydantic import BaseModel, ConfigDict, JsonValue

from .canonical import canonical_json, sha256_hex
from .problems import Problem, Problems
from .roles import resolve
from .workspace import ModelsManifest, Route

Reasoning = Literal["none", "low", "medium", "high", "default"]
LEVELS: Final[tuple[str, ...]] = ("none", "low", "medium", "high", "default")
MODEL_KINDS: Final[tuple[str, ...]] = ("frontier", "layers", "comparison", "configuration_frontier")
NEW_FORM: Final = (
    "name models and reasoning levels instead of option labels: `baseline: {model, reasoning}` "
    "and `models: {<model>: [<levels>]}` (design note 123, plan decision 27)"
)


class ResolvedArm(BaseModel):
    """One arm: a model at a reasoning level, the option it resolved to (none: the profile's
    own route, the baseline) and its route's digest; `scope` is the role, layer or agent."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    scope: str
    model: str
    reasoning: Reasoning
    option: str | None
    digest: str


class Resolved(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    data: JsonValue
    arms: tuple[ResolvedArm, ...]


def level_of(route: Route) -> str:
    return route.reasoning_effort or "default"


def route_digest(route: Route) -> str:
    return "sha256:" + sha256_hex(canonical_json(route.model_dump(mode="json")))


def arm_label(arm: ResolvedArm) -> str:
    """How a report names an arm: its model and reasoning level, never its option."""
    return f"{arm.model} @ {arm.reasoning}"


class _RefusedError(Exception):
    def __init__(self, problems: Sequence[Problem]) -> None:
        super().__init__("refused")
        self.problems = tuple(problems)


def _agent_roles(models: ModelsManifest, agent: str, modules: Sequence[str] | None) -> list[str]:
    declared = [r for r in models.roles if r.startswith(f"agent.{agent}.")]
    if modules is None:
        return declared
    return [f"agent.{agent}.{m}" for m in modules if f"agent.{agent}.{m}" in declared]


def _resolve_scope(
    entry: Mapping[str, object],
    *,
    scope: str,
    roles: Sequence[str],
    models: ModelsManifest,
    profile: str,
    file: str,
    path: str,
) -> tuple[list[str], list[ResolvedArm]]:
    """One scope's pairs: the options its listed pairs resolve to, and its arm table."""

    def problem(message: str, where: str) -> Problem:
        return Problem(code="model_choice", message=message, file=file, path=where)

    if "options" in entry:
        raise _RefusedError([problem(f"`options` lists labels; {NEW_FORM}", f"{path}.options")])
    baseline = entry.get("baseline")
    listed = entry.get("models")
    # Design note 144 §3: `catalogue: profile` takes every option the profile declares, so
    # the models under test may be left out.
    from_profile = entry.get("catalogue") == "profile"
    if from_profile and listed is None:
        listed = {}
    if not isinstance(baseline, dict) or not isinstance(listed, dict):
        raise _RefusedError(
            [problem(f"a baseline and the models under test are required; {NEW_FORM}", path)]
        )
    base = cast(dict[str, object], baseline)
    base_model, base_level = str(base.get("model", "")), str(base.get("reasoning", ""))
    found: list[Problem] = []
    table = models.profiles[profile]
    patterns = tuple(table)
    own = [table[p] for r in roles if (p := resolve(r, patterns)) is not None]
    if not own:
        found.append(problem(f"the profile {profile!r} routes none of the agent's roles", path))
    mismatched = [r for r in own if (r.model, level_of(r)) != (base_model, base_level)]
    if mismatched:
        actual = mismatched[0]
        found.append(
            problem(
                f"the baseline {base_model} at {base_level} is not the profile's route for "
                f"{scope}: that is {actual.model} at {level_of(actual)}",
                f"{path}.baseline",
            )
        )
    options = models.options.get(profile, {})
    labels: list[str] = []
    arms: list[ResolvedArm] = []
    if own and not mismatched:
        arms.append(
            ResolvedArm(
                scope=scope, model=base_model, reasoning=cast(Reasoning, base_level),
                option=None, digest=route_digest(own[0]),
            )
        )  # fmt: skip
    for model, levels in cast(dict[str, object], listed).items():
        if not isinstance(levels, list):
            found.append(problem(f"{model}: list its reasoning levels", f"{path}.models.{model}"))
            continue
        named = [str(v) for v in cast(list[object], levels)]
        for level in sorted({v for v in named if named.count(v) > 1}):
            found.append(
                problem(f"{model} lists the level {level} twice", f"{path}.models.{model}")
            )
        for level in dict.fromkeys(named):
            if level not in LEVELS:
                found.append(
                    problem(f"{model}: {level!r} is not a reasoning level", f"{path}.models")
                )
                continue
            if (model, level) == (base_model, base_level):
                continue  # the baseline arm, on the profile's route
            serving = sorted(
                name for name, r in options.items() if (r.model, level_of(r)) == (model, level)
            )
            if not serving:
                found.append(
                    problem(
                        f"the profile {profile!r} has no route for {model!r} at {level}",
                        f"{path}.models.{model}",
                    )
                )
            elif len(serving) > 1:
                found.append(
                    problem(
                        f"{model} at {level} is served by two routes of {profile!r}: "
                        + ", ".join(serving),
                        f"{path}.models.{model}",
                    )
                )
            else:
                labels.append(serving[0])
                arms.append(
                    ResolvedArm(
                        scope=scope, model=model, reasoning=level,
                        option=serving[0], digest=route_digest(options[serving[0]]),
                    )
                )  # fmt: skip
    if from_profile:
        # Design note 144 §3: the catalogue, in the profile's order: every option but those
        # left out and the baseline's own route, each an arm the serving plan serves.
        left = entry.get("leave_out")
        leave: set[str] = (
            {str(v) for v in cast(list[object], left)} if isinstance(left, list) else set()
        )
        for name, route in options.items():
            level = level_of(route)
            if name in leave or name in labels or (route.model, level) == (base_model, base_level):
                continue
            labels.append(name)
            arms.append(
                ResolvedArm(
                    scope=scope, model=route.model, reasoning=cast(Reasoning, level),
                    option=name, digest=route_digest(route),
                )
            )  # fmt: skip
    if found:
        raise _RefusedError(found)
    return labels, arms


Scope = tuple[str, str, list[str] | None, dict[str, object]]


def _names(value: object) -> list[str] | None:
    return [str(v) for v in cast(list[object], value)] if isinstance(value, list) else None


def _scopes(data: dict[str, object]) -> Iterator[Scope]:
    """(scope, path, modules or none for all, the entry holding the pairs)."""
    kind = data.get("kind")
    if kind == "frontier":
        for index, role in enumerate(cast(list[object], data.get("roles") or [])):
            if isinstance(role, dict):
                entry = cast(dict[str, object], role)
                name = str(entry.get("role", ""))
                yield name, f"roles.{index}", [name], entry
    elif kind in ("layers", "comparison"):
        layers = data.get("layers")
        if isinstance(layers, dict):
            model = cast(dict[str, object], layers).get("model")
            if isinstance(model, dict):
                entry = cast(dict[str, object], model)
                yield "model", "layers.model", _names(entry.get("roles")), entry
    elif kind == "configuration_frontier":
        for index, agent in enumerate(cast(list[object], data.get("agents") or [])):
            if isinstance(agent, dict):
                entry = cast(dict[str, object], agent)
                name = str(entry.get("agent", ""))
                yield name, f"agents.{index}", _names(entry.get("modules")), entry


def arm_modules(data: Mapping[str, object]) -> dict[str, tuple[str, ...] | None]:
    """Per scope of an experiment file, the agent modules its arms run on (none: every
    module), as the runners apply them (design note 124, amendment §8)."""
    return {
        scope: tuple(modules) if modules is not None else None
        for scope, _, modules, _ in _scopes(dict(data))
    }


def resolve_choices(
    data: object, models: ModelsManifest, profile: str | None, file: str
) -> Resolved | Problems:
    """B123.1, B123.2, B123.5: the spec's data with every scope's pairs resolved, and the arm
    table; or every problem, naming the pair or the field. Kinds without model choices pass
    through unchanged. `profile` none (a synthetic world, which serves nothing): the spec's
    own."""
    if not isinstance(data, dict) or cast(dict[str, object], data).get("kind") not in MODEL_KINDS:
        return Resolved(data=cast(JsonValue, data), arms=())
    spec = copy.deepcopy(cast(dict[str, object], data))  # the caller's data stays as it was
    named = spec.get("profile")
    if named is None:
        return (
            Problem(
                code="model_choice",
                message="an experiment names its profile (design note 123, plan decision 27)",
                file=file,
                path="profile",
            ),
        )
    profile = profile or str(named)
    if named != profile:
        return (
            Problem(
                code="model_choice",
                message=f"the experiment is for the profile {named!r}, the run's is {profile!r}",
                file=file,
                path="profile",
            ),
        )
    if profile not in models.profiles:
        return (
            Problem(
                code="model_choice", message=f"no profile {profile!r}", file=file, path="profile"
            ),
        )
    agent = str(spec.get("agent", ""))
    problems: list[Problem] = []
    arms: list[ResolvedArm] = []
    for scope, path, modules, entry in _scopes(spec):
        owner = agent or scope
        roles = _agent_roles(models, owner, modules)
        if spec.get("subject") == "scenarios":
            # Design note 143: a spec over the scenarios configures every agent's model, so
            # the baseline is every agent's route.
            roles = [r for r in models.roles if r.startswith("agent.")]
        try:
            labels, found = _resolve_scope(
                entry, scope=scope, roles=roles, models=models, profile=profile, file=file,
                path=path,
            )  # fmt: skip
        except _RefusedError as refused:
            problems.extend(refused.problems)
            continue
        arms.extend(found)
        rest = {k: v for k, v in entry.items() if k not in ("baseline", "models")}
        if spec.get("kind") == "configuration_frontier":
            rest["arms"] = [a.model_dump(mode="json") for a in found]
        else:
            rest["options"] = labels
        entry.clear()
        entry.update(rest)
    if problems:
        return tuple(problems)
    if spec.get("kind") != "configuration_frontier":
        spec["arms"] = [a.model_dump(mode="json") for a in arms]
    return Resolved(data=cast(JsonValue, spec), arms=tuple(arms))
