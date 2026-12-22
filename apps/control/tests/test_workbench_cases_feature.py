"""Step definitions for features/workbench_cases.feature (design note 150 §1 and §6)."""

from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from pytest_bdd import given, scenarios, then, when

from habitat_control.core.workbench import types as t

from .workbench_world import (
    BASELINE,
    EXPERIMENT,
    LOOPS,
    RUN_A,
    RUN_B,
    SEALED_EPISODE,
    SHARED_EPISODE,
    SHARED_JOURNEY,
    TRACED,
    TRACED_RUN,
    UNGRADED_EPISODE,
    WAITING_CASE,
    World,
    world,
)

scenarios("workbench_cases.feature")

# The fixture is the frontend's recorded export, which an app's image does not hold.
pytestmark = pytest.mark.checkout

FILTERS = ("all", "wrong", "not_verified", "to_person")


class Ctx:
    def __init__(self) -> None:
        self.world: World = world()
        self.client: TestClient = self.world.client()
        self.answer: Any = None
        self.page: t.CasesPage | None = None
        self.detail: t.CaseDetail | None = None
        self.picked: t.CaseDetail | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _path(case: str, run: str) -> str:
    return f"/api/cases/{quote(case, safe='')}?run={run}"


def _page(ctx: Ctx, query: str) -> t.CasesPage:
    ctx.answer = ctx.client.get(f"/api/cases?{query}")
    assert ctx.answer.status_code == 200, ctx.answer.text
    ctx.page = t.CasesPage.model_validate(ctx.answer.json())
    return ctx.page


def _detail(ctx: Ctx, case: str, run: str) -> t.CaseDetail:
    ctx.answer = ctx.client.get(_path(case, run))
    assert ctx.answer.status_code == 200, ctx.answer.text
    ctx.detail = t.CaseDetail.model_validate(ctx.answer.json())
    return ctx.detail


def _journey_case(ctx: Ctx, run: str, journey: str) -> t.CaseListRow:
    page = _page(ctx, f"run={run}&limit=500")
    return next(row for row in page.cases if row.case.startswith(f"{journey}#"))


@given("a record in which a run holds an episode on the sealed split")
@given("the recorded experiment and two small runs")
def _record() -> None:
    pass


@when("the cases of that run are listed")
def _list_a(ctx: Ctx) -> None:
    _page(ctx, f"run={RUN_A}")


@then("no row is the sealed episode's and the counts leave it out")
def _no_sealed(ctx: Ctx) -> None:
    assert ctx.page is not None
    # The run holds three episodes: a lone one, a journey's visit and the sealed one.
    assert [row.case for row in ctx.page.cases] != []
    assert SEALED_EPISODE not in {row.case for row in ctx.page.cases}
    assert ctx.page.counts.all == len(ctx.page.cases) == 2
    assert SEALED_EPISODE not in ctx.answer.text


@when("the sealed episode's case is asked of its run")
def _sealed_case(ctx: Ctx) -> None:
    ctx.answer = ctx.client.get(_path(SEALED_EPISODE, RUN_A))
    assert ctx.client.get(f"/api/cases/{SEALED_EPISODE}/trace?run={RUN_A}").status_code == 404


@then("the answer is 404")
def _refused(ctx: Ctx) -> None:
    assert ctx.answer.status_code == 404


@then("no archive and no call was read")
def _nothing_asked(ctx: Ctx) -> None:
    sealed = ctx.world.digests[(RUN_A, SEALED_EPISODE)]
    assert sealed not in ctx.world.asked.archives
    assert (RUN_A, SEALED_EPISODE) not in ctx.world.asked.traces


@when("the cases of a name that is no run are listed")
def _no_run(ctx: Ctx) -> None:
    ctx.answer = ctx.client.get("/api/cases?run=no-such-run")


@when("a case of one run is asked of another run")
def _other_run(ctx: Ctx) -> None:
    row = _journey_case(ctx, TRACED_RUN, "shopping_trip~j5361c007")
    ctx.answer = ctx.client.get(_path(row.case, RUN_A))


