# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false, reportMissingTypeStubs=false
"""The Habitat DSPy harness's resolve module, triage's default instructions, and the
planner and verifier sub-agents (design notes 015, 041, 044 and 107).

Each module calls its own role's model, passed in as a `ModelEndpoint`. The signatures'
instructions are what the context learner optimises (Phase 2); the role card and the
policy are inputs. Where resolve's instructions sit in the prompt is the harness profile's
`instructions_at`. The sections a context delivers by situation are resolve's inputs too,
and the digest's rules the verifier's (design note 107 §3). DSPy's LM is given per call with
`dspy.context`, never globally.
"""

from collections.abc import Awaitable, Callable, Collection, Mapping
from typing import Any

import dspy
from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint, ToolSpec, Value
from habitat_core.episodes import Usage
from habitat_core.harness import HarnessSettings, InstructionsAt
from pydantic import Field, JsonValue

from habitat_rollout.core.delivery import EXAMPLES, PLAYBOOK, RESOLVE_SECTIONS, RULES, digest_rules
from habitat_rollout.core.harness import UNREADABLE, Review, call_text
from habitat_rollout.core.loop import Proposal, ProposedCall
from habitat_rollout.core.render import add_usage, prompt_schema, returned_models
from habitat_rollout.shell.calls import timed

# Triage is a classification over the department's processes (design note 044); its call
# lives in `shell/triage.py`. These are its default instructions, the seed context's.
TRIAGE_INSTRUCTIONS = (
    "Read the start of a customer service conversation and choose the process that serves "
    "what the customer needs. Do not answer the customer."
)


class Resolve(dspy.Signature):
    """You are a customer service agent. Follow the policy exactly. In each step either call
    tools or write one message to the customer, never both. Look up the customer and the
    facts you need before changing anything, and confirm consequential changes with the
    customer first. Transfer to a human agent only when the policy says so."""

    role_card: str = dspy.InputField(desc="who you are")
    policy: str = dspy.InputField(desc="the business's policy")
    lessons: str = dspy.InputField(desc="lessons from your earlier episodes; 'none' if none")
    intent: str = dspy.InputField(
        desc="what the customer's first message suggests, from triage; it may be wrong or empty"
    )
    conversation: str = dspy.InputField(desc="the conversation so far, with your tool calls")
    tools: list[dspy.Tool] = dspy.InputField(desc="the tools you may call")
    reply: str = dspy.OutputField(desc="your next message to the customer; empty if calling tools")
    tool_calls: dspy.ToolCalls = dspy.OutputField(desc="tools to call now; empty if replying")


class Step(Value):
    """What resolve sees in one step. `delivered` holds the context's sections chosen for the
    episode, by input name (`policy_rules`, `playbook`, `examples`; design note 107 §3)."""

    role_card: str
    policy: str
    lessons: str = "none"
    intent: str
    conversation: str
    delivered: dict[str, str] = Field(default_factory=dict[str, str])


class PlanCalls(dspy.Signature):
    """You are a customer service agent about to answer a customer. Before you reply, plan
    the tool calls you will make to serve their request under the policy, in order: the
    lookups first, then any change the policy allows. Use only tools from the list."""

    policy: str = dspy.InputField(desc="the business's policy")
    conversation: str = dspy.InputField(desc="the conversation so far")
    tools: str = dspy.InputField(desc="the tools you may call, one per line: name: description")
    calls: list[str] = dspy.OutputField(
        desc="tool names in the order you will call them; empty if no tool is needed"
    )


class Verify(dspy.Signature):
    """You review one write a customer service agent is about to make. Approve it only if
    the policy allows it now, the facts it depends on were looked up in the conversation,
    and the customer confirmed it where the policy asks for confirmation. Otherwise veto it
    and say in one sentence what is missing."""

    policy: str = dspy.InputField(desc="the business's policy")
    conversation: str = dspy.InputField(desc="the conversation so far, with the agent's calls")
    proposed_call: str = dspy.InputField(desc="the write the agent proposes: tool and arguments")
    approve: bool = dspy.OutputField(desc="true to let the write run, false to veto it")
    reason: str = dspy.OutputField(desc="one sentence: why")


