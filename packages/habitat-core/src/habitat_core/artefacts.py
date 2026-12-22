"""Content-addressed artefact ids (design note 001).

The id covers kind, level and content only. Lineage lives in events, so the
same content reached twice has one id.
"""

from .canonical import canonical_json, sha256_hex


def artifact_id(kind: str, level: int, content: str) -> str:
    return "sha256:" + sha256_hex(
        canonical_json({"kind": kind, "level": level, "content": content})
    )
