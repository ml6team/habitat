"""Step definitions for features/tau_pack.feature (design note 012). Needs the τ clone."""

from pathlib import Path
from typing import Any

import pytest
from habitat_core.domain import (
    EnvState,
    Message,
    ModelEndpoint,
    StepResult,
    TaskRef,
    ToolCall,
    Trajectory,
)
from pytest_bdd import given, parsers, scenarios, then, when

pytestmark = pytest.mark.tau

scenarios("tau_pack.feature")

DOMAINS = ("retail", "telecom", "airline", "banking_knowledge")


@pytest.fixture(scope="session")
def packs(tau_data_dir: Path) -> dict[str, Any]:
    from habitat_pack_tau import environment

    return {d: environment(d, {}) for d in DOMAINS}


class Ctx:
    def __init__(self) -> None:
        self.domain = ""
        self.state: EnvState | None = None
        self.results: list[StepResult] = []
        self.error: Exception | None = None
        self.failures: list[str] = []
        self.restored: EnvState | None = None
        self.task_id = ""
        self.listed: tuple[str, ...] = ()
        self.reply: Any = None
        self.sent: dict[str, Any] = {}
        # B132.1: the customer whose replies a scenario follows over several turns.
        self.customer: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def first_task(pack: Any) -> str:
    return pack.catalogue()[0].id


def gold_state(pack: Any, task_id: str) -> EnvState:
    from habitat_pack_tau import evaluation

    state: EnvState = pack.reset(task_id, 0)
    for call in evaluation(pack).gold(task_id):
        state = pack.step(state, call).state
    return state


@given(parsers.parse("a fresh {domain} state"))
def fresh(ctx: Ctx, packs: dict[str, Any], domain: str) -> None:
    ctx.domain = domain
    ctx.task_id = first_task(packs[domain])
    ctx.state = packs[domain].reset(ctx.task_id, 0)


@given(parsers.parse("a fresh {domain} state after its gold calls"))
def fresh_gold(ctx: Ctx, packs: dict[str, Any], domain: str) -> None:
    ctx.domain = domain
    pack = packs[domain]
    from habitat_pack_tau import evaluation

    ctx.task_id = next(t.id for t in pack.catalogue() if evaluation(pack).gold(t.id))
    ctx.state = gold_state(pack, ctx.task_id)


@when(parsers.parse('the agent calls the tool "{name}"'))
@when(parsers.parse('the agent calls the customer\'s tool "{name}"'))
def agent_calls(ctx: Ctx, packs: dict[str, Any], name: str) -> None:
    assert ctx.state is not None
    call = ToolCall(id="c1", name=name, arguments={}, side="agent")
    ctx.results.append(packs[ctx.domain].step(ctx.state, call))


@then("the result is an error")
def is_error(ctx: Ctx) -> None:
    assert ctx.results[-1].result.error


@then("the state's digest is unchanged")
def unchanged(ctx: Ctx) -> None:
    assert ctx.state is not None
    assert ctx.results[-1].state.digest == ctx.state.digest


@when(parsers.parse('a banking environment is built with retrieval "{variant}"'))
def build_banking(ctx: Ctx, tau_data_dir: Path, variant: str) -> None:
    from habitat_pack_tau import environment

    try:
        environment("banking_knowledge", {"banking_retrieval": variant})
    except ValueError as error:
        ctx.error = error


@then(parsers.parse('it is refused naming "{variant}"'))
def refused(ctx: Ctx, variant: str) -> None:
    assert ctx.error is not None
    assert variant in str(ctx.error)


@when("the first gold call is stepped twice on that state")
def step_twice(ctx: Ctx, packs: dict[str, Any]) -> None:
    from habitat_pack_tau import evaluation

    pack = packs[ctx.domain]
    ctx.task_id = next(t.id for t in pack.catalogue() if evaluation(pack).gold(t.id))
    ctx.state = pack.reset(ctx.task_id, 0)
    call = evaluation(pack).gold(ctx.task_id)[0]
    ctx.results = [pack.step(ctx.state, call), pack.step(ctx.state, call)]


@then("both results and digests are equal")
def equal_results(ctx: Ctx) -> None:
    first, second = ctx.results
    assert first.result == second.result
    assert first.state.digest == second.state.digest


@then("the older state can still be stepped")
def older_state(ctx: Ctx, packs: dict[str, Any]) -> None:
    assert ctx.state is not None
    again = packs[ctx.domain].step(ctx.state, ToolCall(id="x", name="nope", arguments={}))
    assert again.state.digest == ctx.state.digest


@when("it is snapshot and restored")
def snapshot_restore(ctx: Ctx, packs: dict[str, Any]) -> None:
    pack = packs[ctx.domain]
    assert ctx.state is not None
    ctx.restored = pack.restore(pack.snapshot(ctx.state))


