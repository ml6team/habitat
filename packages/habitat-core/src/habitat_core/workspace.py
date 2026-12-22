"""Workspace manifest values and cross-file validation (design note 002).

Pure: callers parse the files (habitat-sdk) and pass plain data in. Validation
collects every problem with its file and field path.
"""

from typing import Annotated, Final, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    field_validator,
    model_validator,
)

from .demand import FloorSettings
from .gate import EpisodeCeiling
from .improver_kinds import ImproverKind
from .pacing import Pacing
from .problems import Problem, Problems
from .roles import is_pattern, is_role
from .secrets import credential_paths

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
EnvName = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]*$")]
# Design note 099: a model option's name, served after `@` in its route's name.
OptionName = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]*$")]


class Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PackDecl(Manifest):
    source: str
    options: dict[str, JsonValue] = Field(default_factory=dict)


class PackManifest(Manifest):
    """`habitat-pack.yaml` at a pack's root (design note 012)."""

    version: Literal[0]
    name: Identifier
    module: Annotated[str, Field(pattern=r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)*$")]
    mode: Literal["twin", "shadow"] = "twin"
    domains: tuple[str, ...] = Field(min_length=1)


class HabitatManifest(Manifest):
    version: Literal[0]
    name: Identifier | str
    packs: dict[Identifier, PackDecl]
    org: str = "org.yaml"
    agents: str = "agents"
    models: str = "models.yaml"
    telemetry: str = "telemetry.yaml"
    constitution: str = "constitution"
    # Added in Phase 4 (design note 031): the floor's hours and demand, an environment file.
    floor: str | None = None
    # Added for v1 (design note 071): the price table, US dollars per million tokens.
    prices: str | None = None


class Department(Manifest):
    id: Identifier
    name: str
    pack: Identifier
    domain: str
    seats: int = Field(default=2, ge=1, le=8)
    # Added in Phase 4 (design note 030): how the room presents itself on the floor.
    title: str | None = None
    sign: str | None = None
    icon: str | None = None
    # Design note 145 §2f: the business function the room shows by its glyph (one of a fixed
    # twelve; none or another reads as the department's initials), whether its cases come from a
    # requester (false: they arrive in its tray and no visitor is drawn), and the organisation it
    # belongs to, by name, when an environment holds more than one (a wing of the building).
    function: str | None = None
    requester: bool = True
    organisation: str | None = None


class Vocabulary(Manifest):
    """Design note 145 §2f: the nouns an environment renames on the floor; a plural it does not
    give is the singular with an "s". The agent, the system and the change keep their words."""

    case: str | None = None
    cases: str | None = None
    source: str | None = None
    person: str | None = None
    department: str | None = None


class EnvironmentDecl(Manifest):
    """Design note 126: departments or units working together. `process` is the department
    whose tasks are the environment's processes (journeys: a customer's agent visiting the
    units in turn, note 127); `agents` the agent that serves each unit in a process; `demo`
    marks an environment built to show what Habitat does."""

    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]*$")]
    name: str
    demo: bool = False
    units: tuple[Identifier, ...] = Field(min_length=1)
    process: Identifier | None = None
    agents: dict[Identifier, Identifier] = Field(default_factory=dict[str, str])
    # Design note 145 §2f: its words for the floor's nouns; none, the defaults.
    vocabulary: Vocabulary | None = None

    @property
    def departments(self) -> tuple[str, ...]:
        """The units, then the process department."""
        return (*self.units, *((self.process,) if self.process else ()))


# Design note 143 (decision 14): the process every seat of a team holds, so no role owns it.
TEAM_PROCESS: Final = "transfer"


class TeamRole(Manifest):
    """Design note 133: one role of a department's team, played by one agent holding the
    department's badge, owning processes from the pack's catalogue (note 044)."""

    agent: Identifier
    title: str
    processes: tuple[str, ...] = Field(min_length=1)


class Team(Manifest):
    """Design note 133: a department's team; `front` is the role that takes every
    conversation."""

    front: Identifier
    roles: tuple[TeamRole, ...] = Field(min_length=1)

    def role(self, agent: str) -> TeamRole | None:
        return next((r for r in self.roles if r.agent == agent), None)


