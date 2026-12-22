"""The digest of the code on the episode path (design note 130 §7): the env runtime and the
rollout report it in their health check, so a baseline scan and a condition's fingerprint
change when that code changes. The services read their files; this only digests them."""

import hashlib
from collections.abc import Mapping

from .canonical import canonical_json, sha256_hex


def source_digest(files: Mapping[str, bytes]) -> str:
    """The digest of source files by path and content, whatever their order."""
    return sha256_hex(
        canonical_json({path: hashlib.sha256(data).hexdigest() for path, data in files.items()})
    )