@then("the digest is unchanged")
def same_digest(ctx: Ctx) -> None:
    assert ctx.state is not None
    assert ctx.restored is not None
    assert ctx.restored.digest == ctx.state.digest


@when(parsers.parse("every {domain} task's gold calls are stepped from reset"))
def every_gold(ctx: Ctx, packs: dict[str, Any], domain: str) -> None:
    from habitat_pack_tau import evaluation, load

    pack = packs[domain]
    suite = evaluation(pack)
    graders = {g.name: g for g in suite.graders()}
    for info in pack.catalogue():
        task = pack.task(info.id)
        final = gold_state(pack, info.id)
        live = load.fresh_environment(domain, task, pack.retrieval)
        load.execute_live(live, load.gold_calls(task))
        if final.digest != load.state_digest(live):
            ctx.failures.append(f"{info.id}: digest")
            continue
        trajectory = Trajectory(
            task=TaskRef(id=info.id, department=domain, split="train"),
            turns=tuple(gold_turns(pack, suite, info.id)),
        )
        for name in suite.basis(info.id):
            if name in ("DB", "NL_ASSERTION", "COMMUNICATE"):
                continue
            check = graders[name].verify(info.id, final, trajectory)
            if not check.passed:
                ctx.failures.append(f"{info.id}: {name} {check.detail}")


def gold_turns(pack: Any, suite: Any, task_id: str) -> list[Any]:
    """Gold calls with the results a live episode would have recorded."""
    state = pack.reset(task_id, 0)
    turns: list[Any] = []
    for call in suite.gold(task_id):
        stepped = pack.step(state, call)
        turns.extend((call, stepped.result))
        state = stepped.state
    return turns


@then("each final digest equals τ's own live replay")
def digests_match(ctx: Ctx) -> None:
    assert [f for f in ctx.failures if f.endswith("digest")] == []


@then("every pack check on the task's basis passes, except COMMUNICATE")
def checks_pass(ctx: Ctx) -> None:
    assert ctx.failures == []


@then("the catalogues have 114, 114, 50 and 97 tasks")
def catalogue_sizes(packs: dict[str, Any]) -> None:
    assert [len(packs[d].catalogue()) for d in DOMAINS] == [114, 114, 50, 97]


@then("the native splits are 74/40, 74/40, 30/20 and none for banking")
def native_splits(packs: dict[str, Any]) -> None:
    def counts(domain: str) -> tuple[int, int, int]:
        tasks = packs[domain].catalogue()
        return (
            sum(t.native_split == "train" for t in tasks),
            sum(t.native_split == "test" for t in tasks),
            sum(t.native_split is None for t in tasks),
        )

    assert [counts(d) for d in DOMAINS] == [(74, 40, 0), (74, 40, 0), (30, 20, 0), (0, 0, 97)]


@given("a banking task whose customer may use a subset of the customer tools")
def banking_subset(ctx: Ctx, packs: dict[str, Any]) -> None:
    pack = packs["banking_knowledge"]
    ctx.domain = "banking_knowledge"
    ctx.task_id = next(t.id for t in pack.catalogue() if pack.task(t.id).user_tools)


@when("its tools are listed")
def list_tools(ctx: Ctx, packs: dict[str, Any]) -> None:
    tools = packs[ctx.domain].tools(ctx.task_id)
    ctx.listed = tuple(sorted(t.name for t in tools if t.side == "customer"))


@then("its customer-side tools are exactly those the task allows")
def allowed_tools(ctx: Ctx, packs: dict[str, Any]) -> None:
    allowed = tuple(sorted(packs[ctx.domain].task(ctx.task_id).user_tools))
    assert ctx.listed == allowed


