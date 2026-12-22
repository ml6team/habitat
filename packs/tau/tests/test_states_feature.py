"""Step definitions for features/states.feature (design note 090). Needs the τ clone.

The pinned fingerprints were written by `pinned.py` from `main` at `add120c`, before note
090 changed how the pack keeps environments and serializes state.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from habitat_core.canonical import canonical_json
from habitat_core.domain import EnvState, StepResult, ToolCall
from pytest_bdd import given, parsers, scenarios, then, when

from .pinned import fingerprint, probe_calls

pytestmark = pytest.mark.tau

scenarios("states.feature")

PINNED = Path(__file__).parent / "fixtures" / "pinned-states.json"
NESTED_READS = frozenset({"get_order_details", "get_user_details", "get_product_details"})
WRITES = frozenset(
    {
        "cancel_pending_order",
        "exchange_delivered_order_items",
        "modify_pending_order_address",
        "modify_pending_order_items",
        "modify_pending_order_payment",
        "modify_user_address",
        "return_delivered_order_items",
    }
)


def pack_of(domain: str) -> Any:
    from habitat_pack_tau import environment

    return environment(domain, {})


def gold_of(pack: Any, task_id: str) -> tuple[ToolCall, ...]:
    from habitat_pack_tau import evaluation

    return evaluation(pack).gold(task_id)


def stepped(pack: Any, state: EnvState, calls: tuple[ToolCall, ...]) -> list[StepResult]:
    found: list[StepResult] = []
    for call in calls:
        step = pack.step(state, call)
        found.append(step)
        state = step.state
    return found


def observed(steps: list[StepResult]) -> list[tuple[str, bool, str, str]]:
    return [(s.result.content, s.result.error, s.state.digest, s.state.content) for s in steps]


def task_with(pack: Any, names: frozenset[str]) -> str:
    return next(t.id for t in pack.catalogue() if any(c.name in names for c in gold_of(pack, t.id)))


class Ctx:
    def __init__(self) -> None:
        self.pack: Any = None
        self.task_id = ""
        self.states: list[EnvState] = []
        self.steps: list[list[StepResult]] = []
        self.domain = ""
        self.mismatches: list[str] = []


@pytest.fixture
def ctx(tau_data_dir: Path) -> Ctx:
    return Ctx()


@given("two retail states of a task whose gold calls read nested records")
def two_states(ctx: Ctx) -> None:
    ctx.pack = pack_of("retail")
    ctx.task_id = task_with(ctx.pack, NESTED_READS)
    ctx.states = [ctx.pack.reset(ctx.task_id, 0), ctx.pack.reset(ctx.task_id, 0)]


@when("the task's gold calls are stepped on both in turn, one call each")
def interleaved(ctx: Ctx) -> None:
    ctx.steps = [[], []]
    states = list(ctx.states)
    for call in gold_of(ctx.pack, ctx.task_id):
        for index in (0, 1):
            step = ctx.pack.step(states[index], call)
            ctx.steps[index].append(step)
            states[index] = step.state


@then("each one's results, digests and contents equal those of the task stepped alone")
def as_alone(ctx: Ctx) -> None:
    alone = pack_of("retail")
    expected = observed(stepped(alone, alone.reset(ctx.task_id, 0), gold_of(alone, ctx.task_id)))
    assert observed(ctx.steps[0]) == expected
    assert observed(ctx.steps[1]) == expected


@given("a fresh retail state of a task whose gold calls write")
def writing_task(ctx: Ctx) -> None:
    ctx.pack = pack_of("retail")
    ctx.task_id = task_with(ctx.pack, WRITES)
    ctx.states = [ctx.pack.reset(ctx.task_id, 0)]


@when("its gold calls are stepped")
def gold_stepped(ctx: Ctx) -> None:
    ctx.steps = [stepped(ctx.pack, ctx.states[0], gold_of(ctx.pack, ctx.task_id))]


@then("after every step that changed the digest, the content differs from the step before")
def changed_content(ctx: Ctx) -> None:
    previous = ctx.states[0]
    changes = 0
    for step in ctx.steps[0]:
        if step.state.digest != previous.digest:
            changes += 1
            assert step.state.content != previous.content
        previous = step.state
    assert changes, "the task's gold calls changed nothing"


def serialized(env: Any) -> str:
    """The pack's content of a τ environment, written out here as note 012 defines it."""
    agent = env.tools.db
    customer = env.user_tools.db if env.user_tools is not None else None
    shared = customer is not None and customer is agent

    def dump(db: Any) -> Any:
        return db.model_dump(mode="json") if db is not None else None

    return canonical_json(
        {"agent": dump(agent), "customer": None if shared else dump(customer), "shared": shared}
    )


