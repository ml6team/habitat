"""Step definitions for features/parallel_episodes_in_the_folds.feature (design note 085)."""

from collections import Counter
from collections.abc import Sequence

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import given as hypothesis_given
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import (
    CaseHandedOff,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    Log,
    Payload,
    PersonRequested,
    RequestWithdrawn,
    TaskQueued,
)
from habitat_core.floor_types import UsageTotals
from habitat_core.people import due_requests
from habitat_core.scorecard import ScorecardView, scorecard
from habitat_core.simulated import sealed_subjects
from habitat_core.state import check
from tests import layer_logs as lg
from tests import people_logs as pl

scenarios("parallel_episodes_in_the_folds.feature")

Split = str
# One episode's events in order: its start, its grade, its completion.
EVENTS = ("start", "grade", "complete")


class Episode:
    """An episode to write into a log: its id (or none), task, split, outcome and tokens."""

    def __init__(
        self,
        episode_id: str | None,
        *,
        task: str = "4",
        agent: str = "ava",
        split: Split = "validation",
        passed: bool = False,
        handed_off: bool = True,
        tokens: int | None = None,
        case: str | None = None,
    ) -> None:
        self.episode_id = episode_id
        self.task = task
        self.agent = agent
        self.split = split
        self.passed = passed
        self.handed_off = handed_off
        self.tokens = tokens
        self.case = case

    def payload(self, event: str, graded_as: str) -> Payload:
        agent, task = self.agent, self.task
        match event:
            case "start":
                return EpisodeStarted(
                    agent=agent, department="retail", task_id=task,
                    split=self.split,  # type: ignore[arg-type]
                    seed=0, episode_id=self.episode_id, case=self.case,
                )  # fmt: skip
            case "grade":
                return EpisodeGraded(
                    agent=agent, department="retail", task_id=task, episode_id=graded_as,
                    outcome="pass" if self.passed else "fail", basis=("DB",), checks=(),
                    reported=(), termination="customer_transfer", governed=True,
                    trajectory=pl.trace(graded_as), case=self.case,
                )  # fmt: skip
            case "handoff":
                return CaseHandedOff(
                    agent=agent, department="retail", task_id=task, case=self.case,
                    episode_id=self.episode_id,
                )  # fmt: skip
            case _:
                usage = (
                    UsageTotals(calls=1, input_tokens=self.tokens, output_tokens=0)
                    if self.tokens is not None
                    else None
                )
                return EpisodeCompleted(
                    agent=agent, department="retail", task_id=task, passed=self.passed,
                    reward_basis=("DB",),
                    handed_off=self.handed_off if self.case is None else None,
                    episode_id=self.episode_id, case=self.case, usage=usage,
                )  # fmt: skip


def write(episodes: Sequence[Episode], order: Sequence[tuple[int, str]]) -> Log:
    """A run's log with each episode's task queued, then its events in `order`: (episode's
    index, event). A start without an id is graded under an id of its own."""
    log = lg.started()
    for episode in episodes:
        log = lg.add(log, TaskQueued(department="retail", task_id=episode.task, case=episode.case))
    for index, event in order:
        episode = episodes[index]
        graded_as = episode.episode_id or f"anon-{index}"
        actor = lg.GRADER if event == "grade" else lg.SYSTEM
        log = lg.add(log, episode.payload(event, graded_as), actor)
    return log


def interleaving(n: int, positions: Sequence[int]) -> list[tuple[int, str]]:
    """The interleaving of n episodes' start, grade and completion that `positions` (a
    permutation of each index three times) gives: the k-th time an index appears is its k-th
    event, so each episode's events stay in order."""
    seen: Counter[int] = Counter()
    order: list[tuple[int, str]] = []
    for index in positions:
        order.append((index, EVENTS[seen[index]]))
        seen[index] += 1
    assert len(order) == 3 * n
    return order


PARALLEL = st.integers(min_value=2, max_value=4).flatmap(
    lambda n: st.tuples(st.just(n), st.permutations([i for i in range(n) for _ in range(3)]))
)
LETTERS = {"a": 0, "b": 1, "sealed": 0, "open": 1}


