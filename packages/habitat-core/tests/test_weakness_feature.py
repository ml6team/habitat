"""Step definitions for features/weakness.feature (design note 109 §2, §3). Pure."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.weakness import (
    CallSeen,
    Cluster,
    Failure,
    Signature,
    Surface,
    clusters,
    route,
    signature_of,
)

scenarios("weakness.feature")


class Ctx:
    def __init__(self) -> None:
        self.failures: list[Failure] = []
        self.signature: Signature | None = None
        self.clusters: tuple[Cluster, ...] = ()
        self.cluster: Cluster | None = None
        self.surface: Surface | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def failure(
    episode: str,
    *,
    split: str = "train",
    failed: tuple[str, ...] = ("DB",),
    termination: str = "agent_closed",
    calls: tuple[CallSeen, ...] = (),
    task: str = "1",
) -> Failure:
    return Failure(
        episode=episode, split=split, department="retail", task=task, failed=failed,
        termination=termination, calls=calls, diff_root="orders",
    )  # fmt: skip


@given(
    parsers.parse(
        'a failed train episode whose agent called "{tool}" before any read and failed the '
        'check "{check}"'
    )
)
def early_write(ctx: Ctx, tool: str, check: str) -> None:
    ctx.failures.append(
        failure(
            "t1",
            failed=(check,),
            calls=(CallSeen(tool=tool, write=True), CallSeen(tool="get_order_details")),
        )
    )


@given(
    parsers.parse(
        'a failed train episode whose last call to "{tool}" failed and that failed the check '
        '"{check}"'
    )
)
def unrecovered(ctx: Ctx, tool: str, check: str) -> None:
    ctx.failures.append(
        failure(
            "t1",
            failed=(check,),
            calls=(
                CallSeen(tool="find_user_id_by_email"),
                CallSeen(tool=tool, error=True),
                CallSeen(tool=tool, error=True),
            ),
        )
    )


@given(parsers.parse('a failed train episode that ended with "{termination}" and failed no check'))
def looped(ctx: Ctx, termination: str) -> None:
    ctx.failures.append(failure("t1", failed=(), termination=termination))


@when("its signature is computed")
def compute(ctx: Ctx) -> None:
    ctx.signature = signature_of(ctx.failures[0])


@then(parsers.parse('it is "{check}", "{behaviour}", "{mechanism}"'))
def is_signature(ctx: Ctx, check: str, behaviour: str, mechanism: str) -> None:
    assert ctx.signature is not None
    assert (ctx.signature.check, ctx.signature.behaviour, ctx.signature.mechanism) == (
        check,
        behaviour,
        mechanism,
    )


@given("three failed train episodes with one signature and one with another")
def four(ctx: Ctx) -> None:
    write = (CallSeen(tool="cancel_pending_order", write=True),)
    ctx.failures += [failure(f"t{n}", calls=write, task=str(n)) for n in (1, 2, 3)] + [
        failure("t4", failed=("COMMUNICATE",), task="4")
    ]


@given("a failed validation episode with the first signature")
def validation(ctx: Ctx) -> None:
    write = (CallSeen(tool="cancel_pending_order", write=True),)
    ctx.failures.append(failure("v1", split="validation", calls=write, task="9"))


@when("they are mined")
def mine(ctx: Ctx) -> None:
    ctx.clusters = clusters(ctx.failures)


@then("there are two clusters, the first with three episodes")
def two(ctx: Ctx) -> None:
    assert len(ctx.clusters) == 2
    assert ctx.clusters[0].episodes == ("t1", "t2", "t3")
    assert ctx.clusters[0].support == 3


@then("no cluster holds the validation episode")
def no_validation(ctx: Ctx) -> None:
    assert all("v1" not in c.episodes for c in ctx.clusters)


@given(parsers.parse('a cluster "{check}", "{behaviour}", "{mechanism}" of {tasks:d} tasks'))
def a_cluster(ctx: Ctx, check: str, behaviour: str, mechanism: str, tasks: int) -> None:
    ctx.cluster = Cluster.model_validate(
        {
            "signature": {"check": check, "behaviour": behaviour, "mechanism": mechanism},
            "episodes": [f"t{n}" for n in range(tasks)],
            "tasks": [f"retail/{n}" for n in range(tasks)],
            "chain": ["find_user_id_by_email", "get_order_details"]
            if behaviour == "missing_write" else [],
        }
    )  # fmt: skip


@when("it is routed")
def routed(ctx: Ctx) -> None:
    assert ctx.cluster is not None
    ctx.surface = route(ctx.cluster)


@then(parsers.parse('its surface is "{surface}"'))
def surface_is(ctx: Ctx, surface: str) -> None:
    assert ctx.surface == surface


def test_missing_write_without_a_shared_chain_goes_to_the_context() -> None:
    """B109.9: a missing write whose records repeat no read chain is the context's."""
    found = Cluster.model_validate(
        {
            "signature": {"check": "DB", "behaviour": "missing_write", "mechanism": "orders"},
            "episodes": ["t1", "t2"],
            "tasks": ["retail/1", "retail/2"],
        }
    )
    assert route(found) == "context"
    with_chain = found.model_copy(update={"chain": ("find_user_id_by_email", "get_order_details")})
    assert route(with_chain) == "harness_code"
