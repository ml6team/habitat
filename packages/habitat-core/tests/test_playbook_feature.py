"""Step definitions for features/playbook.feature (design note 107 §4, §6). Pure."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.context import PlaybookItem, item_version
from habitat_core.playbook import (
    AddItem,
    DeleteItem,
    Delta,
    ItemCount,
    Merged,
    PairedOutcome,
    ReviewSeed,
    UpdateItem,
    merge,
    paired_counts,
    parse_deltas,
    seed_items,
)
from tests.context_samples import item

scenarios("playbook.feature")

RETAIL = frozenset({"retail"})


class Ctx:
    def __init__(self) -> None:
        self.playbook: list[PlaybookItem] = []
        self.evidence: set[str] = set()
        self.departments = RETAIL
        self.merged: Merged | None = None
        self.parent: list[PlaybookItem] = []
        self.child: list[PlaybookItem] = []
        self.outcomes: list[PairedOutcome] = []
        self.counts: tuple[ItemCount, ...] = ()
        self.reviews: list[ReviewSeed] = []
        self.train: set[str] = set()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _merge(ctx: Ctx, deltas: tuple[Delta, ...], counts: tuple[ItemCount, ...] = ()) -> None:
    ctx.merged = merge(
        tuple(ctx.playbook),
        deltas,
        evidence=frozenset(ctx.evidence),
        departments=ctx.departments,
        counts=counts,
    )


def _merged(ctx: Ctx) -> Merged:
    assert ctx.merged is not None
    return ctx.merged


def _find(ctx: Ctx, item_id: str) -> PlaybookItem | None:
    return next((i for i in _merged(ctx).playbook if i.id == item_id), None)


def _add(text: str, *episodes: str, department: str = "retail") -> AddItem:
    return AddItem.model_validate(
        {
            "op": "add",
            "type": "pitfall",
            "scope": {"department": department},
            "text": text,
            "episodes": list(episodes),
        }
    )


@given(parsers.parse('a playbook with the reflection item "{item_id}"'))
def reflection_item(ctx: Ctx, item_id: str) -> None:
    ctx.playbook.append(item(item_id))


@given(parsers.parse('a playbook with the person\'s item "{item_id}"'))
def person_item(ctx: Ctx, item_id: str) -> None:
    ctx.playbook.append(item(item_id, source="person"))


@given(parsers.parse('the curator saw the train episodes "{first}" and "{second}"'))
def saw_two(ctx: Ctx, first: str, second: str) -> None:
    ctx.evidence |= {first, second}


@given(parsers.parse('the curator saw the train episode "{episode}"'))
def saw_one(ctx: Ctx, episode: str) -> None:
    ctx.evidence.add(episode)


@when(
    parsers.parse(
        'the deltas add an item citing "{a}" and "{b}" and another citing only "{c}" are merged'
    )
)
def merge_citations(ctx: Ctx, a: str, b: str, c: str) -> None:
    _merge(ctx, (_add("Check the order status first.", a, b), _add("Offer a refund.", c)))


@then(parsers.parse('the playbook gains one item, citing "{episode}"'))
def gains_one(ctx: Ctx, episode: str) -> None:
    added = [i for i in _merged(ctx).playbook if i.id not in {p.id for p in ctx.playbook}]
    assert len(added) == 1
    assert added[0].episodes == (episode,)
    assert added[0].source == "reflection"


@then(
    parsers.parse('the merge reports the add citing only "{episode}" as dropped for its citations')
)
def dropped_citations(ctx: Ctx, episode: str) -> None:
    assert any("citation" in line for line in _merged(ctx).dropped), _merged(ctx).dropped


@when(parsers.parse('the deltas update "{a}" citing "{e}" and delete "{b}" are merged'))
def merge_person(ctx: Ctx, a: str, e: str, b: str) -> None:
    _merge(
        ctx,
        (
            UpdateItem(op="update", id=a, text="A rewritten text.", episodes=(e,)),
            DeleteItem(op="delete", id=b, reason="not useful"),
        ),
    )


@then(parsers.parse('"{item_id}" is unchanged'))
def unchanged(ctx: Ctx, item_id: str) -> None:
    before = next(i for i in ctx.playbook if i.id == item_id)
    assert _find(ctx, item_id) == before


@then(parsers.parse('the merge reports both as dropped because "{item_id}" is a person\'s'))
def dropped_person(ctx: Ctx, item_id: str) -> None:
    lines = [line for line in _merged(ctx).dropped if "person" in line and item_id in line]
    assert len(lines) == 2, _merged(ctx).dropped


@when(parsers.parse('the delta update "{item_id}" citing "{episode}" is merged'))
def merge_unknown(ctx: Ctx, item_id: str, episode: str) -> None:
    _merge(ctx, (UpdateItem(op="update", id=item_id, text="New text.", episodes=(episode,)),))


@then("the playbook is unchanged")
def playbook_unchanged(ctx: Ctx) -> None:
    assert _merged(ctx).playbook == tuple(ctx.playbook)


@then("the merge reports it as dropped for an unknown id")
def dropped_unknown(ctx: Ctx) -> None:
    assert any("unknown" in line for line in _merged(ctx).dropped), _merged(ctx).dropped


@given(parsers.parse('an empty playbook for an agent of the department "{department}"'))
def empty(ctx: Ctx, department: str) -> None:
    ctx.departments = frozenset({department})


@when(parsers.parse('the delta add an item scoped to "{department}" citing "{episode}" is merged'))
def merge_scope(ctx: Ctx, department: str, episode: str) -> None:
    _merge(ctx, (_add("Offer a seat upgrade.", episode, department=department),))


@when(parsers.parse('the curator\'s answer "{answer}" is parsed and merged'))
def parse_and_merge(ctx: Ctx, answer: str) -> None:
    parsed = parse_deltas(answer)
    assert parsed.deltas == ()
    assert parsed.problems
    _merge(ctx, parsed.deltas)


@given(
    parsers.parse(
        'a playbook with the reflection item "{item_id}" counted {helpful:d} helpful and '
        "{harmful:d} harmful"
    )
)
def counted_reflection(ctx: Ctx, item_id: str, helpful: int, harmful: int) -> None:
    ctx.playbook.append(item(item_id, helpful=helpful, harmful=harmful))


@given(
    parsers.parse(
        'the person\'s item "{item_id}" counted {helpful:d} helpful and {harmful:d} harmful'
    )
)
def counted_person(ctx: Ctx, item_id: str, helpful: int, harmful: int) -> None:
    ctx.playbook.append(
        item(
            item_id, text="Ask before refunding.", source="person", helpful=helpful, harmful=harmful
        )
    )


@when(
    parsers.parse(
        '{helpful:d} helpful counts for "{item_id}" at its current text are merged with no deltas'
    )
)
def merge_counts(ctx: Ctx, helpful: int, item_id: str) -> None:
    found = next(i for i in ctx.playbook if i.id == item_id)
    _merge(ctx, (), (ItemCount(item=item_id, version=item_version(found), helpful=helpful),))


@then(parsers.parse('"{item_id}" is counted {helpful:d} helpful and {harmful:d} harmful'))
def is_counted(ctx: Ctx, item_id: str, helpful: int, harmful: int) -> None:
    found = _find(ctx, item_id)
    assert found is not None
    assert (found.helpful, found.harmful) == (helpful, harmful)


@then(parsers.parse('a count for an earlier text of "{item_id}" changes nothing'))
def earlier_text(ctx: Ctx, item_id: str) -> None:
    before = _merged(ctx).playbook
    again = merge(
        before,
        (),
        evidence=frozenset(),
        departments=ctx.departments,
        counts=(ItemCount(item=item_id, version="0" * 16, helpful=5),),
    )
    assert again.playbook == before


@when("the playbook is merged with no deltas")
def merge_nothing(ctx: Ctx) -> None:
    _merge(ctx, ())


@then(parsers.parse('"{item_id}" is pruned'))
def pruned(ctx: Ctx, item_id: str) -> None:
    assert _find(ctx, item_id) is None
    assert any(item_id in line for line in _merged(ctx).pruned)


@then(parsers.parse('"{item_id}" is kept and flagged for a person'))
def flagged(ctx: Ctx, item_id: str) -> None:
    assert _find(ctx, item_id) is not None
    assert any(item_id in line for line in _merged(ctx).flagged)


@given(parsers.parse('a playbook with the reflection item "{item_id}" saying "{text}"'))
def saying(ctx: Ctx, item_id: str, text: str) -> None:
    ctx.playbook.append(item(item_id, text=text))


@when(
    parsers.parse(
        'the delta add "{text}" in the same scope citing "{episode}" is merged',
    )
)
def merge_similar(ctx: Ctx, text: str, episode: str) -> None:
    _merge(ctx, (_add(text, episode),))


@then("the playbook still holds one item")
def still_one(ctx: Ctx) -> None:
    assert len(_merged(ctx).playbook) == 1


@then(parsers.parse('"{item_id}" cites "{episode}" too'))
def cites_too(ctx: Ctx, item_id: str, episode: str) -> None:
    found = _find(ctx, item_id)
    assert found is not None
    assert episode in found.episodes
    assert len(found.episodes) == 2


@when(parsers.parse('the delta update "{item_id}" with a new text citing "{episode}" is merged'))
def merge_update(ctx: Ctx, item_id: str, episode: str) -> None:
    _merge(ctx, (UpdateItem(op="update", id=item_id, text="A sharper text.", episodes=(episode,)),))


@then(
    parsers.parse(
        '"{item_id}" has the new text and is counted {helpful:d} helpful and {harmful:d} harmful'
    )
)
def new_text(ctx: Ctx, item_id: str, helpful: int, harmful: int) -> None:
    found = _find(ctx, item_id)
    assert found is not None
    assert found.text == "A sharper text."
    assert (found.helpful, found.harmful) == (helpful, harmful)


@given(parsers.parse("a playbook with {count:d} reflection items"))
def full(ctx: Ctx, count: int) -> None:
    ctx.playbook = [
        item(f"p{i}", text=f"Item number {i} about topic {i * 7}.") for i in range(1, count + 1)
    ]


@when(parsers.parse('the delta add a new item citing "{episode}" is merged'))
def merge_one_more(ctx: Ctx, episode: str) -> None:
    _merge(ctx, (_add("Something entirely different to remember.", episode),))


@then(parsers.parse("the playbook holds {count:d} items"))
def holds(ctx: Ctx, count: int) -> None:
    assert len(_merged(ctx).playbook) == count


@then("the item with the lowest net count and the oldest id left")
def oldest_left(ctx: Ctx) -> None:
    assert _find(ctx, "p1") is None
    assert _find(ctx, "p2") is not None


# --- Paired counts ---------------------------------------------------------------------------


@given(parsers.parse('a parent without the item "{item_id}" and a child with it'))
def child_adds(ctx: Ctx, item_id: str) -> None:
    ctx.parent = []
    ctx.child = [item(item_id)]


@given(parsers.parse('a parent with the item "{item_id}" and a child without it'))
def child_deletes(ctx: Ctx, item_id: str) -> None:
    ctx.parent = [item(item_id)]
    ctx.child = []


@given(
    parsers.parse(
        'on task {task:d} the parent failed, the child passed, and "{item_id}" was delivered '
        "to the {side}"
    )
)
def outcome_delivered(ctx: Ctx, task: int, item_id: str, side: str) -> None:
    ctx.outcomes.append(
        PairedOutcome(
            task=str(task),
            parent_passed=False,
            child_passed=True,
            parent_delivered=(item_id,) if side == "parent" else (),
            child_delivered=(item_id,) if side == "child" else (),
        )
    )


@when("their paired counts are taken")
def take_counts(ctx: Ctx) -> None:
    ctx.counts = paired_counts(tuple(ctx.parent), tuple(ctx.child), tuple(ctx.outcomes))


@then(parsers.parse('"{item_id}" at the {side}\'s text gains {n:d} {kind}'))
def gains(ctx: Ctx, item_id: str, side: str, n: int, kind: str) -> None:
    source = ctx.child if side == "child" else ctx.parent
    found = next(i for i in source if i.id == item_id)
    assert ctx.counts == (
        ItemCount(
            item=item_id,
            version=item_version(found),
            helpful=n if kind == "helpful" else 0,
            harmful=n if kind == "harmful" else 0,
        ),
    )


@given(parsers.parse('a parent and a child that both hold the item "{item_id}" unchanged'))
def both_hold(ctx: Ctx, item_id: str) -> None:
    ctx.parent = [item(item_id)]
    ctx.child = [item(item_id)]


@given(parsers.parse('the child adds "{item_id}", which was not delivered on task {task:d}'))
def child_adds_undelivered(ctx: Ctx, item_id: str, task: int) -> None:
    ctx.child.append(item(item_id, text="A new strategy."))


@given(parsers.parse("on task {task:d} the parent failed and the child passed"))
def parent_failed(ctx: Ctx, task: int) -> None:
    ctx.outcomes.append(
        PairedOutcome(
            task=str(task),
            parent_passed=False,
            child_passed=True,
            parent_delivered=("p1",),
            child_delivered=("p1",),
        )
    )


@given(parsers.parse('on task {task:d} both passed with "{item_id}" delivered to the child'))
def both_passed(ctx: Ctx, task: int, item_id: str) -> None:
    ctx.outcomes.append(
        PairedOutcome(
            task=str(task),
            parent_passed=True,
            child_passed=True,
            parent_delivered=("p1",),
            child_delivered=("p1", item_id),
        )
    )


@then("no item gains a count")
def no_counts(ctx: Ctx) -> None:
    assert ctx.counts == ()


# --- Seeding from people ------------------------------------------------------------------------


def _review(note: str, episode: str, by: str, split: str) -> ReviewSeed:
    return ReviewSeed(
        episode=episode, department="retail", split=split, by=by, verdict="rework", note=note
    )


@given(parsers.parse('a human\'s review "{note}" of the train episode "{episode}"'))
def human_train(ctx: Ctx, note: str, episode: str) -> None:
    ctx.reviews.append(_review(note, episode, "human", "train"))


@given(parsers.parse('a simulated person\'s review "{note}" of the train episode "{episode}"'))
def simulated_train(ctx: Ctx, note: str, episode: str) -> None:
    ctx.reviews.append(_review(note, episode, "simulated_person", "train"))


@given(parsers.parse('a human\'s review "{note}" of the validation episode "{episode}"'))
def human_validation(ctx: Ctx, note: str, episode: str) -> None:
    ctx.reviews.append(_review(note, episode, "human", "validation"))


@when("a person seeds the playbook from the reviews")
def seed(ctx: Ctx) -> None:
    ctx.merged = seed_items((), tuple(ctx.reviews))


@then(parsers.parse('the playbook gains one item "{text}"'))
def seeded_one(ctx: Ctx, text: str) -> None:
    assert [i.text for i in _merged(ctx).playbook] == [text]


@then(parsers.parse('it has the source "{source}" and cites "{episode}"'))
def seeded_source(ctx: Ctx, source: str, episode: str) -> None:
    found = _merged(ctx).playbook[0]
    assert found.source == source
    assert found.episodes == (episode,)
