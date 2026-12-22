"""Workspace names as runs recorded them and as the page shows them. Pure.

Note 126, amendment of 22 Oct 2026: the reference workspace `tau-town` was renamed
`commerce-demo`. Recorded runs keep the name they recorded, which their hashes cover; the run
state, the run cards and the page show the current one.
"""

RETIRED_NAMES = {"tau-town": "commerce-demo"}


def workspace_name(name: str) -> str:
    """The workspace's current name for a name a run recorded."""
    return RETIRED_NAMES.get(name, name)