class OrgManifest(Manifest):
    version: Literal[0]
    departments: tuple[Department, ...] = Field(min_length=1)
    allocation: Literal["fixed", "roaming"] = "fixed"
    human_desk: bool = True
    # Design note 126: the environments the departments form; omitted when there are none.
    environments: tuple[EnvironmentDecl, ...] = Field(default=(), exclude_if=lambda v: not v)
    # Design note 133: a department's team of roles; omitted when there are none, and a
    # department without one is played by its agent alone.
    teams: dict[Identifier, Team] = Field(
        default_factory=dict[str, Team], exclude_if=lambda v: not v
    )


def environment_of(org: OrgManifest, department: str) -> EnvironmentDecl | None:
    """The environment a department belongs to, as a unit or as its process; none for a
    department in no environment, which is an environment of its own (note 126)."""
    return next((e for e in org.environments if department in e.departments), None)


def process_environment(org: OrgManifest, department: str) -> EnvironmentDecl | None:
    """The environment whose processes are this department's tasks, or none."""
    return next((e for e in org.environments if e.process == department), None)


def process_departments(org: OrgManifest) -> frozenset[str]:
    """Departments whose tasks are an environment's processes (journeys), not units' work."""
    return frozenset(e.process for e in org.environments if e.process is not None)


class AgentManifest(Manifest):
    version: Literal[0]
    id: Identifier
    name: str
    role_card: str
    badges: tuple[Identifier, ...]
    harness: str
    modules: tuple[Identifier, ...] = Field(min_length=1)
    retrieves: bool = False
    # Design note 145 §2f: an optional look (a role sprite) the environment assigns; none is the
    # neutral figure.
    look: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_owned_model(cls, data: object) -> object:
        """B121.9: owned model training was removed, and the field that asked for it with it."""
        found: object = data
        if isinstance(found, dict) and "owned_model" in found:
            raise ValueError(
                "owned_model was removed with owned model training (note 121); delete the field"
            )
        return data


class ServerSlots(Manifest):
    """A local server's capacity (design note 124): sequences it keeps per loaded model
    (`OLLAMA_NUM_PARALLEL`, `llama-server -np`) and models it keeps loaded at once. A vLLM
    server (note 124, amendment §1) declares no sequences: its `--max-num-seqs` is its need in
    the concurrent plan; it declares what its command needs instead (B124.14)."""

    engine: Literal["llama", "vllm"] = "llama"
    parallel: int | None = Field(default=None, ge=1, le=256)
    loaded: int | None = Field(default=None, ge=1, le=16)
    # A llama-server or vLLM backend (note 124 §6): the checkpoint it loads (`-hf`, or vLLM's
    # model argument) and its host port.
    weights: str | None = Field(default=None, min_length=1)
    port: int | None = Field(default=None, ge=1024, le=65535)
    # vLLM only: the weights' size in memory, read from its startup log; the family's
    # parsers; FP8 at load; a server planned only by itself (amendment §2).
    weights_gib: float | None = Field(default=None, gt=0, le=128)
    family: Literal["qwen", "gemma", "gpt-oss"] | None = None
    quantization: Literal["fp8"] | None = None
    alone: bool = False

    @model_validator(mode="after")
    def _engine(self) -> Self:
        """B124.14: each engine's fields, and none of the other's."""
        if self.engine == "vllm":
            for name in ("weights", "port", "weights_gib", "family"):
                if getattr(self, name) is None:
                    raise ValueError(f"a vllm server needs {name}")
            if self.parallel is not None:
                raise ValueError(
                    "a vllm server declares no parallel: its sequences are its need in the "
                    "concurrent plan"
                )
            if self.loaded not in (None, 1):
                raise ValueError("a vllm server keeps loaded at 1: one model per process")
            return self
        for name in ("weights_gib", "family", "quantization"):
            if getattr(self, name) is not None:
                raise ValueError(f"{name} belongs to a vllm server")
        if self.alone:
            raise ValueError("alone belongs to a vllm server")
        for name in ("parallel", "loaded"):
            if getattr(self, name) is None:
                raise ValueError(f"a llama server needs {name}")
        return self


