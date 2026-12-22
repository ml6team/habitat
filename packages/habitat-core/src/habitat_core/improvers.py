"""Improver configs: the artefacts the improver layer changes (design notes 048 and 049). Pure.

Each improver kind has a typed config whose `kind` field names it. The seeds are the values
the improvers hard-coded before Phase 7, so a round under a seed behaves exactly as before.
A config's id is a content address at level 1, or level 2 for the meta-improver's own config,
which improves the others.
"""

import json
import math
from typing import Annotated, Final, Literal

from pydantic import Field, JsonValue, TypeAdapter, ValidationError

from .artefacts import artifact_id
from .canonical import canonical_json
from .domain import Value
from .environment import BAND
from .improver_kinds import META_KIND, ImproverKind
from .problems import Problem

IMPROVER_CONFIG_KIND: Final = "improver_config"
PREAMBLE_LIMIT: Final = 2000
ADDITION_LIMIT: Final = 2000

Selection = Literal["pareto", "current_best"]


def _none(value: object) -> bool:
    return value is None


Acceptance = Literal["strict_improvement", "improvement_or_equal"]
Preamble = Annotated[str, Field(min_length=1, max_length=PREAMBLE_LIMIT)]
Addition = Annotated[str, Field(min_length=1, max_length=ADDITION_LIMIT)]


class GepaConfig(Value):
    """GEPA over a context's instructions (note 023)."""

    kind: Literal["gepa"] = "gepa"
    minibatch: int = Field(default=3, ge=1, le=20)
    selection: Selection = "pareto"
    validation_limit: int | None = Field(default=None, ge=1, le=200)
    budget_share: float = Field(default=1.0, gt=0, le=1)
    reflection_preamble: Preamble | None = None
    # Design note 102: an equal child is accepted when it costs this share less; none keeps
    # strict improvement, and is omitted, so recorded configs keep their ids.
    tie_saving: float | None = Field(default=None, ge=0, lt=1, exclude_if=_none)


class OptimizeAnythingConfig(Value):
    """`optimize_anything` over a harness profile (note 042)."""

    kind: Literal["optimize_anything"] = "optimize_anything"
    minibatch: int = Field(default=3, ge=1, le=20)
    selection: Selection = "pareto"
    validation_limit: int | None = Field(default=None, ge=1, le=200)
    budget_share: float = Field(default=1.0, gt=0, le=1)
    objective_addition: Addition | None = None
    background_addition: Addition | None = None
    # Design note 102: as `GepaConfig.tie_saving`.
    tie_saving: float | None = Field(default=None, ge=0, lt=1, exclude_if=_none)


class EnvsearchConfig(Value):
    """The environment search (note 027): its command-line defaults."""

    kind: Literal["envsearch"] = "envsearch"
    rollouts: int = Field(default=16, ge=1)
    designs: int = Field(default=8, ge=0)
    k: int = Field(default=4, ge=1)
    keep: int = Field(default=1, ge=1)
    band: tuple[float, float] = BAND


class MetaConfig(Value):
    """The meta-improver's own config, level 2 (note 049). The seed fits one direct
    evaluation in 5 to 6 minutes on the library desk at about 15 seconds an episode: a probe
    round of 9 to 12 episodes on at most 3 validation tasks."""

    kind: Literal["meta"] = "meta"
    budget: int = Field(default=6, ge=1, le=100)
    seeds: int = Field(default=2, ge=2, le=8)
    minibatch: int = Field(default=2, ge=1, le=8)
    # Design note 102: 16, so a probe of a config with a minibatch of up to 5 on 3 validation
    # tasks can finish an iteration (2 x 3 + 2 x 5); it was 8, which none could.
    probe_episodes: int = Field(default=16, ge=1, le=200)
    # GEPA scores its start on every validation task first, so a probe round's size follows the
    # workspace's validation set unless it is capped; none leaves the probed config's own.
    probe_validation_limit: int | None = Field(default=3, ge=1, le=200)
    acceptance: Acceptance = "improvement_or_equal"
    objective_addition: Addition | None = None
    background_addition: Addition | None = None


ImproverConfig = Annotated[
    GepaConfig | OptimizeAnythingConfig | EnvsearchConfig | MetaConfig,
    Field(discriminator="kind"),
]
CONFIG_ADAPTER: Final[TypeAdapter[ImproverConfig]] = TypeAdapter(ImproverConfig)

_MODELS: Final[dict[ImproverKind, type[Value]]] = {
    "gepa": GepaConfig,
    "optimize_anything": OptimizeAnythingConfig,
    "envsearch": EnvsearchConfig,
    "meta": MetaConfig,
}

# What each improver improves, and the layer its candidates sit on (none: no agent layer).
IMPROVES: Final[dict[ImproverKind, str]] = {
    "gepa": "an agent's instructions (its context), with GEPA over episodes",
    "optimize_anything": "an agent's harness profile, with optimize_anything over episodes",
    "envsearch": "a department's train environments, searched for learnability",
    "meta": "the other improvers' configs, with optimize_anything over probe rounds",
}
PRODUCES: Final[dict[ImproverKind, str | None]] = {
    "gepa": "context",
    "optimize_anything": "harness",
    "envsearch": None,
    "meta": "improver",
}