def parsed(text: str) -> list[tuple[int, str]]:
    """'start a, grade b, complete a' as (index, event) pairs."""
    words = [w.strip().split() for w in text.split(",")]
    return [(LETTERS[who], event) for event, who in words]


def requests_by_subject(payloads: Sequence[PersonRequested | RequestWithdrawn]) -> Counter[str]:
    return Counter(p.subject.id for p in payloads if isinstance(p, PersonRequested))


class Ctx:
    def __init__(self) -> None:
        self.episodes: list[Episode] = []
        self.log: Log = ()
        self.due: tuple[PersonRequested | RequestWithdrawn, ...] = ()
        self.sealed: frozenset[str] = frozenset()
        self.view: ScorecardView | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- Given -----------------------------------------------------------------------------------


@given(
    parsers.parse(
        'two episodes of task "{task}" by "{agent}", started as "{a}" and "{b}" and both handed off'
    )
)
def two_handed_off(ctx: Ctx, task: str, agent: str, a: str, b: str) -> None:
    ctx.episodes = [Episode(a, task=task, agent=agent), Episode(b, task=task, agent=agent)]


@given(parsers.parse("their events interleaved as: {order}"))
def interleaved(ctx: Ctx, order: str) -> None:
    ctx.log = write(ctx.episodes, parsed(order))
    assert check(ctx.log) == (), check(ctx.log)


@given(
    "any number of parallel handed-off episodes of one task, their events in any interleaving",
    target_fixture="property",
)
def any_parallel() -> str:
    return "parallel"


@given(
    parsers.parse(
        'an episode of task "{task}" by "{agent}" started as "{episode}" on the {split} split'
    )
)
def one_on_split(ctx: Ctx, task: str, agent: str, episode: str, split: str) -> None:
    ctx.episodes.append(
        Episode(episode, task=task, agent=agent, split="test" if split == "sealed" else split)
    )


@given(
    parsers.parse(
        'two episodes of task "{task}" by "{agent}", started as "{a}" and "{b}", "{a2}" passed '
        'with {ta:d} tokens and "{b2}" failed with {tb:d} tokens'
    )
)
def passed_and_failed(
    ctx: Ctx, task: str, agent: str, a: str, b: str, a2: str, b2: str, ta: int, tb: int
) -> None:
    assert (a, b) == (a2, b2)
    ctx.episodes = [
        Episode(a, task=task, agent=agent, passed=True, handed_off=False, tokens=ta),
        Episode(b, task=task, agent=agent, passed=False, handed_off=False, tokens=tb),
    ]


@given(
    parsers.parse(
        'a floor day where "{agent}" handed off case "{first}" while her case "{second}" of the '
        'same task was open, and handed off "{second2}" too'
    )
)
def floor_cases(ctx: Ctx, agent: str, first: str, second: str, second2: str) -> None:
    assert second == second2
    one = Episode(None, task="7", agent=agent, split="free_play", case=first)
    two = Episode(None, task="7", agent=agent, split="free_play", case=second)
    log = lg.started()
    for episode in (one, two):
        log = lg.add(log, TaskQueued(department="retail", task_id="7", case=episode.case))
    for episode, event in (
        (one, "start"), (two, "start"), (one, "handoff"), (one, "complete"),
        (two, "handoff"), (two, "complete"),
    ):  # fmt: skip
        log = lg.add(log, episode.payload(event, "unused"))
    assert check(log) == (), check(log)
    ctx.log = log


@given(
    parsers.parse(
        'two episodes of task "{task}" by "{agent}" whose starts name no id, one after the other, '
        "the first handed off"
    )
)
def sequential_without_ids(ctx: Ctx, task: str, agent: str) -> None:
    ctx.episodes = [
        Episode(None, task=task, agent=agent, handed_off=True),
        Episode(None, task=task, agent=agent, handed_off=False),
    ]
    order = [(0, e) for e in EVENTS] + [(1, e) for e in EVENTS]
    ctx.log = write(ctx.episodes, order)
    assert check(ctx.log) == (), check(ctx.log)