# Design note 142: a local agent harness the harness bridge runs headless.
Harness = Literal["claude_code", "codex", "cursor"]
# Design note 142 §2: an API's key is read by the gateway alone, under its provider's own name.
API_KEY_NAMES: dict[str, str] = {"anthropic": "ANTHROPIC_API_KEY"}


class Backend(Manifest):
    # Design note 142: `agent_harness` is a coding agent's tool on this machine, served by the
    # harness bridge as an OpenAI-compatible endpoint; `anthropic` is Anthropic's API by key.
    kind: Literal["ollama", "openai_compatible", "vertex_ai", "agent_harness", "anthropic"]
    harness: Harness | None = Field(default=None, exclude_if=lambda v: v is None)
    base_url_env: EnvName | None = None
    api_key_env: EnvName | None = None
    project_env: EnvName | None = None
    region: str | None = None
    # Design note 037: how many jobs may call this backend at once. Unset: one for Ollama
    # (one slot; concurrent prompts thrash its cache), eight otherwise.
    concurrency: int | None = Field(default=None, ge=1, le=256)
    # Design note 069: how many episodes may call this backend at once, per process, how a
    # run ramps up to that, and how a throttled call backs off. Unset: one at a time.
    pacing: Pacing | None = None
    # Design note 124: what the local server holds, sequences per loaded model and models
    # loaded at once; checked against the profile's serving plan. Unset: no claim.
    server: ServerSlots | None = None

    @property
    def slots(self) -> int:
        if self.concurrency is not None:
            return self.concurrency
        return 1 if self.kind == "ollama" else 8

    @model_validator(mode="after")
    def _endpoint(self) -> Self:
        if self.kind in ("ollama", "openai_compatible", "agent_harness") and (
            self.base_url_env is None
        ):
            raise ValueError(f"an {self.kind} backend needs base_url_env")
        if (self.kind == "agent_harness") != (self.harness is not None):
            raise ValueError("an agent_harness backend names its harness, and only it does")
        if self.kind == "anthropic" and self.api_key_env != API_KEY_NAMES["anthropic"]:
            raise ValueError(
                f"an anthropic backend's key is the gateway's {API_KEY_NAMES['anthropic']} "
                "(gateway/.env); name it as api_key_env"
            )
        if self.kind in ("agent_harness", "anthropic") and self.server is not None:
            raise ValueError(f"an {self.kind} backend declares no server")
        if self.kind == "vertex_ai" and self.server is not None:
            raise ValueError("a hosted backend declares no server: its slots are not ours to set")
        if (
            self.server is not None
            and self.kind != "openai_compatible"
            and (self.server.weights is not None or self.server.port is not None)
        ):
            raise ValueError("server weights and port belong to an openai_compatible backend")
        if self.kind == "vertex_ai" and (self.project_env is None or self.region is None):
            raise ValueError("a vertex_ai backend needs project_env and region")
        return self


class Route(Manifest):
    backend: str
    model: str
    temperature: float | None = None
    max_tokens: int | None = Field(default=None, ge=1)
    # Design note 070: what must be verified before this route is used (M2b), if anything.
    verify: str | None = Field(default=None, min_length=1)
    # For models that reason before answering (gemma4 does by default): "none" turns it off.
    reasoning_effort: Literal["none", "low", "medium", "high"] | None = None
    # Design note 065: the model's context window in tokens, as served (Ollama's num_ctx). It
    # bounds what a harness profile's retrieval may put in the agent's prompt.
    context_window: int | None = Field(default=None, ge=1)
    # Design note 122 §3: the model's family (`qwen`, `gemma`, `gemini`, ...), for the rule
    # that a simulated reviewer's panel reaches outside the judges' family; omitted when unset.
    family: str | None = Field(
        default=None, pattern=r"^[a-z][a-z0-9-]*$", exclude_if=lambda v: v is None
    )
    # Design note 124, amendment §5: the most thinking tokens a call may spend, sent to a
    # vLLM backend as `thinking_token_budget`; required there unless reasoning is `none`.
    thinking_budget: int | None = Field(
        default=None, ge=1, le=32768, exclude_if=lambda v: v is None
    )


