"""Fixtures for the stub's tests: prompts captured from DSPy 3.4 and τ (design note 068)."""

import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def prompts(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())
