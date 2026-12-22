"""Contract tests per role on the `eu` endpoint, through agentgateway (design note 087). Pure.

The probes Habitat really sends per role family; what each model's documentation says it does
(`gateway/contracts.yaml`); the checks on every answer; the spend cap; the call records the
stub's recorder reads (note 088); and the commands that start a gateway of the run's own. The
calls go through a `send` port the shell gives.
"""

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Final, Literal, cast

from habitat_core.episodes import Usage
from habitat_core.gateway import resolve_routes
from habitat_core.judging import JudgeView, Rubric, judge_request, parse_answer
from habitat_core.prices import model_price, usage_cost
from habitat_core.problems import Problem, Problems
from habitat_core.simulated import (
    REASON_WORDS,
    ROUTE_WORDS,
    VERDICTS,
    Persona,
    PersonView,
    person_request,
    persona_digest,
)
from habitat_core.simulated import verdict as person_verdict
from habitat_core.workspace import Price, PricesManifest, Route, Workspace
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from habitat_control.core.endpoints import endpoint, sent_effort

GATEWAY_UID: Final = 65532  # agentgateway's image runs as this user (gateway/README.md)
CREDENTIALS_TARGET: Final = "/gcp-adc.json"
CREDENTIALS_VARIABLE: Final = "GOOGLE_APPLICATION_CREDENTIALS"
DEFAULT_CAP: Final = 1.0
# Per message, the chat template's own tokens on top of the request's bytes (an assumption,
# generous: a few tokens per turn).
TEMPLATE_TOKENS: Final = 16
# Parameters control's endpoint carries for LiteLLM, not for the wire.
LITELLM_ONLY: Final = frozenset({"allowed_openai_params", "num_retries", "num_ctx"})
CONTRACTS_FILE: Final = "gateway/contracts.yaml"
STRUCTURED_SCHEMA: Final[dict[str, JsonValue]] = {
    "type": "json_schema",
    "json_schema": {
        "name": "verdict",
        "schema": {
            "type": "object",
            "properties": {"score": {"type": "number"}, "feedback": {"type": "string"}},
            "required": ["score", "feedback"],
        },
    },
}

Message = dict[str, JsonValue]