class ModelsManifest(Manifest):
    version: Literal[0]
    backends: dict[Identifier, Backend]
    roles: tuple[str, ...]
    profiles: dict[Identifier, dict[str, Route]]
    # Design note 099: per profile, named routes an agent's modules may run on instead of the
    # profile's own (profile -> option -> route). Agent roles only; none: no options.
    options: dict[Identifier, dict[OptionName, Route]] = Field(
        default_factory=dict[Identifier, dict[OptionName, Route]]
    )
    # Design note 122 §2: per profile, named routes the customer simulator may run on (a
    # pool's members), served as `customer.<department>@<name>`; none: the profile's own.
    simulators: dict[Identifier, dict[OptionName, Route]] = Field(
        default_factory=dict[Identifier, dict[OptionName, Route]]
    )
    # Design note 142: per profile, named routes for the lab's own roles (`reflect.*`,
    # `design.*`), the lab runner model a run's spec may name, served as `<role>@<name>`.
    lab_runners: dict[Identifier, dict[OptionName, Route]] = Field(
        default_factory=dict[Identifier, dict[OptionName, Route]]
    )

    def runs_locally(self, profile: str) -> bool:
        """Design note 142 §2: whether `profile`'s agents run on servers the profile serves
        itself (Ollama, llama.cpp or vLLM), so a harness on this machine may beside them."""
        routes = self.profiles.get(profile, {})
        agents = [
            r for pattern, r in routes.items() if pattern.startswith("agent.") or pattern == "*"
        ]
        return bool(agents) and all(
            (b := self.backends.get(r.backend)) is not None
            and (b.server is not None or b.kind == "ollama")
            for r in agents
        )

    def vllm_backend(self, name: str) -> bool:
        backend = self.backends.get(name)
        return bool(backend and backend.server and backend.server.engine == "vllm")

    @model_validator(mode="after")
    def _thinking(self) -> Self:
        """B124.20: reasoning on a vLLM route is bounded, and a budget is declared only where
        it is sent."""
        tables = (
            ("profiles", self.profiles),
            ("options", self.options),
            ("simulators", self.simulators),
            ("lab_runners", self.lab_runners),
        )
        for field, table in tables:
            for profile, routes in sorted(table.items()):
                for name, route in sorted(routes.items()):
                    where = f"{field}.{profile}.{name!r}"
                    on_vllm = self.vllm_backend(route.backend)
                    budget = route.thinking_budget
                    if budget is not None and not on_vllm:
                        raise ValueError(
                            f"{where}: thinking_budget is sent only to a vllm server, and "
                            f"{route.backend!r} is not one"
                        )
                    if budget is not None and route.reasoning_effort == "none":
                        raise ValueError(f"{where}: thinking_budget with reasoning none")
                    if on_vllm and budget is None and route.reasoning_effort != "none":
                        raise ValueError(
                            f"{where}: reasoning {route.reasoning_effort or 'unset'} on a vllm "
                            "server thinks without a limit; declare thinking_budget"
                        )
        return self

    @model_validator(mode="after")
    def _ports(self) -> Self:
        """B124.12: one local server per port."""
        seen: dict[int, str] = {}
        for name, backend in sorted(self.backends.items()):
            port = backend.server.port if backend.server else None
            if port is None:
                continue
            if port in seen:
                raise ValueError(f"backends {seen[port]} and {name} both declare port {port}")
            seen[port] = name
        return self

    @field_validator("roles")
    @classmethod
    def _roles(cls, roles: tuple[str, ...]) -> tuple[str, ...]:
        bad = [role for role in roles if not is_role(role)]
        if bad:
            raise ValueError(f"roles outside the role grammar: {', '.join(repr(r) for r in bad)}")
        return roles


Pipeline = Literal["trace_store", "langfuse", "cloud_trace", "mlflow", "langsmith", "azure_monitor"]


class LangfuseLink(Manifest):
    """Where a person opens the traces of this workspace's runs (design note 039): a URL and
    a project id, never a credential."""

    url: str
    project: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_-]+$")

    @field_validator("url")
    @classmethod
    def _plain_url(cls, url: str) -> str:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("an http or https URL with a host")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("a link carries no user name or password")
        return url.rstrip("/")


