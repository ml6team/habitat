"""Step definitions for features/processes.feature (design note 044).

The rule is pure over call names and arguments, so every scenario but B044.6 runs without
τ's data; B044.6 labels every base task's real gold and needs the pinned clone.
"""

from pathlib import Path

import pytest
from habitat_core.domain import ToolCall
from habitat_core.triage import process_problems
from hypothesis import given as hypothesis_given
from hypothesis import settings
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_pack_tau.processes import CATALOGUES, DEFINING, TELECOM_STAGES, process_of

scenarios("processes.feature")

DOMAINS = ("retail", "telecom", "airline", "banking_knowledge")
NAMES = sorted(
    {
        *(n for table in DEFINING.values() for n in table),
        *(n for _, tools in TELECOM_STAGES for n in tools),
        "transfer_to_human_agents",
        "get_order_details",
        "calculate",
        "log_verification",
        "give_discoverable_user_tool",
    }
)


def call(index: int, spec: str) -> ToolCall:
    """`name`, or `discoverable:tool_name` for banking's discoverable tools."""
    name, _, named = spec.partition(":")
    arguments: dict[str, object] = {}
    if named:
        key = "agent_tool_name" if "agent" in name else "discoverable_tool_name"
        arguments = {key: named, "arguments": "{}"}
    return ToolCall(id=f"g{index}", name=name, arguments=arguments)  # type: ignore[arg-type]


class Ctx:
    def __init__(self) -> None:
        self.domain = ""
        self.calls: tuple[ToolCall, ...] = ()
        self.label = ""
        self.problems: dict[str, tuple[str, ...]] = {}
        self.labels: dict[str, set[str]] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('the τ domain "{domain}"'))
def domain(ctx: Ctx, domain: str) -> None:
    ctx.domain = domain


@given(parsers.parse("gold calls {calls}"))
def gold(ctx: Ctx, calls: str) -> None:
    specs = [c.strip().strip('"') for c in calls.split('", "')]
    ctx.calls = tuple(call(i, spec) for i, spec in enumerate(specs))


@given("each of the four τ domains")
def four(ctx: Ctx) -> None:
    assert set(CATALOGUES) == set(DOMAINS)


@when("the τ pack labels them")
def labels(ctx: Ctx) -> None:
    ctx.label = process_of(ctx.domain, ctx.calls)


@when("its catalogue is checked and random call sequences are labelled")
def checked(ctx: Ctx) -> None:
    ctx.problems = {d: process_problems(CATALOGUES[d]) for d in DOMAINS}


@then(parsers.parse('the label is "{label}"'))
def is_label(ctx: Ctx, label: str) -> None:
    assert ctx.label == label


@then("no catalogue has a problem")
def sound(ctx: Ctx) -> None:
    assert ctx.problems == dict.fromkeys(DOMAINS, ())


@then("every label is one its domain declares")
def declared() -> None:
    every_label_is_declared()


@settings(max_examples=200, deadline=None)
@hypothesis_given(st.sampled_from(DOMAINS), st.lists(st.sampled_from(NAMES), max_size=8))
def every_label_is_declared(domain: str, names: list[str]) -> None:
    found = process_of(domain, tuple(call(i, n) for i, n in enumerate(names)))
    assert found in {p.label for p in CATALOGUES[domain]}


def test_every_defining_label_is_declared() -> None:
    for domain, table in DEFINING.items():
        assert set(table.values()) <= {p.label for p in CATALOGUES[domain]}
    assert {label for label, _ in TELECOM_STAGES} <= {p.label for p in CATALOGUES["telecom"]}


@given("τ's data at the pinned tag")
def tau_data(tau_data_dir: Path) -> None:
    assert tau_data_dir.is_dir()


@when("every base task's gold is labelled")
def label_every_task(ctx: Ctx) -> None:
    from habitat_pack_tau import environment, evaluation

    for name in DOMAINS:
        pack = environment(name, {})
        suite = evaluation(pack)
        ctx.labels[name] = {pack.process_of(suite.gold(t.id)) for t in pack.catalogue()}


@then("every label is declared by its domain")
def all_declared(ctx: Ctx) -> None:
    for name, found in ctx.labels.items():
        assert found <= {p.label for p in CATALOGUES[name]}, name
    assert len(ctx.labels["retail"]) >= 8
