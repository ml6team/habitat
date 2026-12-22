"""The improver kinds (design note 048). Pure, and free of imports, so the manifests, the
events and the config values can all name them without importing each other."""

from typing import Final, Literal, get_args

# Note 121 removed `reflection` (the lessons writer), `sft` (owned model training) and
# `scheduler` (the autopilot's cadence) with what they configured.
ImproverKind = Literal["gepa", "optimize_anything", "envsearch", "meta"]
IMPROVER_KINDS: Final[tuple[ImproverKind, ...]] = get_args(ImproverKind)
# The kinds note 121 removed: a run log recorded before may name them on the improver layer,
# and still checks clean; nothing seeds, runs or shows them.
RETIRED_KINDS: Final[tuple[str, ...]] = ("reflection", "sft", "scheduler")
# The meta-improver's own config sits one level above the configs it improves (note 049).
META_KIND: Final = "meta"