@when("a case is asked of a name that is no run")
def _case_no_run(ctx: Ctx) -> None:
    ctx.answer = ctx.client.get(_path(SHARED_EPISODE, "no-such-run"))


@when("the shared journey's case is asked of each small run")
def _shared(ctx: Ctx) -> None:
    ctx.answer = [_journey_case(ctx, run, SHARED_JOURNEY) for run in (RUN_A, RUN_B)]


@then("each answer is that run's own case, with its own outcome and episode")
def _own(ctx: Ctx) -> None:
    first, second = ctx.answer
    assert (first.run, first.outcome) == (RUN_A, "right")
    assert (second.run, second.outcome) == (RUN_B, "wrong")
    for row, run in ((first, RUN_A), (second, RUN_B)):
        detail = _detail(ctx, row.case, run)
        assert [s.episode for s in detail.steps] == [f"{run}-visit"]
        assert detail.row == row
    # The lone episode both runs hold under one id is two cases too.
    assert _detail(ctx, SHARED_EPISODE, RUN_A).row.outcome == "right"
    assert _detail(ctx, SHARED_EPISODE, RUN_B).row.outcome == "wrong"


@then("each run's list holds only its own cases")
def _own_lists(ctx: Ctx) -> None:
    for run in (RUN_A, RUN_B):
        assert {row.run for row in _page(ctx, f"run={run}").cases} == {run}


@when("the experiment's cases are listed")
def _experiment(ctx: Ctx) -> None:
    _page(ctx, f"experiment={EXPERIMENT}&limit=500")


@then("they are the cases of its runs of the processes, newest first")
def _newest_first(ctx: Ctx) -> None:
    assert ctx.page is not None
    rows = ctx.page.cases
    # Three journeys in the baseline condition, three after each of three adoptions, and
    # the three of loop 4's checkpoint.
    assert len(rows) == 15
    assert {row.run for row in rows} == {BASELINE, *LOOPS}
    times = [row.finished_at for row in rows]
    assert all(time is not None for time in times)
    assert times == sorted(times, reverse=True)  # type: ignore[type-var]
    # With no experiment named, the default experiment's cases are the same list.
    assert _page(ctx, "limit=500").cases == rows


@then("a learning loop's practice episodes are none of them")
def _no_practice(ctx: Ctx) -> None:
    assert ctx.page is not None
    assert all(row.process is not None for row in ctx.page.cases)
    assert all(len(row.steps) >= 2 for row in ctx.page.cases)


@then("under each filter the rows are that outcome's and as many as its count")
def _filters(ctx: Ctx) -> None:
    whole = _page(ctx, f"experiment={EXPERIMENT}&limit=500")
    for name in FILTERS:
        page = _page(ctx, f"experiment={EXPERIMENT}&limit=500&filter={name}")
        assert page.counts == whole.counts
        assert len(page.cases) == getattr(whole.counts, name)
        if name != "all":
            assert {row.outcome for row in page.cases} <= {name}
    assert (whole.counts.all, whole.counts.wrong) == (15, 14)
    right = [row for row in whole.cases if row.outcome == "right"]
    assert len(right) == whole.counts.all - whole.counts.wrong
    assert all(step.outcome == "right" for row in right for step in row.steps)


@then("each row names its learning loop and how it was played")
def _played(ctx: Ctx) -> None:
    whole = _page(ctx, f"experiment={EXPERIMENT}&limit=500")
    found = {(row.run, row.loop, row.played_as) for row in whole.cases}
    assert found == {
        (BASELINE, None, "baseline"),
        (LOOPS[0], 1, "new"),
        (LOOPS[1], 2, "new"),
        (LOOPS[2], 3, "new"),
        # Loop 4 adopted nothing: its cases are its checkpoint's, in no arm.
        (LOOPS[3], 4, None),
    }
    assert [row.number for row in whole.cases if row.run == BASELINE] != []
    assert all(
        row.title in ("Shopping trip", "Cancelled trip", "Travel abroad") for row in whole.cases
    )


