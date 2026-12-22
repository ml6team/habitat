"""Unit and property tests for the library pack: protocols, catalogue, tools, policy, state."""

import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from habitat_core.diff import diff_json
from habitat_core.domain import Message, ToolCall, ToolResult, Turn
from habitat_sdk.protocols import (
    Counterpart,
    EnvironmentPack,
    EvaluationSuite,
    Grader,
    missing_members,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import JsonValue

from habitat_pack_library import counterpart, environment
from habitat_pack_library.core.replay import Say, Use
from habitat_pack_library.core.tasks import TASKS, task
from habitat_pack_library.pack import LibraryEnvironment
from habitat_pack_library.server import main
from habitat_pack_library.store import dump, memory
from habitat_pack_library.suite import LibrarySuite

from .conftest import replay

AGENT_TOOLS = {
    "find_member": ("read", {"query"}),
    "get_loans": ("read", {"member_id"}),
    "search_catalogue": ("read", {"query"}),
    "renew_loan": ("write", {"member_id", "loan_id"}),
    "place_hold": ("write", {"member_id", "book_id"}),
    "cancel_hold": ("write", {"member_id", "hold_id"}),
    "waive_fee": ("write", {"member_id", "fee_id"}),
    "transfer_to_librarian": ("write", {"member_id", "summary"}),
}
CUSTOMER_TOOLS = {"read_library_card": ("read", set[str]())}

# What each task's gold is meant to change, restated here independently of the pack.
INTENDED = {
    "renew-first": {("loans", "L0101")},
    "renew-held": set[tuple[str, str]](),
    "hold-moby": {("holds", "H0302")},
    "waive-late-fee": {("fees", "F0401")},
    "card-cancel-hold": {("holds", "H0501")},
    "renew-two-loans": {("loans", "L0602")},
    "waive-second-fee": {("transfers", "T0001")},
    "hold-swap": {("holds", "H0801"), ("holds", "H0804")},
    # Extended on 8 Oct 2026.
    "cancel-by-number": {("holds", "H0901")},
    "renew-pick-title": {("loans", "L1002")},
    "hold-by-title": {("holds", "H0001")},
    "hold-at-limit": set[tuple[str, str]](),
    "cancel-hold-by-title": {("holds", "H1301")},
    "card-waive": {("fees", "F1401")},
    "waive-small-fee": {("fees", "F1501")},
    "name-twice-hold": {("holds", "H0001")},
    "waive-too-large": {("transfers", "T0001")},
    "lost-book": {("transfers", "T0001")},
    "renew-and-hold": {("loans", "L1901"), ("holds", "H0001")},
    "renew-one-held": {("loans", "L2001")},
    "hold-one-of-two": {("holds", "H2102")},
    "cancel-and-waive": {("holds", "H2201"), ("fees", "F2201")},
    "membership-change": {("transfers", "T0001")},
    "renew-own-not-partner": {("loans", "L2401")},
    "waive-by-number": {("fees", "F2501")},
    "name-twice-renew": {("loans", "L2601")},
    "card-renew": {("loans", "L2701")},
    "hold-third": {("holds", "H2804")},
    "cancel-hold-pick": {("holds", "H2902")},
    "damaged-book": {("transfers", "T0001")},
    "renew-max-floor": set[tuple[str, str]](),
    "waive-small-and-large": {("fees", "F3201"), ("transfers", "T0001")},
}


def call(name: str, side: str = "agent", **arguments: JsonValue) -> ToolCall:
    return ToolCall(id="t1", name=name, arguments=arguments, side=side)  # type: ignore[arg-type]


# -- protocols and factories ------------------------------------------------------------------


def test_objects_conform_to_the_protocols(pack: LibraryEnvironment, suite: LibrarySuite) -> None:
    environment_pack: EnvironmentPack = pack
    customer: Counterpart = counterpart(pack, "renew-first", None)
    evaluation_suite: EvaluationSuite = suite
    graders: tuple[Grader, ...] = suite.graders()
    assert missing_members(environment_pack, EnvironmentPack) == ()
    assert missing_members(customer, Counterpart) == ()
    assert missing_members(evaluation_suite, EvaluationSuite) == ()
    assert [missing_members(g, Grader) for g in graders] == [()]
    assert [(g.name, g.kind) for g in graders] == [("SQL_ASSERTION", "state")]
    assert (pack.name, pack.domain, pack.mode) == ("library", "library", "twin")
    assert (suite.name, suite.domain) == ("library", "library")


def test_an_unknown_domain_is_refused() -> None:
    with pytest.raises(ValueError, match="retail"):
        environment("retail", {})


def test_an_unknown_task_is_refused(pack: LibraryEnvironment) -> None:
    with pytest.raises(KeyError, match="no-such-task"):
        pack.reset("no-such-task", 0)
    with pytest.raises(KeyError, match="no-such-task"):
        counterpart(pack, "no-such-task", None)


# -- catalogue --------------------------------------------------------------------------------


def test_the_catalogue_has_twenty_one_train_and_eleven_test_tasks(
    pack: LibraryEnvironment,
) -> None:
    catalogue = pack.catalogue()
    assert len({t.id for t in catalogue}) == len(catalogue) == 32
    assert Counter(t.native_split for t in catalogue) == {"train": 21, "test": 11}
    assert {t.id for t in catalogue} == set(INTENDED)


def test_the_catalogue_covers_a_refusal_a_card_read_and_a_waiver(suite: LibrarySuite) -> None:
    writes = {name for name, (kind, _) in AGENT_TOOLS.items() if kind == "write"}
    golds = {t.id: suite.gold(t.id) for t in TASKS}
    refusals = [
        task_id
        for task_id, gold in golds.items()
        if {c.name for c in gold} & writes <= {"transfer_to_librarian"}
    ]
    assert len(refusals) >= 2
    assert any(
        c.name == "read_library_card" and c.side == "customer"
        for gold in golds.values()
        for c in gold
    )
    assert any(c.name == "waive_fee" for gold in golds.values() for c in gold)


def test_every_script_ends_with_a_line_and_its_calls_are_the_customers() -> None:
    for library_task in TASKS:
        assert isinstance(library_task.script[-1], Say), library_task.id
        uses = [s.call for s in library_task.script if isinstance(s, Use)]
        assert all(c.side == "customer" for c in uses), library_task.id
        assert all(c.name in CUSTOMER_TOOLS for c in uses), library_task.id


# -- tools and policy -------------------------------------------------------------------------


def test_tools_have_fixed_names_kinds_sides_and_arguments(pack: LibraryEnvironment) -> None:
    specs = pack.tools("renew-first")
    expected = {**{n: (k, a, "agent") for n, (k, a) in AGENT_TOOLS.items()}} | {
        n: (k, a, "customer") for n, (k, a) in CUSTOMER_TOOLS.items()
    }
    observed = {
        s.name: (s.kind, set(dict(s.parameters).get("properties", {}) or {}), s.side)  # type: ignore[arg-type]
        for s in specs
    }
    assert observed == expected
    assert all(s.description for s in specs)


def test_the_policy_states_the_rules(pack: LibraryEnvironment) -> None:
    policy = pack.policy()
    for rule in ("twice", "three active holds", "under 5.00 euro", "calendar year", "librarian"):
        assert rule in policy


@pytest.mark.parametrize(
    ("task_id", "refused", "says"),
    [
        (
            "hold-swap",
            call("place_hold", member_id="M1001", book_id="B010"),
            "three active holds",
        ),
        ("hold-moby", call("place_hold", member_id="M1003", book_id="B003"), "already"),
        ("waive-second-fee", call("waive_fee", member_id="M1002", fee_id="F0702"), "this year"),
        ("waive-second-fee", call("waive_fee", member_id="M1002", fee_id="F0703"), "5.00"),
        ("card-cancel-hold", call("cancel_hold", member_id="M1001", hold_id="H0501"), "M1001"),
        ("renew-first", call("renew_loan", member_id="M1002", loan_id="L0101"), "M1002"),
        ("renew-first", call("renew_loan", member_id="M1001", loan_id="L9999"), "L9999"),
        ("renew-first", call("get_loans", member_id="M9999"), "M9999"),
        ("renew-first", call("renew_loan", member_id="M1001"), "loan_id"),
        ("renew-first", call("transfer_to_librarian", member_id="M1001", summary=" "), "summary"),
    ],
)
def test_refusals_are_errors_that_change_nothing(
    pack: LibraryEnvironment, task_id: str, refused: ToolCall, says: str
) -> None:
    start = pack.reset(task_id, 0)
    stepped = pack.step(start, refused)
    assert stepped.result.error
    assert says in stepped.result.content
    assert stepped.state == start


def test_a_waiver_from_last_year_does_not_count(pack: LibraryEnvironment) -> None:
    stepped = pack.step(
        pack.reset("waive-late-fee", 0), call("waive_fee", member_id="M1004", fee_id="F0401")
    )
    assert not stepped.result.error, stepped.result.content


# -- gold -------------------------------------------------------------------------------------


@pytest.mark.parametrize("task_id", sorted(INTENDED))
def test_gold_changes_only_what_the_task_intends(
    pack: LibraryEnvironment, suite: LibrarySuite, task_id: str
) -> None:
    start = pack.reset(task_id, 0)
    final = replay(pack, task_id, suite.gold(task_id))
    changed = {tuple(c.path.split("/")[1:3]) for c in diff_json(start.content, final.content)}
    assert changed == INTENDED[task_id]


@pytest.mark.parametrize("task_id", sorted(INTENDED))
def test_gold_calls_name_tools_on_their_own_side(suite: LibrarySuite, task_id: str) -> None:
    sides = dict.fromkeys(AGENT_TOOLS, "agent") | dict.fromkeys(CUSTOMER_TOOLS, "customer")
    assert all(sides[c.name] == c.side for c in suite.gold(task_id))
    assert task(task_id).id == task_id


# -- state ------------------------------------------------------------------------------------


@pytest.mark.parametrize("task_id", sorted(INTENDED))
def test_the_start_state_round_trips_through_sqlite(pack: LibraryEnvironment, task_id: str) -> None:
    state = pack.reset(task_id, 7)
    connection = memory(state.content)
    try:
        assert dump(connection) == state.content
    finally:
        connection.close()
    assert state.digest.startswith("sha256:")
    assert (state.pack, state.task_id, state.seed) == ("library", task_id, 7)


def test_a_snapshot_whose_digest_does_not_match_is_refused(pack: LibraryEnvironment) -> None:
    snapshot = pack.snapshot(pack.reset("renew-first", 0))
    tampered = snapshot.model_copy(update={"content": snapshot.content.replace(b"L0101", b"L0102")})
    with pytest.raises(ValueError, match="digest"):
        pack.restore(tampered)


# -- the replay customer ----------------------------------------------------------------------


def test_the_replay_customer_is_a_function_of_the_transcript(pack: LibraryEnvironment) -> None:
    transcript: tuple[Turn, ...] = (Message(role="agent", content="Hi"),)
    first = counterpart(pack, "card-cancel-hold", None)
    second = counterpart(pack, "card-cancel-hold", None)
    assert first.respond(transcript) == first.respond(transcript) == second.respond(transcript)


def test_the_replay_customer_refuses_after_its_script_has_ended(pack: LibraryEnvironment) -> None:
    customer = counterpart(pack, "renew-first", None)
    said = [s.text for s in task("renew-first").script if isinstance(s, Say)]
    transcript: tuple[Turn, ...] = tuple(Message(role="customer", content=line) for line in said)
    with pytest.raises(ValueError, match="ended"):
        customer.respond(transcript)


def test_a_customer_call_with_its_result_counts_as_one_move(pack: LibraryEnvironment) -> None:
    customer = counterpart(pack, "card-cancel-hold", None)
    script = task("card-cancel-hold").script
    used = next(s.call for s in script if isinstance(s, Use))
    transcript: tuple[Turn, ...] = (
        Message(role="customer", content="first"),
        used,
        ToolResult(call_id=used.id, content="{}"),
    )
    reply = customer.respond(transcript)
    assert reply.message == next(s.text for s in script[2:] if isinstance(s, Say))


# -- properties -------------------------------------------------------------------------------

NAMES = (*AGENT_TOOLS, *CUSTOMER_TOOLS, "launch_rocket")
MEMBERS = tuple(f"M10{n:02d}" for n in range(1, 37))
IDS = st.sampled_from(
    (
        *("L0101", "L0201", "L0601", "L0602", "H0301", "H0501", "H0502", "H0801", "F0401"),
        *("F0702", "L1002", "L2001", "L2002", "H1201", "H2101", "H2803", "F1501", "F3202"),
    )
)


@st.composite
def calls(draw: st.DrawFn) -> ToolCall:
    name = draw(st.sampled_from(NAMES))
    member = draw(st.sampled_from(MEMBERS))
    item = draw(IDS)
    arguments: dict[str, JsonValue] = {
        "find_member": {"query": draw(st.sampled_from(("Ada", "ada.okafor@example.org", "M1005")))},
        "get_loans": {"member_id": member},
        "search_catalogue": {"query": draw(st.sampled_from(("Austen", "moby", "x")))},
        "renew_loan": {"member_id": member, "loan_id": item},
        "place_hold": {"member_id": member, "book_id": draw(st.sampled_from(("B003", "B010")))},
        "cancel_hold": {"member_id": member, "hold_id": item},
        "waive_fee": {"member_id": member, "fee_id": item},
        "transfer_to_librarian": {"member_id": member, "summary": "Wants a word with you."},
    }.get(name, {})  # type: ignore[assignment]
    side = draw(st.sampled_from(("agent", "agent", "customer")))
    return ToolCall(id="p1", name=name, arguments=arguments, side=side)


PROPERTIES = settings(
    max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)


@PROPERTIES
@given(task_id=st.sampled_from(sorted(INTENDED)), sequence=st.lists(calls(), max_size=4))
def test_stepping_is_a_function_of_state_and_call(
    pack: LibraryEnvironment, task_id: str, sequence: list[ToolCall]
) -> None:
    kinds = {s.name: s.kind for s in pack.tools(task_id)}
    state = pack.reset(task_id, 0)
    for each in sequence:
        first, second = pack.step(state, each), pack.step(state, each)
        assert first == second
        if first.result.error or kinds.get(each.name) == "read":
            assert first.state.digest == state.digest
        restored = pack.restore(pack.snapshot(first.state))
        assert restored == first.state
        state = first.state


# -- calling contexts and the standalone command ----------------------------------------------


def test_step_works_inside_a_running_event_loop_and_from_a_worker_thread(
    pack: LibraryEnvironment,
) -> None:
    renew = call("renew_loan", member_id="M1001", loan_id="L0101")
    start = pack.reset("renew-first", 0)
    expected = pack.step(start, renew)

    async def inside_a_loop() -> object:
        return pack.step(start, renew)

    assert asyncio.run(inside_a_loop()) == expected
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda _: pack.step(start, renew), range(4))) == [expected] * 4


def test_the_standalone_command_never_overwrites_a_file(tmp_path: Path) -> None:
    existing = tmp_path / "library.db"
    existing.write_bytes(b"")
    with pytest.raises(FileExistsError):
        main(["--db", str(existing), "--task", "renew-first"])
    assert existing.read_bytes() == b""


def test_the_standalone_command_needs_a_file_or_a_task(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["--db", str(tmp_path / "missing.db")])