# The input field that carries the instructions to the end of the prompt (note 041). Not
# named `instructions`: that name is the signature's own attribute in DSPy.
FOLLOW = "instructions_to_follow"
FOLLOW_DESC = "your instructions for this step; follow them exactly"
POINTER = f"Follow the instructions in the `{FOLLOW}` field, given last."


# Design note 107 §3: the inputs a delivered section adds to resolve, and the verifier's rules.
SECTION_DESCS: dict[str, str] = {
    RULES: "the policy's rules with ids, reviewed by a person",
    PLAYBOOK: "advice from earlier cases like this one, to follow unless the policy says otherwise",
    EXAMPLES: "resolved cases like this one",
}


def default_instructions() -> dict[str, str]:
    """The harness's own instructions per module: the seed context (note 020)."""
    return {"triage": TRIAGE_INSTRUCTIONS, "resolve": str(Resolve.instructions)}


def optional_instructions() -> dict[str, str]:
    """The optional modules' own instructions, which a context round fills into a parent
    that lacks them (design note 107 §7). Not part of the seed context."""
    return {"planner": str(PlanCalls.instructions), "verifier": str(Verify.instructions)}


def placed(
    signature: type[dspy.Signature], instructions: str | None, at: InstructionsAt
) -> type[dspy.Signature]:
    """The signature with its instructions where the profile puts them. `system` is the
    harness before Phase 5, exactly; `last_turn` moves them into a last input field, after
    the conversation and the tools, and leaves a one-line pointer in the system message;
    `both` keeps them in the system message too."""
    if at == "system":
        return signature.with_instructions(instructions) if instructions else signature
    text = instructions or str(signature.instructions)
    extended = signature.append(FOLLOW, dspy.InputField(desc=FOLLOW_DESC), type_=str)
    return extended.with_instructions(text if at == "both" else POINTER)


def placement_inputs(instructions: str, at: InstructionsAt) -> dict[str, str]:
    """The extra input a placed signature needs: the instructions, unless they stay put."""
    return {} if at == "system" else {FOLLOW: instructions}


def resolve_signature(
    instructions: str | None = None,
    at: InstructionsAt = "system",
    sections: Collection[str] = (),
) -> type[dspy.Signature]:
    """Resolve with one input per delivered section, in `RESOLVE_SECTIONS` order, after its
    own inputs and before the placed instructions (design note 107 §3). With no section it is
    exactly `placed(Resolve, instructions, at)`."""
    extended = Resolve
    for name in RESOLVE_SECTIONS:
        if name in sections:
            extended = extended.append(name, dspy.InputField(desc=SECTION_DESCS[name]), type_=str)
    return placed(extended, instructions, at)


def resolve_predictor(
    instructions: str | None = None,
    at: InstructionsAt = "system",
    sections: Collection[str] = (),
) -> dspy.Predict:
    return dspy.Predict(resolve_signature(instructions, at, sections))


def verifier_signature(
    instructions: str | None = None, rules: bool = False
) -> type[dspy.Signature]:
    """The verifier with its context instructions, reading the digest's rules after its own
    inputs when they are delivered (design note 107 §3)."""
    signature = (
        Verify.append(RULES, dspy.InputField(desc=SECTION_DESCS[RULES]), type_=str)
        if rules
        else Verify
    )
    return signature.with_instructions(instructions) if instructions else signature


def planner_signature(instructions: str | None = None) -> type[dspy.Signature]:
    """The planner with its context instructions (design note 107 §3)."""
    return PlanCalls.with_instructions(instructions) if instructions else PlanCalls


Usages = dict[str, Usage]
DecideFn = Callable[[Step, Usages], Awaitable[tuple[Proposal, Usages]]]
# The verifier: (policy, conversation, proposed write, usage) -> (its review, usage).
VerifyFn = Callable[[str, str, ProposedCall, Usages], Awaitable[tuple[Review, Usages]]]
# The planner: (policy, conversation, offered tools, usage) -> (tool names in order, usage).
PlanFn = Callable[
    [str, str, tuple[ToolSpec, ...], Usages], Awaitable[tuple[tuple[str, ...], Usages]]
]


