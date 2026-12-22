"""Habitat's library pack (design note 019): `environment`, `counterpart`, `evaluation`.

A fictional lending library's front desk: MCP tools over a SQLite twin, a replayed
customer, and SQL assertions as the state check.
"""

from habitat_pack_library.customer import counterpart
from habitat_pack_library.pack import environment
from habitat_pack_library.suite import evaluation

__all__ = ["counterpart", "environment", "evaluation"]
