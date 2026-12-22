"""Detects credential-shaped values in parsed manifests without ever returning them.

Manifests name environment variables (`api_key_env: GEMINI_API_KEY`); a literal
key in a manifest is refused (design note 002, B002.5).
"""

import re
from collections.abc import Iterator
from typing import cast

VALUE_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)
SECRET_KEY_NAMES = re.compile(r"(?i)(api[_-]?key|secret|token|password|passwd|credential)")


def looks_like_credential(value: str) -> bool:
    return any(pattern.search(value) for pattern in VALUE_PATTERNS)


def _is_secret_field(key: str, value: object) -> bool:
    return (
        SECRET_KEY_NAMES.search(key) is not None
        and not key.endswith("_env")
        and isinstance(value, str)
        and value != ""
    )


def credential_paths(data: object, path: str = "") -> Iterator[str]:
    """Dotted paths of every value that is, or is stored under a name for, a credential."""
    if isinstance(data, dict):
        for key, value in cast("dict[object, object]", data).items():
            child = f"{path}.{key}" if path else str(key)
            if _is_secret_field(str(key), value):
                yield child
            else:
                yield from credential_paths(value, child)
    elif isinstance(data, list | tuple):
        for index, value in enumerate(cast("list[object]", data)):
            yield from credential_paths(value, f"{path}[{index}]")
    elif isinstance(data, str) and looks_like_credential(data):
        yield path