# --- When ------------------------------------------------------------------------------------


@when("the due requests are folded")
def fold_due(ctx: Ctx) -> None:
    ctx.due = due_requests(ctx.log, pl.LAB)


@when("the sealed subjects are folded")
def fold_sealed(ctx: Ctx) -> None:
    ctx.sealed = sealed_subjects(ctx.log)


@when("the scorecard is folded")
def fold_scorecard(ctx: Ctx) -> None:
    ctx.view = scorecard(ctx.log)


@when("what is due is appended and the due requests are folded again")
def append_and_fold_again() -> None:
    """The property below runs both steps over its own examples."""


# --- Then ------------------------------------------------------------------------------------


@then(parsers.parse('exactly one handoff request is due on each of "{a}" and "{b}"'))
def one_each(ctx: Ctx, a: str, b: str) -> None:
    found = requests_by_subject(ctx.due)
    assert found == Counter({a: 1, b: 1}), found


@then("each episode has exactly one handoff request, naming its own id")
def property_one_each() -> None:
    @settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @hypothesis_given(PARALLEL)
    def law(example: tuple[int, list[int]]) -> None:
        n, positions = example
        episodes = [Episode(f"ep-{i}") for i in range(n)]
        log = write(episodes, interleaving(n, positions))
        assert check(log) == (), check(log)
        due = due_requests(log, pl.LAB)
        assert requests_by_subject(due) == Counter({f"ep-{i}": 1 for i in range(n)})
        assert all(isinstance(p, PersonRequested) and p.reason == "handoff" for p in due), due

    law()


@then(parsers.parse('"{episode}" is sealed'))
def is_sealed(ctx: Ctx, episode: str) -> None:
    assert episode in ctx.sealed, ctx.sealed


@then(parsers.parse('"{episode}" is not sealed'))
def is_not_sealed(ctx: Ctx, episode: str) -> None:
    assert episode not in ctx.sealed, ctx.sealed


@then(parsers.parse('the agent "{agent}" has {episodes:d} episodes and {resolved:d} resolved'))
def agent_counts(ctx: Ctx, agent: str, episodes: int, resolved: int) -> None:
    assert ctx.view is not None
    card = next(c for c in ctx.view.agents if c.id == agent)
    assert (card.episodes, card.passes) == (episodes, resolved), (card.episodes, card.passes)


@then(parsers.parse("its tokens per resolved task are {tokens:d}"))
def per_resolved(ctx: Ctx, tokens: int) -> None:
    assert ctx.view is not None
    card = next(c for c in ctx.view.agents if c.id == "ava")
    assert card.tokens.per_resolved == tokens, card.tokens


@then(parsers.parse('exactly one handoff request is due on each of the cases "{a}" and "{b}"'))
def one_each_case(ctx: Ctx, a: str, b: str) -> None:
    found = requests_by_subject(ctx.due)
    assert found == Counter({a: 1, b: 1}), found
    assert all(isinstance(p, PersonRequested) and p.subject.kind == "case" for p in ctx.due), (
        ctx.due
    )


@then("exactly one handoff request is due, on the first episode")
def one_on_first(ctx: Ctx) -> None:
    found = requests_by_subject(ctx.due)
    handoffs = [p for p in ctx.due if isinstance(p, PersonRequested) and p.reason == "handoff"]
    assert [p.subject.id for p in handoffs] == ["anon-0"], found


@then("nothing more is due")
def property_nothing_more() -> None:
    @settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @hypothesis_given(PARALLEL)
    def law(example: tuple[int, list[int]]) -> None:
        n, positions = example
        log = write([Episode(f"ep-{i}") for i in range(n)], interleaving(n, positions))
        log = pl.raise_due(log)  # appends what is due and checks the log clean
        assert due_requests(log, pl.LAB) == ()

    law()


@then("the log checks clean")
def checks_clean() -> None:
    """Checked inside the property (`pl.raise_due` asserts the check after appending)."""
