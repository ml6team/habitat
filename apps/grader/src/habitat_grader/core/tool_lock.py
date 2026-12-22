"""The tools a department's pack offers its agents, for the tool lock (design note 076)."""

from habitat_sdk.protocols import EnvironmentPack, Retrievable


def offered_tools(environment: EnvironmentPack) -> tuple[str, ...]:
    """Every agent-side tool the pack offers, across its retrieval variants (note 041), sorted.
    Tools are read for the catalogue's first task, as the runtime lists them (note 013)."""
    variants: tuple[EnvironmentPack, ...] = (environment,)
    if isinstance(environment, Retrievable):
        variants += tuple(environment.with_retrieval(n) for n in environment.retrievals())
    tasks = environment.catalogue()
    first = tasks[0].id if tasks else ""
    return tuple(sorted({t.name for v in variants for t in v.tools(first) if t.side == "agent"}))