def language_model(endpoint: ModelEndpoint) -> dspy.LM:
    params: dict[str, Any] = dict(endpoint.params)
    if endpoint.retry is not None:
        # Design note 069: Habitat retries a throttled call itself, so no library does.
        params["num_retries"] = 0
    # LiteLLM, as τ's customer simulator uses: DSPy 3.4's default engine would send
    # OpenAI-style models through its own client and the Responses API instead, and through
    # the gateway the agent then lost the conversation (note 015).
    return dspy.LM(
        model=endpoint.model,
        api_base=endpoint.base_url,
        api_key=endpoint.api_key or "unused",
        cache=False,
        engine="litellm",
        **params,
    )


def own_copy(lm: Any) -> Any:
    """The LM for one call: a copy whose history holds that call's model calls alone, so
    their returned model versions are read from it (design note 119). DSPy's copy shares the
    connection and isolates the history."""
    return lm.copy()


def overflowed(error: BaseException) -> bool:
    """Whether the model refused the prompt as longer than its context window, as DSPy or
    LiteLLM reports it, here or in a cause (design note 130 §4)."""
    found: BaseException | None = error
    while found is not None:
        if type(found).__name__ == "ContextWindowExceededError":
            return True
        found = found.__cause__ or found.__context__
    return False


def _never_called(**_: object) -> str:
    raise RuntimeError("Habitat executes tool calls itself, over MCP")


def dspy_tools(specs: tuple[ToolSpec, ...]) -> list[dspy.Tool]:
    def properties(spec: ToolSpec) -> dict[str, Any]:
        found = spec.parameters.get("properties")
        return {k: prompt_schema(v) for k, v in found.items()} if isinstance(found, dict) else {}

    return [
        dspy.Tool(_never_called, name=s.name, desc=s.description, args=properties(s))
        for s in specs
        if s.side == "agent"
    ]


def _arguments(value: object) -> dict[str, JsonValue]:
    return {str(k): v for k, v in value.items()} if isinstance(value, dict) else {}


def make_resolve(
    endpoint: ModelEndpoint,
    tools: tuple[ToolSpec, ...],
    instructions: str | None = None,
    at: InstructionsAt = "system",
    lm: Any = None,
) -> DecideFn:
    """Resolve on its role's model. A step's delivered sections are inputs of their own
    (design note 107 §3); the predictor is built once per distinct set of them, so an episode,
    which keeps one delivery, builds one."""
    extra = placement_inputs(instructions or str(Resolve.instructions), at)
    model = lm if lm is not None else language_model(endpoint)
    offered = dspy_tools(tools)
    predictors: dict[tuple[str, ...], dspy.Predict] = {}

    def predictor_for(sections: tuple[str, ...]) -> dspy.Predict:
        found = predictors.get(sections)
        if found is None:
            found = predictors[sections] = resolve_predictor(instructions, at, sections)
        return found

    def run(
        step: Step, predictor: dspy.Predict, delivered: Mapping[str, str]
    ) -> tuple[Proposal, Mapping[str, object], tuple[str, ...]]:
        call_lm = own_copy(model)
        with dspy.context(lm=call_lm, track_usage=True):
            try:
                prediction = predictor(
                    role_card=step.role_card,
                    policy=step.policy,
                    lessons=step.lessons,
                    intent=step.intent,
                    conversation=step.conversation,
                    tools=offered,
                    **delivered,
                    **extra,
                )
            except dspy.utils.exceptions.AdapterParseError:
                return Proposal(), {}, returned_models(call_lm.history)
            except Exception as error:
                if not overflowed(error):
                    raise
                # Design note 130 §4: the prompt outgrew the model; the episode ends there.
                return Proposal(overflow=True), {}, returned_models(call_lm.history)
        calls = getattr(prediction.tool_calls, "tool_calls", None) or []
        proposal = Proposal(
            reply=str(prediction.reply or ""),
            calls=tuple(ProposedCall(name=c.name, arguments=_arguments(c.args)) for c in calls),
        )
        return proposal, prediction.get_lm_usage() or {}, returned_models(call_lm.history)

    async def decide(step: Step, usage: Usages) -> tuple[Proposal, Usages]:
        delivered = {n: step.delivered[n] for n in RESOLVE_SECTIONS if n in step.delivered}
        predictor = predictor_for(tuple(delivered))
        (proposal, reported, returned), timing = await timed(
            lambda: run(step, predictor, delivered), endpoint.retry, role=endpoint.role
        )
        return proposal, add_usage(usage, endpoint.role, reported, timing, returned)

    return decide


