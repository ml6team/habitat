"""Canonical JSON and hashing, shared by every producer of hashed data.

Sorted keys, no insignificant whitespace, UTF-8. The TypeScript side follows the
same rules, so a hash computed in either language matches.
"""

import hashlib
import json


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