class TelemetryLinks(Manifest):
    langfuse: LangfuseLink | None = None


class TelemetryManifest(Manifest):
    version: Literal[0]
    pipelines: dict[Pipeline, bool]
    # Added in Phase 9 (design note 039): links the UI may show next to an episode's trace.
    links: TelemetryLinks | None = None


class Price(Manifest):
    """US dollars per `per_tokens` tokens of each kind, for one model (design note 071)."""

    input: float = Field(ge=0)
    cached_input: float = Field(ge=0)
    output: float = Field(ge=0)


class PricesManifest(Manifest):
    """`prices.yaml`: the provider's prices per model, with when and where they were read,
    and the stand-ins (the stub's models) priced as the models they play (note 071)."""

    version: Literal[0]
    currency: Literal["USD"] = "USD"
    per_tokens: int = Field(default=1_000_000, ge=1)
    retrieved: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    source: str = Field(min_length=1)
    models: dict[str, Price] = Field(default_factory=dict[str, Price])
    priced_as: dict[str, str] = Field(default_factory=dict[str, str])
    # Design note 123 §4 (plan decision 25): local models priced as a hosted model for a cost
    # axis only, never as spend: a local episode still carries no cost (B071.4, B100.2).
    hosted_equivalents: dict[str, str] = Field(
        default_factory=dict[str, str], exclude_if=lambda v: not v
    )

    @field_validator("source")
    @classmethod
    def _plain_source(cls, source: str) -> str:
        parsed = urlsplit(source)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("an http or https URL with a host")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("a source carries no user name or password")
        return source

    @model_validator(mode="after")
    def _stand_ins(self) -> Self:
        unknown = sorted(m for m in self.priced_as.values() if m not in self.models)
        if unknown:
            raise ValueError(f"priced_as names unpriced models: {', '.join(map(repr, unknown))}")
        return self


class Budget(Manifest):
    usd: float | None = Field(default=None, gt=0)
    tokens: int | None = Field(default=None, gt=0)
    window: str = Field(default="24h", pattern=r"^[1-9][0-9]*[hd]$")

    @model_validator(mode="after")
    def _some_limit(self) -> Self:
        if self.usd is None and self.tokens is None:
            raise ValueError("a budget needs usd, tokens or both")
        return self


class BudgetsManifest(Manifest):
    """Spend limits per model role. `callers` keys are role patterns, most specific first."""

    version: Literal[0]
    default: Budget | None = None
    callers: dict[str, Budget] = Field(default_factory=dict)
    # Added in Phase 7 (design note 048): the most episodes one round of an improver kind may
    # run. Improver configs, which a meta-improver can change, are capped by these; none set,
    # no cap.
    rounds: dict[ImproverKind, Annotated[int, Field(ge=1)]] = Field(
        default_factory=dict[ImproverKind, Annotated[int, Field(ge=1)]]
    )
    # Added for v1 (design note 059): the most tokens and seconds one gating episode may use;
    # the gate rejects a candidate whose costliest episode passes it. None set, no ceiling.
    episode: EpisodeCeiling | None = None

    @field_validator("callers")
    @classmethod
    def _patterns(cls, callers: dict[str, Budget]) -> dict[str, Budget]:
        bad = [pattern for pattern in callers if not is_pattern(pattern)]
        if bad:
            raise ValueError(f"budget keys must be role patterns: {', '.join(map(repr, bad))}")
        return callers


class Workspace(Manifest):
    habitat: HabitatManifest
    org: OrgManifest
    agents: tuple[AgentManifest, ...]
    models: ModelsManifest
    telemetry: TelemetryManifest
    budgets: BudgetsManifest
    floor: FloorSettings | None = None
    prices: PricesManifest | None = None

    def agent_roles(self, agent: AgentManifest) -> tuple[str, ...]:
        return tuple(f"agent.{agent.id}.{module}" for module in agent.modules)


class RawFile(Manifest):
    """A parsed manifest file: its workspace-relative name and its plain data."""

    name: str
    data: object