@given(parsers.parse('a retail customer whose model replies "{text}"'))
def stopping_customer(
    ctx: Ctx, packs: dict[str, Any], monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    import tau2.user.user_simulator as simulator
    from tau2.data_model.message import AssistantMessage

    from habitat_pack_tau import counterpart

    def generate(**kwargs: Any) -> AssistantMessage:
        return AssistantMessage(role="assistant", content=text)

    monkeypatch.setattr(simulator, "generate", generate)
    pack = packs["retail"]
    model = ModelEndpoint(
        role="customer.retail", model="openai/fake", base_url="http://x", governed=False
    )
    ctx.reply = ctx.customer = counterpart(pack, first_task(pack), model)


@when("the customer responds to the agent's greeting")
def respond(ctx: Ctx) -> None:
    greeting = Message(role="agent", content="Hi! How can I help you today?")
    ctx.reply = ctx.reply.respond((greeting,))


@then(parsers.parse('the reply ends the conversation with reason "{reason}"'))
def ends(ctx: Ctx, reason: str) -> None:
    assert ctx.reply.ends
    assert ctx.reply.reason == reason


@given(parsers.parse("a retail customer whose endpoint carries a thinking budget of {budget:d}"))
def budget_customer(
    ctx: Ctx, packs: dict[str, Any], monkeypatch: pytest.MonkeyPatch, budget: int
) -> None:
    import tau2.user.user_simulator as simulator
    from tau2.data_model.message import AssistantMessage

    from habitat_pack_tau import counterpart

    def generate(**kwargs: Any) -> AssistantMessage:
        ctx.sent = kwargs
        return AssistantMessage(role="assistant", content="Hello.")

    monkeypatch.setattr(simulator, "generate", generate)
    pack = packs["retail"]
    model = ModelEndpoint(
        role="customer.retail", model="openai/fake", base_url="http://x", governed=False,
        params={"temperature": 0, "extra_body": {"thinking_token_budget": budget}},
    )  # fmt: skip
    ctx.reply = counterpart(pack, first_task(pack), model)


@then(parsers.parse('its model call asked for "{field}" {value:d} in the request body'))
def customer_sent(ctx: Ctx, field: str, value: int) -> None:
    assert ctx.sent["extra_body"] == {field: value}, ctx.sent


@when("the customer responds after the agent has answered once")
def respond_later(ctx: Ctx) -> None:
    ctx.reply = ctx.reply.respond(
        (
            Message(role="agent", content="Hi! How can I help you today?"),
            Message(role="customer", content="Please cancel order #W1."),
            Message(role="agent", content="Order #W1 is cancelled."),
        )
    )


@then("the reply does not end the conversation")
def stays(ctx: Ctx) -> None:
    assert not ctx.reply.ends
    assert ctx.reply.reason == ""


@then(parsers.parse('the reply\'s message is "{text}"'))
def reply_message(ctx: Ctx, text: str) -> None:
    assert ctx.reply.message == text


@then("the reply is marked deferred")
def marked_deferred(ctx: Ctx) -> None:
    assert ctx.reply.deferred
    assert ctx.customer is not None


@when("the customer responds again")
def respond_again(ctx: Ctx) -> None:
    assert ctx.customer is not None
    ctx.reply = ctx.customer.respond(
        (
            Message(role="agent", content="Hi! How can I help you today?"),
            Message(role="customer", content="Please cancel order #W1."),
            Message(role="agent", content="Order #W1 is cancelled."),
            Message(role="customer", content=ctx.reply.message or ""),
            Message(role="agent", content="Is there anything else?"),
        )
    )


@then("the simulator's instructions say it is in the website's chat, before the scenario")
def chat_channel() -> None:
    from habitat_pack_tau.customer import CHANNEL, simulator_instructions

    text = simulator_instructions("SCENARIO", None)
    assert text.startswith(CHANNEL)
    assert "website's chat" in CHANNEL
    assert text.index(CHANNEL) < text.index("SCENARIO")


@then(parsers.parse('the customer message "{text}" reads as the ending "{reason}"'))
def reads_as(text: str, reason: str) -> None:
    from habitat_pack_tau.customer import end_reason

    assert end_reason(text) == ("" if reason == "none" else reason)


@then(
    parsers.parse(
        'the simulator\'s instructions for the scenario "{scenario}" start with the channel and '
        "it, then hold the stay clause"
    )
)
def stay_clause(scenario: str) -> None:
    from habitat_pack_tau.customer import CHANNEL, STAY, simulator_instructions

    assert simulator_instructions(scenario, None) == f"{CHANNEL}\n\n{scenario}\n\n{STAY}"


@then(parsers.parse('the customer message "{text}" {closes} the conversation'))
def closes_or_not(text: str, closes: str) -> None:
    from habitat_pack_tau.customer import closing

    assert closing(text) == (closes == "closes")


@then("a journey visit's simulator instructions keep the framing first and the notes last")
def journey_order() -> None:
    from habitat_pack_tau.customer import AGENT_FRAMING, CHANNEL, STAY, simulator_instructions

    found = simulator_instructions("Ask to cancel order 7.", "Short sentences.", "Order 7 paid.")
    assert found.split("\n\n") == [
        AGENT_FRAMING,
        CHANNEL,
        "Ask to cancel order 7.",
        STAY,
        "Short sentences.",
        "Order 7 paid.",
    ]


@pytest.mark.tau
def test_b1325_a_task_names_what_the_customer_must_be_told(packs: dict[str, Any]) -> None:
    """Design note 132 §5: retail 67 must tell the total; 105 tells nothing."""
    from habitat_pack_tau.suite import TauSuite

    suite = TauSuite(packs["retail"])
    assert suite.communicate_info("67") == ("829.43",)
    assert suite.communicate_info("105") == ()