@when("the cases of the second small run are listed")
def _list_b(ctx: Ctx) -> None:
    _page(ctx, f"run={RUN_B}")


@then(
    "the ungraded episode's case is not verified and the case a person is asked about is "
    "handed to a person"
)
def _outcomes(ctx: Ctx) -> None:
    assert ctx.page is not None
    found = {row.case: row.outcome for row in ctx.page.cases}
    assert found[UNGRADED_EPISODE] == "not_verified"
    assert found[WAITING_CASE] == "to_person"
    assert found[SHARED_EPISODE] == "wrong"


@then("neither is among the wrong ones, and the counts say one of each")
def _one_of_each(ctx: Ctx) -> None:
    assert ctx.page is not None
    counts = ctx.page.counts
    assert (counts.all, counts.wrong, counts.not_verified, counts.to_person) == (4, 2, 1, 1)
    wrong = _page(ctx, f"run={RUN_B}&filter=wrong").cases
    assert {UNGRADED_EPISODE, WAITING_CASE}.isdisjoint({row.case for row in wrong})
    assert [r.case for r in _page(ctx, f"run={RUN_B}&filter=not_verified").cases] == [
        UNGRADED_EPISODE
    ]
    assert [r.case for r in _page(ctx, f"run={RUN_B}&filter=to_person").cases] == [WAITING_CASE]


@when("the experiment's cases are listed four at a time")
def _paged(ctx: Ctx) -> None:
    pages: list[t.CasesPage] = []
    after: str | None = None
    while True:
        query = f"experiment={EXPERIMENT}&limit=4" + (f"&after={after}" if after else "")
        pages.append(_page(ctx, query))
        after = pages[-1].next_after
        if after is None:
            break
    ctx.answer = pages


@then("the pages hold every case once, in the list's order, and the last names no next page")
def _pages(ctx: Ctx) -> None:
    pages: list[t.CasesPage] = ctx.answer
    assert [len(page.cases) for page in pages] == [4, 4, 4, 3]
    whole = _page(ctx, f"experiment={EXPERIMENT}&limit=500")
    assert [row for page in pages for row in page.cases] == list(whole.cases)
    assert pages[-1].next_after is None


@when("the experiment's cases are listed for one agent")
def _for_agent(ctx: Ctx) -> None:
    _page(ctx, f"experiment={EXPERIMENT}&agent=kai&limit=500")


@then("every row has a step of that agent, and the counts are those rows'")
def _agent_rows(ctx: Ctx) -> None:
    assert ctx.page is not None
    # Kai serves the second step of travel abroad: once in each of the five runs.
    assert len(ctx.page.cases) == 5
    assert all(any(s.agent == "kai" for s in row.steps) for row in ctx.page.cases)
    assert ctx.page.counts.all == 5


@when("the shopping trip played after learning loop 3's adoption is asked")
def _picked(ctx: Ctx) -> None:
    row = _journey_case(ctx, TRACED_RUN, "shopping_trip~j5361c007")
    ctx.picked = _detail(ctx, row.case, TRACED_RUN)


def _picked_detail(ctx: Ctx) -> t.CaseDetail:
    assert ctx.picked is not None
    return ctx.picked


@then("its path lists its two steps in order with who did each, what they did and each outcome")
def _path_steps(ctx: Ctx) -> None:
    detail = _picked_detail(ctx)
    assert [(s.step, s.department, s.agent, s.outcome) for s in detail.steps] == [
        (0, "retail", "gus", "right"),
        (1, "airline", "dev", "wrong"),
    ]
    assert detail.steps[1].episode == TRACED
    assert detail.steps[0].did == (
        "Modify the default address of a user and Modify the shipping address of a pending order"
    )
    assert detail.steps[1].did == "Changed nothing"
    assert (detail.row.outcome, detail.row.loop, detail.row.played_as) == ("wrong", 3, "new")


