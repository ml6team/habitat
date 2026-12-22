"""The model versions on a role's usage (design note 119): the pure fold, the history reader,
and the verifier and planner sub-agents, which count under the resolve role. Offline: DSPy's
DummyLM answers as "dummy"."""

import asyncio

import dspy
from habitat_core.domain import ModelEndpoint
from hypothesis import given
from hypothesis import strategies as st

from habitat_rollout.core.loop import ProposedCall
from habitat_rollout.core.render import add_usage, returned_models
from habitat_rollout.shell.modules import Usages, make_planner, make_verifier

ROLE = "agent.ava.resolve"
ENDPOINT = ModelEndpoint(role=ROLE, model="dummy", base_url="http://x", governed=False)
calls = st.lists(st.lists(st.sampled_from(("v1", "v2", "v3")), max_size=3), max_size=6)


@given(calls)
def test_a_roles_usage_names_each_version_once_in_first_seen_order(
    returned: list[list[str]],
) -> None:
    usage: Usages = {}
    for versions in returned:
        usage = add_usage(usage, ROLE, {}, None, versions)
    seen = [version for versions in returned for version in versions]
    found = list(usage[ROLE].returned_models) if returned else []
    assert sorted(found) == sorted(set(seen))
    assert found == sorted(found, key=seen.index)


def test_history_entries_without_a_version_name_none() -> None:
    history: list[dict[str, object]] = [
        {"response_model": "v2"},
        {"response_model": None},
        {},
        {"response_model": ""},
        {"response_model": "v1"},
        {"response_model": "v2"},
    ]
    assert returned_models(history) == ("v2", "v1")


def test_the_verifier_and_the_planner_name_the_version_under_resolve() -> None:
    verify = make_verifier(ENDPOINT, lm=dspy.utils.DummyLM([{"approve": "true", "reason": "Ok."}]))
    plan = make_planner(ENDPOINT, lm=dspy.utils.DummyLM([{"calls": '["find_member"]'}]))

    async def run() -> Usages:
        _, usage = await verify("Be kind.", "Customer: hi", ProposedCall(name="renew"), {})
        _, usage = await plan("Be kind.", "Customer: hi", (), usage)
        return usage

    usage = asyncio.run(run())[ROLE]
    assert (usage.calls, usage.returned_models) == (2, ("dummy",))


def test_an_answer_the_planner_cannot_parse_still_names_the_version_that_gave_it() -> None:
    plan = make_planner(ENDPOINT, lm=dspy.utils.DummyLM([{"nonsense": "?"}] * 4))

    async def run() -> tuple[tuple[str, ...], Usages]:
        return await plan("Be kind.", "Customer: hi", (), {})

    names, usage = asyncio.run(run())
    assert (names, usage[ROLE].returned_models) == ((), ("dummy",))