# One sentence per field: what the meta-improver's reflection model reads, and the view shows.
FIELD_NOTES: Final[dict[ImproverKind, dict[str, str]]] = {
    "gepa": {
        "minibatch": "Train tasks per reflection: more shows the reflection model more failures "
        "per proposal and costs more episodes per iteration.",
        "selection": "Which candidate GEPA mutates next: pareto keeps every candidate best on "
        "some task in play; current_best always mutates the best so far.",
        "validation_limit": "Validation tasks every accepted candidate is scored on (a seeded "
        "subset); none means all. Fewer leaves more of the budget for proposals.",
        "budget_share": "The share of the round's episode budget the round spends, at most 1.",
        "reflection_preamble": "Text put before GEPA's reflection prompt, for example what kind "
        "of instruction to write or which failures to look for first.",
        "tie_saving": "Between equal minibatch scores, the share a child must cost less to be "
        "kept; none keeps only strictly better children.",
    },
    "optimize_anything": {
        "minibatch": "Train tasks per reflection.",
        "selection": "pareto or current_best, as for GEPA.",
        "validation_limit": "Validation tasks every accepted profile is scored on; none is all.",
        "budget_share": "The share of the round's episode budget the round spends, at most 1.",
        "objective_addition": "Text appended to the harness learner's objective.",
        "background_addition": "Text appended to the harness learner's background, after the "
        "settings' schema and the middleware catalogue.",
        "tie_saving": "Between equal minibatch scores, the share a child must cost less to be "
        "kept; none keeps only strictly better children.",
    },
    "envsearch": {
        "rollouts": "Policy rollouts per arm and target task.",
        "designs": "Designer calls per arm and target task.",
        "k": "Rollouts per evaluation of one variant.",
        "keep": "Variants per task kept in a curriculum.",
        "band": "The learnability band a variant's pass rate should sit in.",
    },
    "meta": {
        "budget": "Probe rounds one meta round may run.",
        "seeds": "Seeds per direct evaluation, at least two.",
        "minibatch": "Seeds per reflection minibatch.",
        "probe_episodes": "The episode budget of one probe round.",
        "probe_validation_limit": "The most validation tasks a probe round scores each "
        "candidate on (a seeded subset; a config's smaller limit applies); none leaves the "
        "config's own.",
        "acceptance": "Whether a proposal that ties its parent on the minibatch is kept "
        "(improvement_or_equal) or dropped (strict_improvement).",
        "objective_addition": "Text appended to the meta-improver's objective.",
        "background_addition": "Text appended to the meta-improver's background.",
    },
}


def config_kind(config: ImproverConfig) -> ImproverKind:
    return config.kind


def config_level(kind: ImproverKind) -> int:
    """1 for the object-level improvers, 2 for the meta-improver (note 049)."""
    return 2 if kind == META_KIND else 1


def seed_config(kind: ImproverKind) -> ImproverConfig:
    """Today's hard-coded defaults for the kind (B048.6)."""
    return CONFIG_ADAPTER.validate_python({"kind": kind})


def config_content(config: ImproverConfig) -> str:
    return canonical_json(config.model_dump(mode="json"))


def improver_config_id(config: ImproverConfig) -> str:
    return artifact_id(IMPROVER_CONFIG_KIND, config_level(config.kind), config_content(config))


def config_from_content(content: str) -> ImproverConfig:
    return CONFIG_ADAPTER.validate_json(content)


def config_schema(kind: ImproverKind) -> dict[str, JsonValue]:
    """The kind's JSON Schema: what the meta-improver reads (note 049)."""
    return _MODELS[kind].model_json_schema()


def config_text(config: ImproverConfig) -> str:
    """The config as a person or a reflection model reads it: indented, keys sorted."""
    return json.dumps(config.model_dump(mode="json"), indent=2, sort_keys=True)


def parse_config(text: str, kind: ImproverKind) -> ImproverConfig | Problem:
    """A config of `kind` from JSON text, or why the text is not one. A missing `kind` field
    is read as `kind`; another kind is refused."""
    try:
        data: object = json.loads(text)
    except json.JSONDecodeError as error:
        return Problem(code="not_json", message=f"not JSON: {error.msg} at line {error.lineno}")
    if not isinstance(data, dict):
        return Problem(code="invalid_config", message="invalid config: not a JSON object")
    given = data.get("kind", kind)  # type: ignore[union-attr]
    if given != kind:
        return Problem(code="other_kind", message=f"the config is of kind {given!s}, not {kind}")
    try:
        return CONFIG_ADAPTER.validate_python({**data, "kind": kind})  # type: ignore[dict-item]
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(str(p) for p in item['loc'][1:]) or 'config'}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False)
        )
        return Problem(code="invalid_config", message=f"invalid config: {details}")


def changed_fields(candidate: ImproverConfig, incumbent: ImproverConfig) -> tuple[str, ...]:
    """The fields a candidate changes, in declaration order; every field for another kind."""
    names = tuple(type(candidate).model_fields)
    if candidate.kind != incumbent.kind:
        return names
    return tuple(n for n in names if getattr(candidate, n) != getattr(incumbent, n))


def scaled_budget(budget: int, share: float) -> int:
    """`ceil(share * budget)`, at least 1: what a round under a config spends (note 048).
    Rounded first, so float error never adds an episode (0.3 * 10 is 3, not 4)."""
    return max(1, math.ceil(round(budget * share, 9)))


def round_episodes(config: ImproverConfig) -> int | None:
    """Episodes one round of a config that carries its own budget may run (note 048); none
    for configs that only scale a requested budget or run no episodes."""
    match config:
        case MetaConfig():
            return config.budget * config.probe_episodes
        case EnvsearchConfig():
            return config.rollouts
        case _:
            return None


def probe_validation_limit(meta: MetaConfig, config: ImproverConfig) -> int | None:
    """The validation tasks a probe round of `config` scores candidates on (note 049): the
    smaller of the meta config's cap and the probed config's own limit; none when neither sets
    one."""
    match config:
        case GepaConfig() | OptimizeAnythingConfig():
            own = config.validation_limit
        case _:
            own = None
    limits = [x for x in (meta.probe_validation_limit, own) if x is not None]
    return min(limits) if limits else None
