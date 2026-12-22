"""Step definitions for features/workshop.feature (design note 109 §4, §7, §8). Pure."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.plugin_kinds import Manifest
from habitat_core.weakness import Cluster
from habitat_core.workshop import (
    Bundle,
    BundlePlugin,
    admits,
    never_fired,
    proposal_problems,
    retired,
    second_minibatch,
)

scenarios("workshop.feature")


def cluster(cluster_id: str, behaviour: str, episodes: tuple[str, ...] = ("t1", "t2")) -> Cluster:
    _, _, mechanism = cluster_id.partition("|")
    return Cluster.model_validate(
        {
            "signature": {
                "check": "COMMUNICATE" if behaviour == "other" else "DB",
                "behaviour": behaviour,
                "mechanism": mechanism or "cancel_pending_order",
            },
            "episodes": list(episodes),
            "tasks": [f"retail/{e}" for e in episodes],
        }
    )


def plugin(
    kind: str, cited: str | None, episodes: tuple[str, ...] = ("t1",), body: str = ""
) -> BundlePlugin:
    return BundlePlugin(
        source=f"def on_call(event, state):\n    return None\n{body}",
        manifest=Manifest.model_validate(
            {
                "kind": kind,
                **({"cluster": {"id": cited, "episodes": list(episodes)}} if cited else {}),
            }
        ),
    )


class Ctx:
    def __init__(self) -> None:
        self.clusters: list[Cluster] = []
        self.names: dict[str, str] = {}
        self.parent = Bundle()
        self.approved: frozenset[str] = frozenset()
        self.problems: tuple[str, ...] = ()
        self.admitted: bool | None = None
        self.bundle = Bundle()
        self.fired: dict[str, int] = {}
        self.frozen = Bundle()
        self.retired: tuple[str, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def propose(ctx: Ctx, child: Bundle) -> None:
    ctx.problems = proposal_problems(ctx.parent, child, ctx.clusters, ctx.approved)


@given(
    parsers.parse(
        'a round whose harness-code cluster is "{code}" and whose context cluster is "{context}"'
    )
)
def two_clusters(ctx: Ctx, code: str, context: str) -> None:
    ctx.clusters = [cluster("x", "write_without_lookup"), cluster("y", "other")]
    ctx.names = {code: ctx.clusters[0].id, context: ctx.clusters[1].id}


@when(parsers.parse('a proposal\'s manifest cites "{name}"'))
def cites(ctx: Ctx, name: str) -> None:
    propose(ctx, Bundle(plugins={"guard": plugin("prerequisite_guard", ctx.names[name])}))


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    text = "; ".join(ctx.problems)
    assert ctx.problems, "no problem found"
    assert ctx.names.get(name, name) in text, text


@given(
    parsers.parse(
        'a round whose harness-code cluster "{name}" holds the episodes "{first}" and "{second}"'
    )
)
def cluster_episodes(ctx: Ctx, name: str, first: str, second: str) -> None:
    ctx.clusters = [cluster("x", "write_without_lookup", (first, second))]
    ctx.names = {name: ctx.clusters[0].id}


@when(
    parsers.parse(
        'a proposal\'s manifest cites "{name}" with the episodes "{first}" and "{second}"'
    )
)
def cites_episodes(ctx: Ctx, name: str, first: str, second: str) -> None:
    propose(
        ctx,
        Bundle(plugins={"guard": plugin("prerequisite_guard", ctx.names[name], (first, second))}),
    )


@given(parsers.parse('a parent bundle with the plugins "{first}" and "{second}"'))
def parent_two(ctx: Ctx, first: str, second: str) -> None:
    ctx.clusters = [cluster("x", "write_without_lookup")]
    ctx.parent = Bundle(
        plugins={n: plugin("prerequisite_guard", ctx.clusters[0].id) for n in (first, second)}
    )


@when(parsers.parse('a proposal changes "{first}" and "{second}"'))
def changes_two(ctx: Ctx, first: str, second: str) -> None:
    changed = plugin("prerequisite_guard", ctx.clusters[0].id, body="\nVERSION = 2\n")
    propose(ctx, Bundle(plugins={first: changed, second: changed}))


@given(parsers.parse('a parent bundle whose plugin "{name}" a person approved'))
def approved(ctx: Ctx, name: str) -> None:
    ctx.clusters = [cluster("x", "tool_error_unrecovered")]
    ctx.parent = Bundle(plugins={name: plugin("argument_repair", ctx.clusters[0].id)})
    ctx.approved = frozenset({name})


@when(parsers.parse('a proposal rewrites "{name}"'))
def rewrites(ctx: Ctx, name: str) -> None:
    propose(
        ctx,
        Bundle(plugins={name: plugin("argument_repair", ctx.clusters[0].id, body="\nV = 2\n")}),
    )


@given(parsers.parse('a round whose harness-code cluster "{name}" is a write_without_lookup'))
def write_cluster(ctx: Ctx, name: str) -> None:
    ctx.clusters = [cluster("x", "write_without_lookup")]
    ctx.names = {name: ctx.clusters[0].id}


@when(parsers.parse('a proposal for "{name}" is of the kind "{kind}"'))
def wrong_kind(ctx: Ctx, name: str, kind: str) -> None:
    propose(ctx, Bundle(plugins={"shaper": plugin(kind, ctx.names[name])}))


# --- Admission on a second minibatch --------------------------------------------------------


@given("a child that tied its parent on the reflected minibatch")
@given("a child that beat its parent on the reflected minibatch")
def reflected(ctx: Ctx) -> None:
    """The reflected minibatch decided GEPA's own acceptance; admission is the second's."""


@when(parsers.parse("it scores {child:d} against its parent's {parent:d} on the second minibatch"))
def second_loses(ctx: Ctx, child: int, parent: int) -> None:
    ctx.admitted = admits([1.0] * parent, [1.0] * child, 1.0, 1.0, 0.1)


@when(
    parsers.parse(
        "it scores {child:d} against its parent's {parent:d} on the second minibatch at no "
        "more cost"
    )
)
def second_holds(ctx: Ctx, child: int, parent: int) -> None:
    ctx.admitted = admits([1.0] * parent, [1.0] * child, 1.0, 1.0, 0.1)


@then("it is not admitted")
def not_admitted(ctx: Ctx) -> None:
    assert ctx.admitted is False


@then("it is admitted")
def is_admitted(ctx: Ctx) -> None:
    assert ctx.admitted is True


@then("the second minibatch shares no task with the first or with the cluster's episodes")
def disjoint(ctx: Ctx) -> None:
    train = [f"retail/{n}" for n in range(20)]
    first = ["retail/1", "retail/2"]
    excluded = ["retail/3", "retail/4"]
    found = second_minibatch(train, first, excluded, 2, seed=0)
    assert len(found) == 2
    assert not set(found) & set(first)
    assert not set(found) & set(excluded)
    assert found == second_minibatch(train, first, excluded, 2, seed=0)


# --- Anti-bloat -----------------------------------------------------------------------------------


@given(parsers.parse('a best bundle with the plugins "{first}" and "{second}"'))
def best_bundle(ctx: Ctx, first: str, second: str) -> None:
    ctx.bundle = Bundle(
        plugins={first: plugin("composite_tool", None), second: plugin("prerequisite_guard", None)}
    )


@given(parsers.parse('selection episodes in which only "{name}" changed anything'))
def fired(ctx: Ctx, name: str) -> None:
    ctx.fired = {name: 3}


@when("the frozen candidate is built")
def frozen(ctx: Ctx) -> None:
    ctx.retired = never_fired(ctx.bundle, ctx.fired)
    ctx.frozen = retired(ctx.bundle, ctx.retired)


@then(parsers.parse('it holds "{name}" only'))
def holds_only(ctx: Ctx, name: str) -> None:
    assert list(ctx.frozen.plugins) == [name]


@then(parsers.parse('the retirement of "{name}" is recorded'))
def retirement(ctx: Ctx, name: str) -> None:
    assert ctx.retired == (name,)