class RawWorkspace(Manifest):
    habitat: RawFile | None
    org: RawFile | None
    agents: tuple[RawFile, ...]
    models: RawFile | None
    telemetry: RawFile | None
    budgets: RawFile | None
    constitution_dir: str
    constitution_present: bool
    floor: RawFile | None = None
    prices: RawFile | None = None


def _validation_problems(file: str, error: ValidationError) -> Problems:
    return tuple(
        Problem(
            code="invalid_field",
            message=item["msg"],
            file=file,
            path=".".join(str(part) for part in item["loc"]) or None,
        )
        for item in error.errors(include_input=False, include_url=False)
    )


def _parse[M: BaseModel](model: type[M], raw: RawFile) -> M | Problems:
    try:
        return model.model_validate(raw.data)
    except ValidationError as error:
        return _validation_problems(raw.name, error)


def _secret_problems(raw: RawFile) -> Problems:
    return tuple(
        Problem(
            code="credential_in_manifest",
            message="credential-shaped value; name an environment variable instead",
            file=raw.name,
            path=path,
        )
        for path in credential_paths(raw.data)
    )


def _missing(name: str, raw: RawFile | None, expected: str) -> Problems:
    if raw is not None:
        return ()
    return (Problem(code="missing_file", message=f"missing {name}", file=expected),)


def validate_workspace(raw: RawWorkspace) -> Workspace | Problems:
    problems: list[Problem] = []
    if not raw.constitution_present:
        problems.append(
            Problem(
                code="missing_constitution",
                message="missing constitution directory",
                file=raw.constitution_dir,
            )
        )
    problems.extend(_missing("habitat.yaml", raw.habitat, "habitat.yaml"))
    problems.extend(_missing("organisation file", raw.org, "org.yaml"))
    problems.extend(_missing("models file", raw.models, "models.yaml"))
    problems.extend(_missing("telemetry file", raw.telemetry, "telemetry.yaml"))
    if raw.constitution_present:
        problems.extend(
            _missing("budgets file", raw.budgets, f"{raw.constitution_dir}/budgets.yaml")
        )

    files = [
        f
        for f in (
            raw.habitat,
            raw.org,
            raw.models,
            raw.telemetry,
            raw.budgets,
            raw.floor,
            raw.prices,
            *raw.agents,
        )
        if f
    ]
    for file in files:
        problems.extend(_secret_problems(file))

    habitat = _parse(HabitatManifest, raw.habitat) if raw.habitat else None
    org = _parse(OrgManifest, raw.org) if raw.org else None
    models = _parse(ModelsManifest, raw.models) if raw.models else None
    telemetry = _parse(TelemetryManifest, raw.telemetry) if raw.telemetry else None
    budgets = _parse(BudgetsManifest, raw.budgets) if raw.budgets else None
    floor = _parse(FloorSettings, raw.floor) if raw.floor else None
    prices = _parse(PricesManifest, raw.prices) if raw.prices else None
    agents = tuple((file, _parse(AgentManifest, file)) for file in raw.agents)

    for parsed in (
        habitat,
        org,
        models,
        telemetry,
        budgets,
        floor,
        prices,
        *(a for _, a in agents),
    ):
        if isinstance(parsed, tuple):
            problems.extend(parsed)

    valid_agents = tuple((f, a) for f, a in agents if isinstance(a, AgentManifest))
    problems.extend(_cross_file_problems(habitat, org, models, valid_agents))
    if isinstance(floor, FloorSettings) and isinstance(org, OrgManifest) and raw.floor:
        problems.extend(_floor_problems(floor, org, raw.floor.name))

    if (
        problems
        or not isinstance(habitat, HabitatManifest)
        or not isinstance(org, OrgManifest)
        or not isinstance(models, ModelsManifest)
        or not isinstance(telemetry, TelemetryManifest)
        or not isinstance(budgets, BudgetsManifest)
    ):
        return tuple(problems)
    return Workspace(
        habitat=habitat,
        org=org,
        agents=tuple(sorted((a for _, a in valid_agents), key=lambda a: a.id)),
        models=models,
        telemetry=telemetry,
        budgets=budgets,
        floor=floor if isinstance(floor, FloorSettings) else None,
        prices=prices if isinstance(prices, PricesManifest) else None,
    )


