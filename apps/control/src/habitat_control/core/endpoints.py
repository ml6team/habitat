"""Model endpoints per role (design note 016). Pure.

Through the gateway, the model a worker names is the role itself and the key is that
role's virtual key. Direct transport is for development only: it names the provider
model on the backend's own URL, and the episode is recorded as ungoverned.

On a model option (note 099) an agent role runs on the option's route instead of the
profile's: through the gateway the model is `<role>@<option>`, called with the role's own
key; directly, the option's backend and model. The endpoint's role is `<role>@<option>`, so
every call's usage is recorded, and priced, under it. A customer role on a simulator pool's
member runs the same way, as `customer.<department>@<member>` (note 122 §2), and a learner
or the designer (a `reflect.*` or `design.*` role) on a lab runner model as `<role>@<name>`
(note 142).
"""

from collections.abc import Mapping
from typing import Final, Literal

from habitat_core.domain import ModelEndpoint
from habitat_core.gateway import (
    LAB_RUNNER_FAMILIES,
    OPTION_FAMILY,
    SIMULATOR_FAMILY,
    option_role,
    resolve_routes,
    thinking_level,
)
from habitat_core.problems import Problem
from habitat_core.workspace import Route, Workspace
from pydantic import JsonValue

Transport = Literal["gateway", "direct"]
OLLAMA_DEFAULT: Final = "http://localhost:11434"
OLLAMA_CONTEXT: Final = 16384  # spike 02: Ollama's 4,096 default truncates τ's prompts
# Direct transport reaches local OpenAI-compatible servers (the stub, note 068) that take no
# key; the OpenAI client refuses to call without one. Never a provider credential.
KEYLESS: Final = "keyless"


def sent_effort(kind: str, effort: str) -> str:
    """The reasoning effort a client sends for a route (note 087): Gemini's thinking level on
    a Vertex route, so `none` arrives as `minimal`, the value note 070 renders, and never as
    "no level", which agentgateway leaves to the model's default; other backends' value as is."""
    return thinking_level(effort) if kind == "vertex_ai" else effort


def _problem(message: str, code: str = "no_endpoint") -> Problem:
    return Problem(code=code, message=message, file="models.yaml")


def _host_url(url: str) -> str:
    """Direct transport runs on the host: a container's name for the host means localhost."""
    return url.removesuffix("/").removesuffix("/v1").replace("host.docker.internal", "localhost")


def option_route(workspace: Workspace, profile: str, role: str, option: str) -> Route | Problem:
    """The route `role` runs on under `option` (note 099), or why it has none: options are
    for agent roles only, and the profile must declare the option. A customer role's `option`
    is a simulator pool's member (note 122 §2), which the profile must declare; a learner's
    or the designer's, a lab runner model (note 142)."""
    if role.startswith(LAB_RUNNER_FAMILIES):
        runner = workspace.models.lab_runners.get(profile, {}).get(option)
        if runner is None:
            return _problem(
                f"role {role!r} has no lab runner {option!r}: profile {profile!r} declares none "
                "by that name",
                code="unknown_lab_runner",
            )
        return runner
    if role.startswith(SIMULATOR_FAMILY):
        member = workspace.models.simulators.get(profile, {}).get(option)
        if member is None:
            return _problem(
                f"role {role!r} has no simulator {option!r}: profile {profile!r} declares none "
                "by that name, and options are for agent roles only",
                code="unknown_simulator",
            )
        return member
    if not role.startswith(OPTION_FAMILY):
        return _problem(
            f"role {role!r} has no model options: options are for agent roles only",
            code="no_option",
        )
    found = workspace.models.options.get(profile, {}).get(option)
    if found is None:
        return _problem(
            f"profile {profile!r} declares no model option {option!r}", code="unknown_option"
        )
    return found


def endpoint(
    workspace: Workspace,
    *,
    profile: str,
    role: str,
    transport: Transport,
    gateway_url: str | None,
    keys: Mapping[str, str],
    environ: Mapping[str, str],
    option: str | None = None,
) -> ModelEndpoint | Problem:
    """`option` runs the role on that model option of the profile (note 099); none, on the
    profile's own route."""
    routes = resolve_routes(workspace.models, profile)
    if isinstance(routes, tuple):
        return routes[0]
    pattern = routes.get(role)
    if pattern is None:
        return _problem(f"role {role!r} is not declared", code="undeclared_role")
    route = workspace.models.profiles[profile][pattern]
    served = role
    if option is not None:
        found = option_route(workspace, profile, role, option)
        if isinstance(found, Problem):
            return found
        route, served = found, option_role(role, option)
    params: dict[str, JsonValue] = {}
    if route.temperature is not None:
        params["temperature"] = route.temperature
    if route.max_tokens is not None:
        params["max_tokens"] = route.max_tokens
    if route.reasoning_effort is not None:
        kind = workspace.models.backends[route.backend].kind
        params["reasoning_effort"] = sent_effort(kind, route.reasoning_effort)
    # LiteLLM refuses `reasoning_effort` for model names it does not know, such as a role name
    # behind the gateway, unless the parameter is explicitly allowed.
    openai_style = (
        transport == "gateway" or workspace.models.backends[route.backend].kind != "ollama"
    )
    if route.reasoning_effort is not None and openai_style:
        params["allowed_openai_params"] = ["reasoning_effort"]
    # Design note 124, amendment §5: a vLLM route's thinking budget (the load check allows it
    # nowhere else), beside the messages where vLLM reads it; `extra_body` is the clients'
    # field for request keys the OpenAI API does not define, so neither drops it.
    if route.thinking_budget is not None:
        params["extra_body"] = {"thinking_token_budget": route.thinking_budget}
    # Design note 069: on a paced backend Habitat retries a throttled call itself, with the
    # backend's backoff; the libraries (DSPy, LiteLLM, the OpenAI client) retry nothing.
    pacing = workspace.models.backends[route.backend].pacing
    retry = pacing.backoff if pacing is not None else None
    if retry is not None:
        params["num_retries"] = 0
    if transport == "gateway":
        if not gateway_url:
            return _problem("set HABITAT_GATEWAY_URL, or pass --direct for development")
        # Note 099: an option has no key of its own; the role's key may call its options.
        key = keys.get(role)
        if key is None:
            return _problem(f"no gateway key for role {role!r}: run `habitat gateway render`")
        return ModelEndpoint(
            role=served,
            model=f"openai/{served}",
            base_url=f"{gateway_url.rstrip('/')}/v1",
            api_key=key,
            params=params,
            governed=True,
            retry=retry,
        )
    backend = workspace.models.backends[route.backend]
    configured = environ.get(backend.base_url_env) if backend.base_url_env else None
    match backend.kind:
        case "ollama":
            return ModelEndpoint(
                role=served,
                model=f"ollama_chat/{route.model}",
                base_url=_host_url(configured or OLLAMA_DEFAULT),
                params={**params, "num_ctx": OLLAMA_CONTEXT},
                governed=False,
                retry=retry,
            )
        case "openai_compatible" | "agent_harness":
            # Design note 142 §3: the harness bridge answers as an OpenAI-compatible server.
            if not configured:
                return _problem(f"set {backend.base_url_env} for backend {route.backend!r}")
            return ModelEndpoint(
                role=served,
                model=f"openai/{route.model}",
                base_url=f"{_host_url(configured)}/v1",
                api_key=KEYLESS,
                params=params,
                governed=False,
                retry=retry,
            )
        case "vertex_ai" | "anthropic":
            return _problem(
                f"backend {route.backend!r} ({backend.kind}) is reachable only through the gateway",
                code="direct_unreachable",
            )
