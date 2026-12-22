"""The harness round's bundle component, its pure parts (design note 109 §1, §7, §8). Pure.

- The profile a bundle child runs with: the candidate's settings, whose plugins are the
  parent's ids for the plugins it keeps and the ladder's ids for the ones it registered; a
  plugin the child removed is dropped.
- Admission on a second minibatch: the record of one decision, and the costs `admits` reads.
- Anti-bloat: how often each plugin of a bundle fired in a candidate's selection episodes.
"""

from collections.abc import Iterable, Mapping, Sequence

from habitat_core.canonical import canonical_json
from habitat_core.domain import ToolCall, Value
from habitat_core.learning import JobResult, ProposedHarness
from habitat_core.workshop import Bundle, BundlePlugin, never_fired, retired

from habitat_learn.core.acceptance import EpisodeCost, total, unit_of


def plugin_key(name: str, plugin: BundlePlugin) -> str:
    """One plugin's identity across bundles: its name and its content."""
    return canonical_json({"name": name, "plugin": plugin.model_dump(mode="json")})


def known_ids(
    bundle: Bundle, plugins: Mapping[str, str], known: Mapping[str, str] | None = None
) -> dict[str, str]:
    """`known` with the artefact ids `plugins` gives the bundle's plugins, by `plugin_key`."""
    return {
        **(known or {}),
        **{plugin_key(n, p): plugins[n] for n, p in bundle.plugins.items() if n in plugins},
    }


def merged_plugins(
    active: Mapping[str, str],
    seed: Bundle,
    child: Bundle,
    registered: Mapping[str, str],
    known: Mapping[str, str],
) -> dict[str, str] | str:
    """The plugins a bundle child's profile names (design note 109 §1): the active profile's
    plugins outside the seed's bundle as they are; each of the child's plugins by the id the
    ladder registered it under, else the id it had in an ancestor; none of the seed's plugins
    the child removed. Text saying which plugin has no id, when one has none."""
    kept = {n: i for n, i in active.items() if n not in seed.plugins}
    found = {n: registered.get(n) or known.get(plugin_key(n, p)) for n, p in child.plugins.items()}
    missing = sorted(n for n, i in found.items() if i is None)
    if missing:
        return f"no artefact id for the plugin {', '.join(missing)}: the ladder registered none"
    return {**kept, **{n: i for n, i in found.items() if i is not None}}


class Admission(Value):
    """One admission decision (B109.7): the first and second minibatches and the tasks left out
    for the child's cluster (by task key), both sides' scores on the second, and the verdict."""

    first: tuple[str, ...]
    second: tuple[str, ...]
    excluded: tuple[str, ...]
    parent: tuple[float, ...]
    child: tuple[float, ...]
    admitted: bool


def batch_costs(
    parent: Sequence[EpisodeCost], child: Sequence[EpisodeCost]
) -> tuple[float | None, float | None]:
    """Both sides' cost on one minibatch, in one unit; none when an episode is unmeasured."""
    if not all(e.measured for e in (*parent, *child)):
        return None, None
    unit = unit_of(parent, child)
    return total(parent, unit), total(child, unit)


def fired_counts(
    bundle: Bundle, ids: Mapping[str, str], results: Iterable[JobResult]
) -> dict[str, int]:
    """B109.10: per plugin of the bundle, what it did in these episodes: its `plugin:<name>`
    interventions, the broker's audit entries naming it (by name or artefact id), and the
    agent's calls to a tool it provides."""
    provided = {t.name: n for n, p in bundle.plugins.items() for t in p.manifest.provides}
    names = {
        **{n: n for n in bundle.plugins},
        **{i: n for n, i in ids.items() if n in bundle.plugins},
    }
    counts = dict.fromkeys(bundle.plugins, 0)
    for result in results:
        summary = result.archive.summary
        if summary is not None:
            for name in bundle.plugins:
                counts[name] += summary.interventions.get(f"plugin:{name}", 0)
            for entry in summary.broker_audit:
                if entry.plugin in names:
                    counts[names[entry.plugin]] += 1
        for turn in result.archive.record.transcript:
            if isinstance(turn, ToolCall) and turn.side == "agent" and turn.name in provided:
                counts[provided[turn.name]] += 1
    return counts


def retirement(
    best: ProposedHarness,
    selection: Sequence[JobResult],
    approved: frozenset[str] = frozenset(),
) -> tuple[ProposedHarness, tuple[str, ...]]:
    """B109.10: the best without the plugins that never fired in its selection episodes, and
    their names. A plugin a person approved is theirs and stays; without selection episodes
    nothing can be shown, and nothing is retired."""
    if best.bundle is None or not selection:
        return best, ()
    bundle = Bundle(plugins=best.bundle)
    fired = fired_counts(bundle, best.settings.plugins, selection)
    names = tuple(n for n in never_fired(bundle, fired) if n not in approved)
    if not names:
        return best, ()
    kept = retired(bundle, names)
    plugins = {n: i for n, i in best.settings.plugins.items() if n not in names}
    settings = best.settings.model_copy(update={"plugins": plugins})
    return best.model_copy(update={"bundle": dict(kept.plugins), "settings": settings}), names