@then("every content equals a serialization of τ's own database after the same calls")
def contents_are_tau(ctx: Ctx) -> None:
    from habitat_pack_tau import load
    from habitat_pack_tau.convert import to_tau_call

    env = load.fresh_environment("retail", ctx.pack.task(ctx.task_id))
    assert ctx.states[0].content == serialized(env)
    for call, step in zip(gold_of(ctx.pack, ctx.task_id), ctx.steps[0], strict=True):
        env.get_response(to_tau_call(call))
        assert step.state.content == serialized(env), call.name


@when(parsers.parse("every {domain} task's probe trajectory is stepped from reset"))
def probe_trajectories(ctx: Ctx, domain: str) -> None:
    ctx.domain = domain
    pinned = json.loads(PINNED.read_text())["domains"][domain]
    pack = pack_of(domain)
    ctx.mismatches = [
        info.id
        for info in pack.catalogue()
        if fingerprint(pack, info.id, probe_calls(gold_of(pack, info.id))) != pinned[info.id]
    ]
    assert len(pinned) == len(pack.catalogue())


@then("every fingerprint equals the pinned one")
def fingerprints(ctx: Ctx) -> None:
    assert ctx.mismatches == [], f"{ctx.domain}: {ctx.mismatches[:10]}"


@when(parsers.parse("every {domain} task's probe calls are folded"))
def folded(ctx: Ctx, domain: str) -> None:
    ctx.domain = domain
    pack = pack_of(domain)
    ctx.mismatches = []
    for info in pack.catalogue():
        calls = probe_calls(gold_of(pack, info.id))
        steps = stepped(pack, pack.reset(info.id, 3), calls)
        final = steps[-1].state.digest if steps else pack.reset(info.id, 3).digest
        if pack.fold(info.id, 3, calls) != final:
            ctx.mismatches.append(info.id)


@then("each folded digest equals the final digest of stepping them one by one")
def folds_match(ctx: Ctx) -> None:
    assert ctx.mismatches == [], f"{ctx.domain}: {ctx.mismatches[:10]}"


@given("a fresh airline state")
def fresh_airline(ctx: Ctx) -> None:
    ctx.pack = pack_of("airline")
    ctx.task_id = ctx.pack.catalogue()[0].id
    ctx.states = [ctx.pack.reset(ctx.task_id, 0)]


def first_key(content: str, table: str) -> str:
    return next(iter(json.loads(content)["agent"][table]))


@when("a lookup of one of its users is stepped")
def user_lookup(ctx: Ctx) -> None:
    user = first_key(ctx.states[0].content, "users")
    call = ToolCall(id="look", name="get_user_details", arguments={"user_id": user})
    ctx.steps = [[ctx.pack.step(ctx.states[0], call)]]
    assert not ctx.steps[0][0].result.error


@then("the digest is unchanged")
def digest_unchanged(ctx: Ctx) -> None:
    assert ctx.steps[0][0].state.digest == ctx.states[0].digest


@then("the content is the previous state's")
def same_content(ctx: Ctx) -> None:
    assert ctx.steps[0][0].state.content is ctx.states[0].content


@when("a retail task with gold calls is reset with seeds 1 and 2")
def two_seeds(ctx: Ctx) -> None:
    ctx.pack = pack_of("retail")
    ctx.task_id = task_with(ctx.pack, WRITES)
    ctx.states = [ctx.pack.reset(ctx.task_id, 1), ctx.pack.reset(ctx.task_id, 2)]


@then("both resets have the same content and digest")
def same_reset(ctx: Ctx) -> None:
    first, second = ctx.states
    assert (first.content, first.digest) == (second.content, second.digest)


@then("they carry the seeds 1 and 2")
def seeds(ctx: Ctx) -> None:
    assert [s.seed for s in ctx.states] == [1, 2]


@then("stepping its gold calls from either equals stepping them from a reset on a fresh pack")
def resets_step_alike(ctx: Ctx) -> None:
    gold = gold_of(ctx.pack, ctx.task_id)
    fresh = pack_of("retail")
    expected = observed(stepped(fresh, fresh.reset(ctx.task_id, 1), gold))
    assert observed(stepped(ctx.pack, ctx.states[0], gold)) == expected
    assert observed(stepped(ctx.pack, ctx.states[1], gold)) == expected


@given("a fresh retail state")
def fresh_retail(ctx: Ctx) -> None:
    ctx.pack = pack_of("retail")
    ctx.task_id = ctx.pack.catalogue()[0].id
    ctx.states = [ctx.pack.reset(ctx.task_id, 0)]


@when("a lookup of one of its orders is stepped twice on that state")
def order_lookup_twice(ctx: Ctx) -> None:
    order = first_key(ctx.states[0].content, "orders")
    call = ToolCall(id="look", name="get_order_details", arguments={"order_id": order})
    ctx.steps = [[ctx.pack.step(ctx.states[0], call), ctx.pack.step(ctx.states[0], call)]]
    assert not ctx.steps[0][0].result.error


@then("both results, digests and contents are equal")
def twice_equal(ctx: Ctx) -> None:
    first, second = observed(ctx.steps[0])
    assert first == second
