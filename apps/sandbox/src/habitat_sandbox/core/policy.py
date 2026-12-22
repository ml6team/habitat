"""The policy hash recorded with every sandbox start.

Canonical JSON of every spec field, so equal specs hash equally and any change to
what the sandbox may see or do changes the hash.
"""

from habitat_core.canonical import canonical_json, sha256_hex

from .spec import SandboxSpec

POLICY_VERSION = "habitat.sandbox.policy/1"


def policy_hash(spec: SandboxSpec) -> str:
    return sha256_hex(
        canonical_json({"version": POLICY_VERSION, "spec": spec.model_dump(mode="json")})
    )