@then(
    "the step that decided the wrong outcome is marked, with the agent's messages and "
    "actions in order"
)
def _decided(ctx: Ctx) -> None:
    detail = _picked_detail(ctx)
    assert [s.decided for s in detail.steps] == [False, True]
    assert detail.decided is not None
    assert detail.decided.step == 1
    lines = detail.decided.lines
    assert [line.kind for line in lines[:5]] == ["sent", "received", "sent", "received", "action"]
    action = lines[4]
    assert action.tool == "get_user_details"
    assert action.title == "Get the details of a user, including their reservations"
    assert action.text == f"{action.title}: kofi_verbeek_3668"
    assert action.arguments == {"user_id": "kofi_verbeek_3668"}
    assert action.undoable is True
    assert not action.failed


@then("why is where the grader located the failure, in the tool's title")
def _why(ctx: Ctx) -> None:
    detail = _picked_detail(ctx)
    assert detail.row.why == "Never made: Book a reservation"
    assert detail.decided is not None
    assert detail.decided.why == detail.row.why


@then("only the step with recorded calls says it is recorded")
def _recorded(ctx: Ctx) -> None:
    assert [s.recorded for s in _picked_detail(ctx).steps] == [False, True]


@then("its other way is the case of the loop's start with the same journey, played the old way")
def _other(ctx: Ctx) -> None:
    detail = _picked_detail(ctx)
    other = detail.other_way
    assert other is not None
    # Loop 3's start cites the run before it, loop 2's.
    assert (other.run, other.played_as, other.outcome) == (LOOPS[1], "old", "wrong")
    assert other.case.split("#")[0] == detail.row.case.split("#")[0]
    assert other.case != detail.row.case


@then("the other way's lines are what was done at the same step of that case")
def _other_lines(ctx: Ctx) -> None:
    detail = _picked_detail(ctx)
    assert detail.other_way is not None
    assert detail.decided is not None
    other = _detail(ctx, detail.other_way.case, detail.other_way.run)
    # The same step index: the airline's, the second of the shopping trip.
    assert other.steps[detail.decided.step].department == "airline"
    assert other.decided is not None
    # The old way was already wrong at the first step; its lines here are the second's.
    assert other.decided.step == 0
    assert detail.other_way.lines != other.decided.lines
    assert detail.other_way.lines
    assert any(line.kind == "action" for line in detail.other_way.lines)


@when("that other case is asked of the run that played it")
def _ask_other(ctx: Ctx) -> None:
    detail = _picked_detail(ctx)
    assert detail.other_way is not None
    _detail(ctx, detail.other_way.case, detail.other_way.run)


@then("its own other way is the case of the loop before it, which it was the new way of")
def _other_of_other(ctx: Ctx) -> None:
    assert ctx.detail is not None
    assert (ctx.detail.row.loop, ctx.detail.row.played_as) == (2, "new")
    assert ctx.detail.other_way is not None
    assert (ctx.detail.other_way.run, ctx.detail.other_way.played_as) == (LOOPS[0], "old")


@when("a case of the loop that adopted nothing is asked")
def _checkpoint(ctx: Ctx) -> None:
    row = next(row for row in _page(ctx, f"run={LOOPS[3]}").cases if row.process)
    _detail(ctx, row.case, LOOPS[3])


@then("it has no other way")
def _no_other(ctx: Ctx) -> None:
    assert ctx.detail is not None
    assert ctx.detail.other_way is None


@when("a case of the baseline condition is asked")
def _baseline_case(ctx: Ctx) -> None:
    row = _journey_case(ctx, BASELINE, "shopping_trip~j5361c007")
    _detail(ctx, row.case, BASELINE)


@then("its other way is the first loop's new way of the same journey")
def _baseline_other(ctx: Ctx) -> None:
    assert ctx.detail is not None
    other = ctx.detail.other_way
    assert other is not None
    assert (other.run, other.played_as, other.outcome) == (LOOPS[0], "new", "right")
    assert other.case.split("#")[0] == ctx.detail.row.case.split("#")[0]