def _floor_problems(floor: FloorSettings, org: OrgManifest, file: str) -> Problems:
    known = {d.id for d in org.departments}
    named = set(floor.rates) | {s.department for s in floor.shocks}
    return tuple(
        Problem(
            code="unknown_department",
            message=f"the floor names department {name!r}, which org.yaml does not",
            file=file,
        )
        for name in sorted(named - known)
    )


def _environment_problems(org: OrgManifest, agents: tuple[AgentManifest, ...]) -> Problems:
    """B126.1: an environment names only declared departments, each in one environment, and
    a unit's agent holds the unit's badge."""
    known = {d.id for d in org.departments}
    badges = {a.id: set(a.badges) for a in agents}
    problems: list[Problem] = []

    def problem(message: str, index: int, path: str) -> None:
        problems.append(Problem(code="invalid_environment", message=message, file="org.yaml",
                                path=f"environments.{index}.{path}"))  # fmt: skip

    seen: dict[str, str] = {}
    for i, env in enumerate(org.environments):
        for department in env.departments:
            if department not in known:
                problem(f"environment {env.id!r} names undeclared department {department!r}", i,
                        "units")  # fmt: skip
            if department in seen:
                problem(f"department {department!r} is in {seen[department]!r} and {env.id!r}", i,
                        "units")  # fmt: skip
            seen[department] = env.id
        for unit, agent in env.agents.items():
            if unit not in env.units:
                problem(
                    f"{env.id!r} names an agent for {unit!r}, which is not its unit", i, "agents"
                )
            elif unit not in badges.get(agent, set()):
                problem(f"agent {agent!r} holds no badge for {unit!r}", i, "agents")
    return tuple(problems)


def _team_problems(org: OrgManifest, agents: tuple[AgentManifest, ...]) -> Problems:
    """B133.2: a team belongs to a declared department, its front desk is one of its roles,
    every role's agent holds the department's badge and plays one role, and no process is
    owned twice, the transfer to a person excepted (note 143, decision 14). A process no role
    owns is named when a team session opens (the env runtime knows the pack's catalogue)."""
    known = {d.id for d in org.departments}
    badges = {a.id: set(a.badges) for a in agents}
    problems: list[Problem] = []

    def problem(message: str, department: str, path: str) -> None:
        problems.append(Problem(code="invalid_team", message=message, file="org.yaml",
                                path=f"teams.{department}.{path}"))  # fmt: skip

    for department, team in org.teams.items():
        if department not in known:
            problem(f"a team for undeclared department {department!r}", department, "front")
        players = [r.agent for r in team.roles]
        if team.front not in players:
            problem(f"the front desk {team.front!r} is not one of the team's roles", department,
                    "front")  # fmt: skip
        for agent in _duplicates(players):
            problem(f"agent {agent!r} plays two roles", department, "roles")
        for i, role in enumerate(team.roles):
            if department not in badges.get(role.agent, set()):
                problem(f"agent {role.agent!r} holds no badge for {department!r}", department,
                        f"roles.{i}.agent")  # fmt: skip
        # Design note 143 (decision 14): every seat may transfer to a person, so the transfer
        # is the team's, not one role's, and two roles listing it own nothing twice.
        owned = [p for r in team.roles for p in r.processes if p != TEAM_PROCESS]
        for process in _duplicates(owned):
            problem(f"process {process!r} is owned by two roles", department, "roles")
    return tuple(problems)


def _duplicates(ids: list[str]) -> list[str]:
    return sorted({i for i in ids if ids.count(i) > 1})


