"""The workshop's rules (design note 109 §1, §4, §7, §8). Pure.

A bundle is a harness profile's plugins: name to source and manifest. A proposal changes one
plugin, for one cluster routed to harness code, with a manifest that cites it; a child is
admitted only when it holds on a second, disjoint train minibatch; a plugin that never fired in
the best's selection episodes is retired from the frozen candidate.
"""

import json
import random
from collections.abc import Mapping, Sequence
from typing import cast

from pydantic import Field, ValidationError

from .canonical import canonical_json
from .domain import Value
from .plugin_kinds import Manifest
from .weakness import Cluster, allowed_kinds, route


class BundlePlugin(Value):
    source: str
    manifest: Manifest


class Bundle(Value):
    plugins: dict[str, BundlePlugin] = Field(default_factory=dict[str, BundlePlugin])


def bundle_text(bundle: Bundle) -> str:
    """A bundle as the round's `bundle` component: canonical JSON of its plugins."""
    return canonical_json(bundle.model_dump(mode="json")["plugins"])


def parse_bundle(text: str) -> Bundle | str:
    try:
        found: object = json.loads(text)
    except json.JSONDecodeError as error:
        return f"not JSON: {error.msg}"
    try:
        return Bundle.model_validate({"plugins": cast("dict[str, object]", found)})
    except ValidationError as error:
        return f"not a bundle: {error.errors()[0]['msg']}"


def changed(parent: Bundle, child: Bundle) -> tuple[str, ...]:
    """The plugins a child adds, removes or changes, by name."""
    names = sorted(set(parent.plugins) | set(child.plugins))
    return tuple(n for n in names if parent.plugins.get(n) != child.plugins.get(n))


def proposal_problems(
    parent: Bundle,
    child: Bundle,
    clusters: Sequence[Cluster],
    approved: frozenset[str] = frozenset(),
) -> tuple[str, ...]:
    """B109.1: why a bundle proposal may not be tested; empty when it may."""
    names = changed(parent, child)
    if len(names) > 1:
        return (f"a proposal changes one plugin, not {len(names)} ({', '.join(names)})",)
    if not names:
        return ()
    name = names[0]
    if name in approved:
        return (f"{name} is a plugin a person approved; only a person changes it",)
    plugin = child.plugins.get(name)
    if plugin is None:
        return ()
    cited = plugin.manifest.cluster
    if cited is None:
        return (f"{name}'s manifest cites no cluster",)
    by_id = {c.id: c for c in clusters if route(c) == "harness_code"}
    cluster = by_id.get(cited.id)
    if cluster is None:
        return (f"{name} cites {cited.id}, not a cluster this round routed to harness code",)
    outside = [e for e in cited.episodes if e not in cluster.episodes]
    kinds = allowed_kinds(cluster)
    allowed = ", ".join(sorted(kinds))
    return (
        *(f"{name} cites {e}, an episode outside its cluster {cluster.id}" for e in outside),
        *(
            (f"{plugin.manifest.kind} is not a kind its cluster's surface allows ({allowed})",)
            if plugin.manifest.kind not in kinds
            else ()
        ),
    )


def admits(
    parent_scores: Sequence[float],
    child_scores: Sequence[float],
    parent_cost: float | None,
    child_cost: float | None,
    tie_saving: float | None,
) -> bool:
    """B109.7: on the second minibatch, the child's summed score at least its parent's, and its
    cost no more than the parent's plus the tie saving's share (none: no more than the
    parent's); costs unknown on either side do not decide."""
    if sum(child_scores) < sum(parent_scores):
        return False
    if parent_cost is None or child_cost is None:
        return True
    return child_cost <= parent_cost * (1 + (tie_saving or 0.0)) + 1e-12


def second_minibatch(
    train: Sequence[str], first: Sequence[str], excluded: Sequence[str], size: int, seed: int
) -> tuple[str, ...]:
    """The second minibatch: `size` train items (by key) disjoint from the first and from the
    cluster's tasks, drawn with a seed; fewer when fewer are left."""
    left = sorted(set(train) - set(first) - set(excluded))
    chosen = random.Random(f"{seed}:second-minibatch:{','.join(sorted(first))}").sample(
        left, min(size, len(left))
    )
    return tuple(chosen)


def never_fired(bundle: Bundle, fired: Mapping[str, int]) -> tuple[str, ...]:
    """B109.10: plugins of the bundle that changed nothing in the episodes `fired` counts (a
    plugin's interventions, broker calls and provided-tool calls, by name)."""
    return tuple(sorted(n for n in bundle.plugins if fired.get(n, 0) == 0))


def retired(bundle: Bundle, names: Sequence[str]) -> Bundle:
    return Bundle(plugins={n: p for n, p in bundle.plugins.items() if n not in names})