def make_verifier(
    endpoint: ModelEndpoint, lm: Any = None, instructions: str | None = None, rules: str = ""
) -> VerifyFn:
    """The verifier sub-agent on the agent's own resolve model (note 041), with the context's
    instructions and the department's digest as `policy_rules` when there are some (design
    note 107 §3). Its usage counts under the resolve role, which pays for it. An answer it
    cannot parse vetoes the write (note 065): a write nobody could review does not run."""
    predictor = dspy.Predict(verifier_signature(instructions, bool(rules)))
    delivered = {RULES: rules} if rules else {}
    model = lm if lm is not None else language_model(endpoint)

    def run(
        policy: str, conversation: str, call: ProposedCall
    ) -> tuple[Review, object, tuple[str, ...]]:
        call_lm = own_copy(model)
        with dspy.context(lm=call_lm, track_usage=True):
            try:
                prediction = predictor(
                    policy=policy,
                    conversation=conversation,
                    proposed_call=call_text(call),
                    **delivered,
                )
            except (dspy.utils.exceptions.AdapterParseError, ValueError):
                return UNREADABLE, {}, returned_models(call_lm.history)
        review = Review(approve=bool(prediction.approve), reason=str(prediction.reason or ""))
        return review, prediction.get_lm_usage(), returned_models(call_lm.history)

    async def verify(
        policy: str, conversation: str, call: ProposedCall, usage: Usages
    ) -> tuple[Review, Usages]:
        (review, reported, returned), timing = await timed(
            lambda: run(policy, conversation, call), endpoint.retry, role=endpoint.role
        )
        counted = reported if isinstance(reported, Mapping) else {}
        return review, add_usage(usage, endpoint.role, counted, timing, returned)  # type: ignore[arg-type]

    return verify


def tool_lines(tools: tuple[ToolSpec, ...]) -> str:
    return "\n".join(f"{t.name}: {t.description}" for t in tools)


def make_planner(
    endpoint: ModelEndpoint, lm: Any = None, instructions: str | None = None
) -> PlanFn:
    """The planner sub-agent on the agent's own resolve model (note 041, B041.18), with the
    context's instructions when it has some (design note 107 §3). Its usage counts under the
    resolve role. An answer it cannot parse is an empty plan: no plan changes nothing."""
    predictor = dspy.Predict(planner_signature(instructions))
    model = lm if lm is not None else language_model(endpoint)

    def run(
        policy: str, conversation: str, tools: tuple[ToolSpec, ...]
    ) -> tuple[tuple[str, ...], object, tuple[str, ...]]:
        call_lm = own_copy(model)
        with dspy.context(lm=call_lm, track_usage=True):
            try:
                prediction = predictor(
                    policy=policy, conversation=conversation, tools=tool_lines(tools)
                )
            except (dspy.utils.exceptions.AdapterParseError, ValueError):
                return (), {}, returned_models(call_lm.history)
        calls = prediction.calls if isinstance(prediction.calls, list) else []
        return (
            tuple(str(c) for c in calls),
            prediction.get_lm_usage(),
            returned_models(call_lm.history),
        )

    async def plan(
        policy: str, conversation: str, tools: tuple[ToolSpec, ...], usage: Usages
    ) -> tuple[tuple[str, ...], Usages]:
        (names, reported, returned), timing = await timed(
            lambda: run(policy, conversation, tools), endpoint.retry, role=endpoint.role
        )
        counted = reported if isinstance(reported, Mapping) else {}
        return names, add_usage(usage, endpoint.role, counted, timing, returned)  # type: ignore[arg-type]

    return plan


def make_sub_agents(
    endpoint: ModelEndpoint,
    settings: HarnessSettings,
    context: AgentContext | None,
    department: str | None,
    lm: Any = None,
) -> tuple[VerifyFn | None, PlanFn | None]:
    """The profile's verifier and planner on the resolve model, each with the context's
    instructions for it; the verifier also reads the department's digest (design note 107
    §3). A sub-agent the profile does not turn on is none."""
    instructions = context.instructions if context else {}
    verify = (
        make_verifier(endpoint, lm, instructions.get("verifier"), digest_rules(context, department))
        if "verifier" in settings.sub_agents
        else None
    )
    plan = (
        make_planner(endpoint, lm, instructions.get("planner"))
        if "planner" in settings.sub_agents
        else None
    )
    return verify, plan
