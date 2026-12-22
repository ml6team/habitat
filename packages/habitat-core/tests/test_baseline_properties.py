"""Laws of the baseline condition (design note 119): the sentinel pools in any order (B119.11),
the ids are deterministic and the behaviour id ignores only the task catalogue, coverage never
plays a recorded item (B119.19), and a model field is never waivable (B119.3)."""

from datetime import UTC, datetime
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.baseline import (
    AgentSetup,
    BaselineContent,
    ConditionEntry,
    ConditionIndex,
    Configuration,
    Fingerprint,
    NeededTask,
    Scan,
    behaviour_id,
    classify_change,
    content_id,
    coverage,
    drift_estimate,
    version_diff,
)
from habitat_core.events import ConditionItemRecorded, SentinelRecorded
from habitat_core.state import MODEL_VERSION_FIELDS

T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
names = st.text(alphabet="abcdefgh0123456789", min_size=1, max_size=6)


@st.composite
def sentinels(draw: st.DrawFn) -> tuple[SentinelRecorded, ...]:
    count = draw(st.integers(min_value=0, max_value=40))
    return tuple(
        SentinelRecorded(
            condition="c",
            run=draw(st.sampled_from(("exp-a", "exp-b", "exp-c", "exp-d"))),
            department="retail",
            task_id=str(i),
            episode_id=f"e{i}",
            passed=draw(st.booleans()),
            condition_passed=tuple(draw(st.lists(st.booleans(), min_size=0, max_size=3))),
        )
        for i in range(count)
    )


@settings(max_examples=60, deadline=None)
@given(data=st.data(), replays=sentinels())
def test_b119_11_pooling_does_not_depend_on_the_order(
    data: st.DataObject, replays: tuple[SentinelRecorded, ...]
) -> None:
    estimate = drift_estimate(replays, condition="c", tolerance=0.03)
    shuffled = tuple(data.draw(st.permutations(replays)))
    assert drift_estimate(shuffled, condition="c", tolerance=0.03) == estimate
    paired = [r for r in replays if r.condition_passed]
    assert estimate.episodes == len(paired)
    assert estimate.unpaired == len(replays) - len(paired)
    assert -1.0 <= estimate.low <= estimate.high <= 1.0
    if estimate.mean is not None:
        # The empirical mean never leaves the sequence: no constant bet gains against it.
        assert estimate.low <= estimate.mean <= estimate.high


@st.composite
def contents(draw: st.DrawFn) -> BaselineContent:
    agents = draw(st.dictionaries(names, st.tuples(names, names, names), min_size=1, max_size=3))
    return BaselineContent(
        configuration=Configuration(
            agents={
                a: AgentSetup(context=c, harness=h, model=m) for a, (c, h, m) in agents.items()
            },
            organisation=draw(names),
        ),
        scan=Scan(
            pack=draw(names),
            catalogue=draw(names),
            tools=draw(names),
            people=draw(st.dictionaries(names, names, max_size=3)),
            customer_route=draw(names),
            grader=draw(names),
            reward_basis=draw(names),
            model_versions=draw(st.dictionaries(names, names, max_size=2)),
            snapshot=draw(st.none() | names),
        ),
    )


SCAN_FIELDS = ("pack", "catalogue", "tools", "customer_route", "grader", "reward_basis")


@given(content=contents(), field=st.sampled_from(SCAN_FIELDS), value=names)
def test_ids_are_deterministic_and_the_behaviour_id_ignores_only_the_catalogue(
    content: BaselineContent, field: str, value: str
) -> None:
    again = BaselineContent.model_validate_json(content.model_dump_json())
    assert content_id(again) == content_id(content)
    assert behaviour_id(again) == behaviour_id(content)
    document: dict[str, Any] = content.model_dump(mode="json")
    document["scan"][field] = f"{value}!"  # "!" is not in the names' alphabet: a new value
    other = BaselineContent.model_validate(document)
    assert content_id(other) != content_id(content)
    assert version_diff(content, other) == (f"scan.{field}",)
    if field == "catalogue":
        assert behaviour_id(other) == behaviour_id(content)
    else:
        assert behaviour_id(other) != behaviour_id(content)


@given(content=contents(), agent=names)
def test_a_configuration_change_changes_the_behaviour(content: BaselineContent, agent: str) -> None:
    # "x", "y" and "z" are not in the names' alphabet: the agent is new or set up anew.
    agents = {
        **content.configuration.agents,
        agent: AgentSetup(context="x", harness="y", model="z"),
    }
    other = content.model_copy(
        update={"configuration": content.configuration.model_copy(update={"agents": agents})}
    )
    assert behaviour_id(other) != behaviour_id(content)
    assert version_diff(content, other)


def _item(digest: str, repeat: int) -> ConditionItemRecorded:
    return ConditionItemRecorded(
        condition="c",
        baseline="retail",
        version=1,
        profile="fast",
        part="held_out",
        department="retail",
        task_id=digest,
        task_digest=digest,
        repeat=repeat,
        episode_id=f"{digest}-{repeat}",
        run="measure",
        trajectory="t",
        outcome="pass",
        cost_usd=0.08,
    )


@given(
    recorded=st.sets(st.tuples(st.sampled_from("abcdefghij"), st.integers(0, 3)), max_size=30),
    wanted=st.lists(st.sampled_from("abcdefghijklmn"), max_size=20),
    repeats=st.integers(1, 3),
)
def test_b119_19_coverage_never_plays_a_recorded_item(
    recorded: set[tuple[str, int]], wanted: list[str], repeats: int
) -> None:
    items: dict[str, dict[int, ConditionEntry]] = {}
    for digest, repeat in sorted(recorded):
        items.setdefault(digest, {})[repeat] = ConditionEntry(at=T0, item=_item(digest, repeat))
    index = ConditionIndex(condition="c", items=items, parts=dict.fromkeys(items, "held_out"))
    needed = tuple(NeededTask(department="retail", task_id=d, task_digest=d) for d in wanted)
    plan = coverage(index, needed, repeats)
    missing = {(m.task_digest, m.repeat) for m in plan.missing}
    wanted_items = {(d, r) for d in wanted for r in range(repeats)}
    assert not missing & recorded
    assert missing | (wanted_items & recorded) == wanted_items
    assert len(plan.missing) == len(missing)
    assert set(plan.tasks_to_play).isdisjoint(plan.tasks_reused)
    assert set(plan.tasks_to_play) | set(plan.tasks_reused) == set(wanted)
    assert plan.items_reused == len(wanted_items & recorded)


def _fingerprint(role: str, route: str, returned: tuple[str, ...]) -> Fingerprint:
    return Fingerprint(
        routes={role: route},
        returned_models={role: returned},
        customer_route="customer@fast",
        prompts="p",
        harness="h",
        tools="t",
        pack="k",
        catalogue="c",
        episode_code="e",
        gateway="g",
        prices="2026-10-15",
        report_code="r",
        grader="v",
    )


@given(role=names, route=names, version=names)
def test_b119_3_a_changed_model_is_asked_and_its_field_is_never_waivable(
    role: str, route: str, version: str
) -> None:
    old = _fingerprint(role, route, (version,))
    new = _fingerprint(role, f"{route}-new", (version, f"{version}-new"))
    changes = classify_change(old, new)
    assert set(changes.values()) == {"ask"}
    assert len(changes) == 2
    assert all(field.startswith(MODEL_VERSION_FIELDS) for field in changes)
    # A role that returned only versions already seen is no change.
    assert classify_change(old, _fingerprint(role, route, ())) == {}
