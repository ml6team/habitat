"""Reading a model's JSON answer (design note 107). Pure.

A reflection model answers inside a fenced block, or with prose around its JSON. The answer's
JSON object is the fenced block's, else the text from its first `{` to its last `}`; an answer
without one gives none.
"""

import json
import re
from typing import cast

_FENCED = re.compile(r"```[a-zA-Z]*\s*(.*?)```", re.DOTALL)


def json_object(text: str) -> dict[str, object] | None:
    """The answer's JSON object; none when it holds no readable one."""
    fenced = _FENCED.search(text)
    body = fenced.group(1) if fenced else text
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        found: object = json.loads(body[start : end + 1])
    except json.JSONDecodeError:
        return None
    return cast(dict[str, object], found) if isinstance(found, dict) else None