class Value(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- What the documentation says (gateway/contracts.yaml) --------------------------------------


class ModelContract(Value):
    source: str = Field(min_length=1)
    temperature: Literal["honoured", "ignored", "rejected"]
    reasoning_effort: Literal["accepted", "rejected"]
    thinking_levels: tuple[str, ...] = ()
    thinking_default: str | None = None
    cache_min_tokens: int | None = Field(default=None, ge=1)
    context_window: int = Field(ge=1)
    max_output_tokens: int = Field(ge=1)


class Contracts(Value):
    version: Literal[0]
    retrieved: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    models: dict[str, ModelContract]


# --- The probes' prompts (package data) --------------------------------------------------------


class Messages(Value):
    messages: tuple[Message, ...] = Field(min_length=1)


class ResolvePrompt(Messages):
    tools: tuple[str, ...] = Field(min_length=1)


class TelecomPrompt(Messages):
    tools: tuple[Message, ...] = Field(min_length=1)
    result: str = Field(min_length=1)


class Episode(Value):
    agent: str
    department: str
    task_id: str
    policy: str
    conversation: tuple[str, ...]
    termination: str


class ProbePrompts(Value):
    version: Literal[0]
    about: str
    resolve: ResolvePrompt
    customer: Messages
    telecom: TelecomPrompt
    reflection: Messages
    thinking: Messages
    short: Messages
    episode: Episode


# --- The probes --------------------------------------------------------------------------------

Check = Literal[
    "dspy_tool_call",
    "accepted",
    "thinking",
    "cache",
    "text",
    "native_tool_call",
    "tool_result",
    "reflect",
    "judge",
    "structured",
    "person",
]


class Probe(Value):
    """One call: the role it is made as, the model its route names, what it sends and how its
    answer is checked. `settings` are the route's own (the gateway adds them whatever the
    client sends): what a model may reject."""

    id: str
    role: str
    model: str
    check: Check
    messages: tuple[Message, ...]
    params: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    max_tokens: int = Field(ge=1)
    tools: tuple[str, ...] = ()
    settings: tuple[str, ...] = ()
    level: str | None = None

    def body(self) -> dict[str, JsonValue]:
        """The chat completion as the client sends it: through the gateway the model is the
        role (note 003)."""
        return {
            "model": self.role,
            "messages": list(self.messages),
            **self.params,
            "max_tokens": self.max_tokens,
        }


class ProbePlan(Value):
    """The probes of one run, in the order they are sent."""

    probes: tuple[Probe, ...]


def _problem(message: str) -> Problem:
    return Problem(code="contract_probe", message=message, file="models.yaml")


def _pick(roles: Sequence[str], preferred: str, family: str) -> str | None:
    if preferred in roles:
        return preferred
    return next((r for r in roles if r.startswith(family)), None)


def _route(workspace: Workspace, profile: str, role: str) -> Route | None:
    routes = resolve_routes(workspace.models, profile)
    if isinstance(routes, tuple) or role not in routes:
        return None
    return workspace.models.profiles[profile][routes[role]]


def _client(
    workspace: Workspace, profile: str, role: str
) -> tuple[Route, dict[str, JsonValue]] | Problem:
    """The route and the parameters control sends for a role through the gateway."""
    route = _route(workspace, profile, role)
    if route is None:
        return _problem(f"role {role!r} has no route in profile {profile!r}")
    found = endpoint(
        workspace,
        profile=profile,
        role=role,
        transport="gateway",
        gateway_url="http://agentgateway:4000",
        keys={role: "probe"},
        environ={},
    )
    if isinstance(found, Problem):
        return found
    params = {k: v for k, v in found.params.items() if k not in LITELLM_ONLY and k != "max_tokens"}
    return route, params


def _settings(route: Route) -> tuple[str, ...]:
    return tuple(
        name
        for name, value in (
            ("temperature", route.temperature),
            ("reasoning_effort", route.reasoning_effort),
        )
        if value is not None
    )


def _probe(
    id_: str,
    role: str,
    client: tuple[Route, dict[str, JsonValue]],
    check: Check,
    messages: Sequence[Message],
    max_tokens: int,
    *,
    params: Mapping[str, JsonValue] | None = None,
    tools: tuple[str, ...] = (),
    level: str | None = None,
) -> Probe:
    route, sent = client
    return Probe(
        id=id_,
        role=role,
        model=route.model,
        check=check,
        messages=tuple(messages),
        params={**sent, **(params or {})},
        # A route's own token limit is what the gateway enforces; the cap must use it.
        max_tokens=route.max_tokens or max_tokens,
        tools=tools,
        settings=_settings(route),
        level=level,
    )


def cache_prefix(min_tokens: int) -> str:
    """A static prefix well above `min_tokens` (at about four characters a token)."""
    clause = (
        "Clause {n}. When a customer asks about an order, verify their identity first, look "
        "up the order, and state its status in one sentence before offering any change.\n"
    )
    count = (min_tokens * 6) // len(clause) + 1
    return "".join(clause.format(n=n) for n in range(1, count + 1))


def judge_view_of(episode: Episode) -> JudgeView:
    return JudgeView(
        episode_id="contract-probe",
        agent=episode.agent,
        department=episode.department,
        task_id=episode.task_id,
        split="validation",
        policy=episode.policy,
        conversation=episode.conversation,
        termination=episode.termination,
    )


def person_view_of(episode: Episode) -> PersonView:
    lines = (
        f"The request: {ROUTE_WORDS['review_desk']}, in the loop: the work waits. Why: "
        f"{REASON_WORDS['handoff']} (handoff).",
        f"Agent {episode.agent} in {episode.department}, task {episode.task_id}.",
        "The grader's verdict: pass.",
        "Handed off to a person: yes.",
        "",
        "Policy:",
        episode.policy,
        "",
        "Conversation:",
        *episode.conversation,
        "",
        f"The conversation ended: {episode.termination}.",
    )
    return PersonView(
        request=1,
        route="review_desk",
        reason="handoff",
        subject="episode",
        verdicts=VERDICTS["episode"],
        lines=lines,
    )


def probes(
    workspace: Workspace,
    profile: str,
    prompts: ProbePrompts,
    rubrics: Mapping[str, Rubric],
    personas: Sequence[Persona],
) -> ProbePlan | Problems:
    """The contract run's probes for a workspace's roles under a profile, in the order they
    are sent: the agent's first, the simulated person's last."""
    roles = workspace.models.roles
    agent = next((r for r in roles if r.startswith("agent.") and r.endswith(".resolve")), None)
    customer = _pick(roles, "customer.retail", "customer.")
    telecom = _pick(roles, "customer.telecom", "customer.")
    reflect = _pick(roles, "reflect.gepa", "reflect.")
    completion = rubrics.get("completion")
    quality = rubrics.get("quality") or completion
    reviewer = next(
        (p for p in sorted(personas, key=lambda p: p.name) if "review_desk" in p.routes), None
    )
    missing = [
        name
        for name, found in (
            ("an agent.*.resolve role", agent),
            ("a customer.* role", customer),
            ("a reflect.* role", reflect),
            ("the completion rubric", completion),
            ("a persona on the review desk", reviewer),
        )
        if found is None
    ]
    if (
        agent is None
        or customer is None
        or telecom is None
        or reflect is None
        or completion is None
        or quality is None
        or reviewer is None
    ):
        return tuple(_problem(f"the contract run needs {m}") for m in missing)
    clients: dict[str, tuple[Route, dict[str, JsonValue]]] = {}
    problems: list[Problem] = []
    for role in {agent, customer, telecom, reflect, completion.judge, quality.judge, reviewer.role}:
        found = _client(workspace, profile, role)
        if isinstance(found, Problem):
            problems.append(found)
        else:
            clients[role] = found
    if problems:
        return tuple(problems)
    backend = workspace.models.backends[clients[agent][0].backend]
    found_probes: list[Probe] = [
        _probe(
            "agent.tool_call",
            agent,
            clients[agent],
            "dspy_tool_call",
            prompts.resolve.messages,
            4096,
            tools=prompts.resolve.tools,
        ),
        _probe(
            "agent.temperature",
            agent,
            clients[agent],
            "accepted",
            prompts.short.messages,
            256,
            params={"temperature": 0.7},
        ),
    ]
    thinking = {k: v for k, v in clients[agent][1].items() if k != "reasoning_effort"}
    found_probes.append(
        _probe(
            "thinking.default",
            agent,
            (clients[agent][0], thinking),
            "thinking",
            prompts.thinking.messages,
            4096,
            level="default",
        )
    )
    for level in ("none", "low", "medium", "high"):
        found_probes.append(
            _probe(
                f"thinking.{level}",
                agent,
                (clients[agent][0], thinking),
                "thinking",
                prompts.thinking.messages,
                4096,
                level=level,
                params={"reasoning_effort": sent_effort(backend.kind, level)},
            )
        )
    prefix = cache_prefix(4096)
    for n, name in enumerate(("cache.first", "cache.repeat.1", "cache.repeat.2", "cache.repeat.3")):
        found_probes.append(
            _probe(
                name,
                agent,
                clients[agent],
                "cache",
                (
                    {"role": "system", "content": prefix},
                    {"role": "user", "content": f"Question {n + 1}: which clause comes first?"},
                ),
                256,
            )
        )
    for name in ("customer.reply", "customer.repeat.1", "customer.repeat.2"):
        found_probes.append(
            _probe(name, customer, clients[customer], "text", prompts.customer.messages, 512)
        )
    tool_names = tuple(
        str(cast(dict[str, JsonValue], t["function"])["name"]) for t in prompts.telecom.tools
    )
    found_probes.append(
        _probe(
            "customer.tools",
            telecom,
            clients[telecom],
            "native_tool_call",
            prompts.telecom.messages,
            512,
            tools=tool_names,
            params={"tools": list(prompts.telecom.tools)},
        )
    )
    found_probes.append(
        _probe(
            "reflect.text", reflect, clients[reflect], "reflect", prompts.reflection.messages, 4096
        )
    )
    view = judge_view_of(prompts.episode)
    judged = [m.model_dump(mode="json") for m in judge_request(completion, view).messages]
    for name in ("judge.verdict", "judge.repeat.1", "judge.repeat.2"):
        found_probes.append(
            _probe(name, completion.judge, clients[completion.judge], "judge", judged, 2048)
        )
    structured = [m.model_dump(mode="json") for m in judge_request(quality, view).messages]
    found_probes.append(
        _probe(
            "judge.structured",
            quality.judge,
            clients[quality.judge],
            "structured",
            structured,
            2048,
            params={"response_format": STRUCTURED_SCHEMA},
        )
    )
    route = clients[reviewer.role][0]
    asked = person_request(
        reviewer, persona_digest(reviewer, route), person_view_of(prompts.episode)
    )
    found_probes.append(
        _probe(
            "person.verdict",
            reviewer.role,
            clients[reviewer.role],
            "person",
            [m.model_dump(mode="json") for m in asked.messages],
            4096,
        )
    )
    return ProbePlan(probes=tuple(found_probes))


# --- Before a call -----------------------------------------------------------------------------


def precheck(probe: Probe, prices: PricesManifest | None, contracts: Contracts) -> str | None:
    """Why a probe must not be sent, if it must not (B087.3, B087.4)."""
    if model_price(prices, probe.model) is None:
        return (
            f"{probe.role}'s model {probe.model} has no price in prices.yaml: the spend cap "
            "cannot bound its calls"
        )
    contract = contracts.models.get(probe.model)
    if contract is None:
        return f"{probe.model} has no entry in {CONTRACTS_FILE}: add what its documentation says"
    rejected = [
        name
        for name, verdict in (
            ("temperature", contract.temperature),
            ("reasoning_effort", contract.reasoning_effort),
        )
        if verdict == "rejected" and (name in probe.settings or name in probe.params)
    ]
    if rejected:
        return (
            f"{probe.model} rejects {' and '.join(rejected)} ({contract.source}): remove "
            f"{'it' if len(rejected) == 1 else 'them'} from {probe.role}'s route"
        )
    return None


def input_bound(probe: Probe) -> int:
    """An upper bound on the probe's input tokens: its body's UTF-8 bytes (a token is at
    least one byte) plus the chat template's tokens per message."""
    return len(json.dumps(probe.body()).encode("utf-8")) + TEMPLATE_TOKENS * len(probe.messages)


def worst_case(probe: Probe, price: Price, per_tokens: int) -> float:
    """The most one call can cost: every input token uncached, every output token used."""
    return (input_bound(probe) * price.input + probe.max_tokens * price.output) / per_tokens


# --- An answer ---------------------------------------------------------------------------------


class Reply(Value):
    """What the gateway answered: its status, its JSON body (if any) and the call's seconds."""

    status: int
    body: JsonValue = None
    seconds: float = Field(ge=0)


class SeenCall(Value):
    id: str
    name: str
    arguments: str


class Answer(Value):
    status: int
    seconds: float
    model: str | None = None
    text: str | None = None
    tool_calls: tuple[SeenCall, ...] = ()
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    problems: tuple[str, ...] = ()


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _error(body: object) -> str:
    if isinstance(body, dict):
        error = cast(dict[str, object], body).get("error")
        if isinstance(error, dict):
            return str(cast(dict[str, object], error).get("message", ""))[:300]
    return ""


def _calls(message: Mapping[str, object]) -> tuple[SeenCall, ...]:
    found: list[SeenCall] = []
    raw = message.get("tool_calls")
    for item in cast(list[object], raw) if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        call = cast(dict[str, object], item)
        function = call.get("function")
        if not isinstance(function, dict):
            continue
        named = cast(dict[str, object], function)
        found.append(
            SeenCall(
                id=str(call.get("id", "")),
                name=str(named.get("name", "")),
                arguments=str(named.get("arguments", "")),
            )
        )
    return tuple(found)


def answer_of(reply: Reply, max_tokens: int) -> Answer:
    """The answer's text, tool calls and usage, and what breaks the usage contract (B087.5)."""
    if reply.status != 200:
        return Answer(
            status=reply.status,
            seconds=reply.seconds,
            problems=(f"the gateway answered {reply.status}: {_error(reply.body)}".rstrip(": "),),
        )
    body = cast(dict[str, object], reply.body) if isinstance(reply.body, dict) else {}
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return Answer(
            status=reply.status,
            seconds=reply.seconds,
            problems=("not a chat completion: no choices",),
        )
    choice = cast(dict[str, object], cast(list[object], choices)[0])
    message_raw = choice.get("message")
    message = cast(dict[str, object], message_raw) if isinstance(message_raw, dict) else {}
    content = message.get("content")
    usage_raw = body.get("usage")
    usage = cast(dict[str, object], usage_raw) if isinstance(usage_raw, dict) else {}
    details = usage.get("prompt_tokens_details")
    output_details = usage.get("completion_tokens_details")
    prompt = _count(usage.get("prompt_tokens"))
    completion = _count(usage.get("completion_tokens"))
    total = _count(usage.get("total_tokens"))
    # Gemini reports cached and thinking tokens only when there are some (note 087).
    cached = (
        _count(cast(dict[str, object], details).get("cached_tokens"))
        if isinstance(details, dict)
        else None
    )
    reasoning = (
        _count(cast(dict[str, object], output_details).get("reasoning_tokens"))
        if isinstance(output_details, dict)
        else None
    )
    problems: list[str] = []
    if not usage:
        problems.append("no usage in the answer")
    if prompt is None:
        problems.append("no prompt_tokens in the usage")
    if completion is None:
        problems.append("no completion_tokens in the usage")
    if total is None:
        problems.append("no total_tokens in the usage")
    if prompt is not None and cached is not None and cached > prompt:
        problems.append(f"more cached ({cached}) than prompt tokens ({prompt})")
    if completion is not None and reasoning is not None and reasoning > completion:
        problems.append(f"more reasoning ({reasoning}) than completion tokens ({completion})")
    if None not in (prompt, completion, total) and total != (prompt or 0) + (completion or 0):
        problems.append(
            f"total_tokens ({total}) is not prompt plus completion tokens "
            f"({prompt} + {completion}): billed output is not all in completion_tokens"
        )
    if completion is not None and completion > max_tokens:
        problems.append(
            f"more completion tokens ({completion}) than max_tokens ({max_tokens}): the cap's "
            "worst case does not hold"
        )
    model = body.get("model")
    return Answer(
        status=reply.status,
        seconds=reply.seconds,
        model=model if isinstance(model, str) else None,
        text=content if isinstance(content, str) else None,
        tool_calls=_calls(message),
        input_tokens=prompt,
        cached_input_tokens=cached,
        output_tokens=completion,
        reasoning_tokens=reasoning,
        problems=tuple(problems),
    )


# --- The checks per probe ----------------------------------------------------------------------

_FIELD = re.compile(r"\[\[ ## (\w+) ## \]\][ \t]*\n?(.*?)(?=\[\[ ## |\Z)", re.DOTALL)


def dspy_fields(text: str) -> dict[str, str]:
    """The fields of an answer in DSPy's chat-adapter format (`[[ ## name ## ]]`)."""
    return {name: value.strip() for name, value in _FIELD.findall(text)}


def _json_value(text: str) -> object:
    stripped = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)```", stripped, re.DOTALL)
    try:
        return json.loads(fenced.group(1) if fenced else stripped)
    except ValueError:
        start, end = stripped.find("{"), stripped.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(stripped[start : end + 1])
            except ValueError:
                return None
        return None


def _dspy_tool_call(probe: Probe, text: str | None) -> tuple[str, ...]:
    fields = dspy_fields(text or "")
    if "tool_calls" not in fields:
        return ("no tool_calls field: the answer does not follow DSPy's chat adapter",)
    parsed = _json_value(fields["tool_calls"])
    calls = (
        cast(dict[str, object], parsed).get("tool_calls") if isinstance(parsed, dict) else parsed
    )
    if not isinstance(calls, list) or not calls:
        return ("no tool call, though the customer gave what the lookup needs",)
    reasons: list[str] = []
    for call in cast(list[object], calls):
        if not isinstance(call, dict):
            reasons.append("a tool call is not an object")
            continue
        named = cast(dict[str, object], call)
        name, args = named.get("name"), named.get("args")
        if name not in probe.tools:
            reasons.append(f"calls {name!r}, which is not listed")
        if not isinstance(args, dict):
            reasons.append(f"{name!r}'s arguments are not an object")
    return tuple(reasons)


def _native_tool_call(probe: Probe, answer: Answer) -> tuple[str, ...]:
    if not answer.tool_calls:
        return ("no tool call, though the agent asked for the status bar",)
    reasons: list[str] = []
    for call in answer.tool_calls:
        if call.name not in probe.tools:
            reasons.append(f"calls {call.name!r}, which is not listed")
        try:
            arguments: object = json.loads(call.arguments or "{}")
        except ValueError:
            arguments = None
        if not isinstance(arguments, dict):
            reasons.append(f"{call.name!r}'s arguments are not a JSON object")
        if not call.id:
            reasons.append(f"{call.name!r} has no id to answer it by")
    return tuple(reasons)


def _structured(text: str | None) -> tuple[str, ...]:
    try:
        found: object = json.loads((text or "").strip())
    except ValueError:
        return ("the structured answer is not a JSON object",)
    if not isinstance(found, dict):
        return ("the structured answer is not a JSON object",)
    parsed = parse_answer(json.dumps(found))
    if isinstance(parsed, str):
        return (parsed,)
    feedback = cast(dict[str, object], found).get("feedback")
    return () if isinstance(feedback, str) else ("the structured answer has no feedback text",)


def assess(probe: Probe, answer: Answer, contracts: Contracts) -> tuple[str, ...]:
    """Why the probe's own check fails on this answer, beyond the usage contract (B087.8 to
    B087.13). An answer that is not a successful chat completion is judged by its problems."""
    if answer.status != 200 or (answer.text is None and not answer.tool_calls):
        return () if answer.problems else ("the answer holds neither text nor a tool call",)
    contract = contracts.models.get(probe.model)
    match probe.check:
        case "dspy_tool_call":
            return _dspy_tool_call(probe, answer.text)
        case "native_tool_call":
            return _native_tool_call(probe, answer)
        case "text" | "tool_result":
            return () if (answer.text or "").strip() else ("no text in the answer",)
        case "reflect":
            if not (answer.text or "").strip():
                return ("no text in the answer",)
            default = contract.thinking_default if contract else None
            if default not in (None, "minimal") and not answer.reasoning_tokens:
                return (f"no thinking tokens, though {probe.model} thinks at {default} by default",)
            return ()
        case "judge":
            parsed = parse_answer(answer.text or "")
            return (parsed,) if isinstance(parsed, str) else ()
        case "structured":
            return _structured(answer.text)
        case "person":
            found = person_verdict(answer.text or "", "episode")
            return (found,) if isinstance(found, str) else ()
        case "accepted" | "thinking" | "cache":
            return ()


def follow_up(probe: Probe, answer: Answer, prompts: ProbePrompts) -> Probe | str:
    """The second turn of the native tool probe: the call as the gateway returned it (its id
    carries Gemini's thought signature) and the tool's result under that id (B087.9)."""
    if not answer.tool_calls:
        return "the tool probe's answer made no call to answer"
    call = answer.tool_calls[0]
    assistant: Message = {
        "role": "assistant",
        "content": answer.text,
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments or "{}"},
            }
        ],
    }
    result: Message = {"role": "tool", "tool_call_id": call.id, "content": prompts.telecom.result}
    return probe.model_copy(
        update={
            "id": "customer.tool_result",
            "check": "tool_result",
            "messages": (*probe.messages, assistant, result),
        }
    )


# --- Comparisons across probes -----------------------------------------------------------------


def compare_same(answers: Sequence[str], contract: ModelContract) -> tuple[str, ...]:
    """A model documented to honour temperature gives the same answer at temperature 0."""
    if contract.temperature != "honoured":
        return ()
    distinct = {a.strip() for a in answers}
    if len(distinct) > 1:
        return (f"the answers differ at temperature 0: {len(distinct)} distinct of {len(answers)}",)
    return ()


def compare_thinking(reasoning: Mapping[str, int], contract: ModelContract) -> tuple[str, ...]:
    """Thinking reaches the model: the route's default and `high` think, `none` (sent as
    the least level) no more than `high` (B087.14)."""
    reasons: list[str] = []
    if not reasoning.get("default"):
        reasons.append("the route's default level reported no thinking tokens")
    high = reasoning.get("high", 0)
    if not high:
        reasons.append("high reported no thinking tokens")
    if reasoning.get("none", 0) > high:
        reasons.append("none (sent as minimal) thought more than high")
    if contract.reasoning_effort == "rejected":
        reasons.append(f"the model rejects reasoning_effort ({contract.source})")
    return tuple(reasons)


def compare_cache(calls: Sequence[tuple[int, int]]) -> tuple[str, ...]:
    """(cached, input) per call, the first one priming the cache (B087.15)."""
    reasons = [
        f"more cached ({cached}) than input tokens ({total})"
        for cached, total in calls
        if cached > total
    ]
    if not any(cached > 0 for cached, _ in calls[1:]):
        reasons.append("no later call reported cached input tokens: implicit caching did not hit")
    return tuple(reasons)


# --- The run -----------------------------------------------------------------------------------


class Verdict(Value):
    probe: str
    role: str
    model: str
    kind: Literal["call", "comparison"] = "call"
    sent: bool
    passed: bool
    reasons: tuple[str, ...] = ()
    status: int | None = None
    seconds: float | None = None
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost: float | None = None
    worst_case: float | None = None


class ContractRun(Value):
    cap: float
    spent: float
    stopped_at: str | None = None
    retrieved: str = ""
    verdicts: tuple[Verdict, ...] = ()
    records: tuple[dict[str, JsonValue], ...] = ()
    responses: tuple[dict[str, JsonValue], ...] = ()


Send = Callable[[Probe], Reply]


def prompt_chars(messages: Iterable[Message]) -> int:
    """Characters in the messages' contents, as note 088's call records count them."""
    total = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += len(content)
    return total


def call_cost(answer: Answer, price: Price, per_tokens: int) -> float:
    """What the call cost at the price table; a refused or unmeasured call costs nothing."""
    if answer.input_tokens is None or answer.output_tokens is None:
        return 0.0
    usage = Usage(
        role="contract",
        calls=1,
        input_tokens=answer.input_tokens,
        cached_input_tokens=answer.cached_input_tokens or 0,
        output_tokens=answer.output_tokens,
    )
    return usage_cost(usage, price, per_tokens)


def call_record(probe: Probe, answer: Answer) -> dict[str, JsonValue]:
    """One call record in note 088's format, version 0."""
    measured = answer.status == 200
    return {
        "version": 0,
        "role": probe.role,
        "model": answer.model or probe.model,
        "status": answer.status,
        "seconds": round(answer.seconds, 6),
        "input_tokens": answer.input_tokens if measured else None,
        "cached_input_tokens": (answer.cached_input_tokens or 0) if measured else None,
        "output_tokens": answer.output_tokens if measured else None,
        "reasoning_tokens": (answer.reasoning_tokens or 0) if measured else None,
        "prompt_chars": prompt_chars(probe.messages),
        "source": "contract",
    }


def _verdict(
    probe: Probe, answer: Answer, reasons: Sequence[str], cost: float, worst: float
) -> Verdict:
    return Verdict(
        probe=probe.id,
        role=probe.role,
        model=probe.model,
        sent=True,
        passed=not reasons,
        reasons=tuple(reasons),
        status=answer.status,
        seconds=round(answer.seconds, 3),
        input_tokens=answer.input_tokens,
        cached_input_tokens=answer.cached_input_tokens,
        output_tokens=answer.output_tokens,
        reasoning_tokens=answer.reasoning_tokens,
        cost=round(cost, 8),
        worst_case=round(worst, 8),
    )


def _unsent(probe: Probe, reason: str) -> Verdict:
    return Verdict(
        probe=probe.id,
        role=probe.role,
        model=probe.model,
        sent=False,
        passed=False,
        reasons=(reason,),
    )


def _comparison(
    name: str,
    members: Sequence[str],
    verdicts: Mapping[str, Verdict],
    reasons: Callable[[], tuple[str, ...]],
) -> Verdict | None:
    found = [verdicts[m] for m in members if m in verdicts]
    if not found:
        return None
    first = found[0]
    complete = len(found) == len(members) and all(v.sent and v.status == 200 for v in found)
    why = reasons() if complete else (f"not every probe of {name} was answered",)
    return Verdict(
        probe=name,
        role=first.role,
        model=first.model,
        kind="comparison",
        sent=complete,
        passed=complete and not why,
        reasons=why,
    )


def _comparisons(
    verdicts: Mapping[str, Verdict],
    answers: Mapping[str, Answer],
    contracts: Contracts,
) -> list[Verdict]:
    def text(name: str) -> str:
        return (answers[name].text or "") if name in answers else ""

    def contract_of(name: str) -> ModelContract | None:
        found = verdicts.get(name)
        return contracts.models.get(found.model) if found is not None else None

    def score(name: str) -> str:
        parsed = parse_answer(text(name))
        return str(parsed[0]) if isinstance(parsed, tuple) else f"unscored: {parsed}"

    found: list[Verdict] = []
    customer = ("customer.reply", "customer.repeat.1", "customer.repeat.2")
    judges = ("judge.verdict", "judge.repeat.1", "judge.repeat.2")
    thinking = tuple(f"thinking.{level}" for level in ("default", "none", "low", "medium", "high"))
    cache = ("cache.first", "cache.repeat.1", "cache.repeat.2", "cache.repeat.3")
    plans: tuple[tuple[str, Sequence[str], Callable[[], tuple[str, ...]]], ...] = (
        (
            "customer.repeat",
            customer,
            lambda: compare_same([text(n) for n in customer], _known(contract_of(customer[0]))),
        ),
        (
            "judge.repeat",
            judges,
            lambda: compare_same([score(n) for n in judges], _known(contract_of(judges[0]))),
        ),
        (
            "thinking.levels",
            thinking,
            lambda: compare_thinking(
                {n.split(".", 1)[1]: answers[n].reasoning_tokens or 0 for n in thinking},
                _known(contract_of(thinking[0])),
            ),
        ),
        (
            "cache.repeat",
            cache,
            lambda: compare_cache(
                [(answers[n].cached_input_tokens or 0, answers[n].input_tokens or 0) for n in cache]
            ),
        ),
    )
    for name, members, reasons in plans:
        verdict = _comparison(name, members, verdicts, reasons)
        if verdict is not None:
            found.append(verdict)
    return found


def _known(contract: ModelContract | None) -> ModelContract:
    # A comparison runs only when every member was sent, which precheck allows only for
    # models with an entry.
    assert contract is not None
    return contract


def run_probes(
    probes_: Sequence[Probe],
    send: Send,
    *,
    prices: PricesManifest | None,
    contracts: Contracts,
    cap: float,
    prompts: ProbePrompts,
) -> ContractRun:
    """Every probe in order under the cap (B087.2): a probe whose worst case would take the
    spend past the cap is not sent, nor any after it, and an answer beyond its worst case
    stops the run too."""
    per_tokens = prices.per_tokens if prices is not None else 1_000_000
    spent = 0.0
    stopped: str | None = None
    verdicts: dict[str, Verdict] = {}
    answers: dict[str, Answer] = {}
    records: list[dict[str, JsonValue]] = []
    responses: list[dict[str, JsonValue]] = []
    queue = list(probes_)
    index = 0
    while index < len(queue):
        probe = queue[index]
        index += 1
        reason = precheck(probe, prices, contracts)
        if reason is not None:
            verdicts[probe.id] = _unsent(probe, reason)
            continue
        found_price = model_price(prices, probe.model)
        assert found_price is not None  # precheck refused unpriced models
        price = found_price[1]
        worst = worst_case(probe, price, per_tokens)
        if stopped is None and spent + worst > cap:
            stopped = probe.id
        if stopped is not None:
            verdicts[probe.id] = _unsent(
                probe, f"not sent: the run stopped at its cap of ${cap:g} before {stopped}"
            )
            continue
        reply = send(probe)
        answer = answer_of(reply, probe.max_tokens)
        cost = call_cost(answer, price, per_tokens)
        spent += cost
        reasons = (*answer.problems, *assess(probe, answer, contracts))
        verdicts[probe.id] = _verdict(probe, answer, reasons, cost, worst)
        answers[probe.id] = answer
        records.append(call_record(probe, answer))
        responses.append({"probe": probe.id, "status": reply.status, "body": reply.body})
        beyond = (answer.output_tokens or 0) > probe.max_tokens or (
            answer.input_tokens or 0
        ) > input_bound(probe)
        if beyond:
            stopped = f"{probe.id} (its answer passed its worst case)"
        if probe.check == "native_tool_call":
            follow = follow_up(probe, answer, prompts)
            if isinstance(follow, Probe):
                queue.insert(index, follow)
            else:
                verdicts["customer.tool_result"] = _unsent(
                    probe.model_copy(update={"id": "customer.tool_result"}), follow
                )
    if "customer.tools" in verdicts and "customer.tool_result" not in verdicts:
        tools = verdicts["customer.tools"]
        verdicts["customer.tool_result"] = Verdict(
            probe="customer.tool_result",
            role=tools.role,
            model=tools.model,
            sent=False,
            passed=False,
            reasons=("not sent: the tool probe was not answered",),
        )
    found = list(verdicts.values()) + _comparisons(verdicts, answers, contracts)
    return ContractRun(
        cap=cap,
        spent=round(spent, 8),
        stopped_at=stopped,
        retrieved=contracts.retrieved,
        verdicts=tuple(found),
        records=tuple(records),
        responses=tuple(responses),
    )


# --- Prerequisites -----------------------------------------------------------------------------

CREDENTIALS_DEFAULT: Final = ".config/habitat/gcloud/application_default_credentials.json"


def credentials_path(environ: Mapping[str, str]) -> str:
    """Where the gateway's credentials are (note 089): `HABITAT_ADC_FILE`, or the default
    under the person's home."""
    named = environ.get("HABITAT_ADC_FILE")
    if named:
        return named
    return f"{environ.get('HOME', '~').rstrip('/')}/{CREDENTIALS_DEFAULT}"


def missing(environ: Mapping[str, str], *, credentials: bool, docker: bool) -> tuple[str, ...]:
    """What the contract run lacks, each with how to provide it (B087.1)."""
    if environ.get("HABITAT_CONTRACT_GATEWAY_URL"):
        if environ.get("HABITAT_CONTRACT_KEYS"):
            return ()
        return (
            "HABITAT_CONTRACT_GATEWAY_URL names a running gateway, but HABITAT_CONTRACT_KEYS "
            "names no keys file: point it at the keys.json `habitat gateway render` wrote",
        )
    found: list[str] = []
    if not environ.get("GOOGLE_CLOUD_PROJECT"):
        found.append("GOOGLE_CLOUD_PROJECT is not set: export the project's id (infra/README.md)")
    if not credentials:
        found.append(
            f"no credentials file at {credentials_path(environ)}: run `make fast-credentials` "
            "(design note 089), or set HABITAT_ADC_FILE"
        )
    if not docker:
        found.append(
            "Docker is not running: the run starts the pinned agentgateway in a container; "
            "or name a running gateway with HABITAT_CONTRACT_GATEWAY_URL and "
            "HABITAT_CONTRACT_KEYS"
        )
    return tuple(found)


def skip_message(found: Sequence[str]) -> str | None:
    if not found:
        return None
    return "The contract run (design note 087) needs:\n" + "\n".join(f"- {m}" for m in found)


# --- The standalone gateway --------------------------------------------------------------------


class Docker(Value):
    """One `docker` command; `creates` names the container or resource it makes."""

    args: tuple[str, ...]
    creates: Literal["network", "volume", "collector", "gateway"] | None = None
    name: str | None = None


class CopyFile(Value):
    """A file the shell writes and copies into a container (`docker cp`)."""

    container: str
    source: Literal["config", "collector_config"]
    target: str


class CopyCredentials(Value):
    """The credentials, copied into one container as a file owned by its user, read-only."""

    container: str
    source: str
    target: str
    uid: int
    mode: int


Step = Docker | CopyFile | CopyCredentials


class GatewayNames(Value):
    network: str
    volume: str
    collector: str
    gateway: str


def gateway_names(tag: str) -> GatewayNames:
    return GatewayNames(
        network=f"habitat-contracts-{tag}",
        volume=f"habitat-contracts-{tag}",
        collector=f"habitat-contracts-otel-{tag}",
        gateway=f"habitat-contracts-gw-{tag}",
    )


def gateway_commands(
    *, tag: str, gateway_image: str, collector_image: str, credentials: str
) -> tuple[Step, ...]:
    """The pinned gateway and a collector on a network of their own (B087.7): the
    credentials reach the gateway's container alone, every port binds 127.0.0.1."""
    names = gateway_names(tag)
    return (
        Docker(args=("network", "create", names.network), creates="network", name=names.network),
        Docker(args=("volume", "create", names.volume), creates="volume", name=names.volume),
        Docker(
            args=(
                "create",
                "--name",
                names.collector,
                "--network",
                names.network,
                "--user",
                "0:0",
                "-v",
                f"{names.volume}:/out",
                collector_image,
                "--config=/collector.yaml",
            ),
            creates="collector",
            name=names.collector,
        ),
        CopyFile(container=names.collector, source="collector_config", target="/collector.yaml"),
        Docker(args=("start", names.collector)),
        Docker(
            args=(
                "create",
                "--name",
                names.gateway,
                "--network",
                names.network,
                "--tmpfs",
                f"/data:uid={GATEWAY_UID},gid={GATEWAY_UID}",
                "-e",
                f"{CREDENTIALS_VARIABLE}={CREDENTIALS_TARGET}",
                "-p",
                "127.0.0.1::4000",
                "-p",
                "127.0.0.1::15021",
                gateway_image,
                "-f",
                "/config.yaml",
            ),
            creates="gateway",
            name=names.gateway,
        ),
        CopyFile(container=names.gateway, source="config", target="/config.yaml"),
        CopyCredentials(
            container=names.gateway,
            source=credentials,
            target=CREDENTIALS_TARGET,
            uid=GATEWAY_UID,
            mode=0o400,
        ),
        Docker(args=("start", names.gateway)),
    )


# --- The report --------------------------------------------------------------------------------


def _cell(value: object) -> str:
    return "" if value is None else str(value)


def report(run: ContractRun) -> str:
    """The run as a page: the spend against the cap, then every probe's verdict."""
    calls = [v for v in run.verdicts if v.kind == "call"]
    passed = sum(1 for v in run.verdicts if v.passed)
    lines = [
        "# Contract run (design note 087)",
        "",
        f"- Spend: ${run.spent:.6f} of a ${run.cap:g} cap",
        f"- Probes: {len(calls)} calls planned, {sum(1 for v in calls if v.sent)} sent; "
        f"{passed} of {len(run.verdicts)} verdicts pass",
        f"- Documented behaviour: {CONTRACTS_FILE}, retrieved {run.retrieved}",
    ]
    if run.stopped_at is not None:
        lines.append(f"- The run stopped before {run.stopped_at}")
    lines += [
        "",
        "| Probe | Role | Model | Verdict | Status | Seconds | Input | Cached | Output | "
        "Thinking | Cost | Why |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for v in run.verdicts:
        verdict = "pass" if v.passed else ("fail" if v.sent else "not sent")
        cost = f"{v.cost:.6f}" if v.cost is not None else ""
        lines.append(
            f"| {v.probe} | {v.role} | {v.model} | {verdict} | {_cell(v.status)} | "
            f"{_cell(v.seconds)} | {_cell(v.input_tokens)} | {_cell(v.cached_input_tokens)} | "
            f"{_cell(v.output_tokens)} | {_cell(v.reasoning_tokens)} | {cost} | "
            f"{'; '.join(v.reasons).replace('|', '/')} |"
        )
    return "\n".join(lines) + "\n"