def _cross_file_problems(
    habitat: HabitatManifest | Problems | None,
    org: OrgManifest | Problems | None,
    models: ModelsManifest | Problems | None,
    agents: tuple[tuple[RawFile, AgentManifest], ...],
) -> Problems:
    problems: list[Problem] = []
    for duplicate in _duplicates([a.id for _, a in agents]):
        problems.append(
            Problem(code="duplicate_id", message=f"duplicate agent id {duplicate!r}", file="agents")
        )
    if isinstance(org, OrgManifest):
        department_ids = [d.id for d in org.departments]
        for duplicate in _duplicates(department_ids):
            problems.append(
                Problem(
                    code="duplicate_id",
                    message=f"duplicate department id {duplicate!r}",
                    file="org.yaml",
                )
            )
        for file, agent in agents:
            problems.extend(
                Problem(
                    code="unknown_badge",
                    message=f"agent {agent.id!r} holds a badge for undeclared department {badge!r}",
                    file=file.name,
                    path="badges",
                )
                for badge in agent.badges
                if badge not in department_ids
            )
        problems.extend(_environment_problems(org, tuple(a for _, a in agents)))
        problems.extend(_team_problems(org, tuple(a for _, a in agents)))
        if isinstance(habitat, HabitatManifest):
            problems.extend(
                Problem(
                    code="unknown_pack",
                    message=f"department {d.id!r} uses undeclared pack {d.pack!r}",
                    file="org.yaml",
                    path=f"departments.{i}.pack",
                )
                for i, d in enumerate(org.departments)
                if d.pack not in habitat.packs
            )
    if isinstance(models, ModelsManifest):
        problems.extend(_models_problems(models, agents))
    return tuple(problems)


def _models_problems(
    models: ModelsManifest, agents: tuple[tuple[RawFile, AgentManifest], ...]
) -> Problems:
    problems: list[Problem] = []
    for file, agent in agents:
        problems.extend(
            Problem(
                code="undeclared_role",
                message=f"role {role!r} is not declared in models.yaml",
                file=file.name,
                path="modules",
            )
            for role in (f"agent.{agent.id}.{m}" for m in agent.modules)
            if role not in models.roles
        )
    for profile, routes in models.profiles.items():
        for pattern, route in routes.items():
            where = f"profiles.{profile}.{pattern}"
            if not is_pattern(pattern):
                problems.append(
                    Problem(
                        code="bad_pattern",
                        message=f"route pattern {pattern!r} is not a role pattern",
                        file="models.yaml",
                        path=where,
                    )
                )
            if route.backend not in models.backends:
                problems.append(
                    Problem(
                        code="unknown_backend",
                        message=f"route uses undeclared backend {route.backend!r}",
                        file="models.yaml",
                        path=where,
                    )
                )
    problems.extend(_option_problems(models))
    if not problems:
        from .serving import server_problems  # it imports this module

        problems.extend(server_problems(models, tuple(a for _, a in agents)))
    return tuple(problems)


def _option_problems(models: ModelsManifest) -> Problems:
    """B099.1 and B122.12: every option and every simulator is for a declared profile, on a
    declared backend. Its name's shape is the manifest's own field rule."""
    problems: list[Problem] = []
    tables = (
        ("options", "option", models.options),
        ("simulators", "simulator", models.simulators),
        ("lab_runners", "lab runner", models.lab_runners),
    )
    for field, kind, table in tables:
        for profile, routes in table.items():
            for name, route in routes.items():
                where = f"{field}.{profile}.{name}"
                if profile not in models.profiles:
                    problems.append(
                        Problem(
                            code="unknown_profile",
                            message=f"{kind} {name!r} is for undeclared profile {profile!r}",
                            file="models.yaml",
                            path=where,
                        )
                    )
                if route.backend not in models.backends:
                    problems.append(
                        Problem(
                            code="unknown_backend",
                            message=f"{kind} {name!r} uses undeclared backend {route.backend!r}",
                            file="models.yaml",
                            path=where,
                        )
                    )
                elif (
                    field == "lab_runners"
                    and models.backends[route.backend].kind == "agent_harness"
                    and not models.runs_locally(profile)
                ):
                    # B142.2: a harness runs on the machine the stack runs on, beside servers
                    # the profile serves itself; a cloud run reaches a model endpoint.
                    problems.append(
                        Problem(
                            code="harness_off_machine",
                            message=f"lab runner {name!r} is an agent harness, and profile "
                            f"{profile!r} does not run its agents on servers it serves itself: "
                            "a cloud run's lab runner is a model endpoint",
                            file="models.yaml",
                            path=where,
                        )
                    )
    return tuple(problems)
