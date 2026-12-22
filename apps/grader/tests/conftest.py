"""Shared fixtures. tau2 reads its environment at import time, so this runs first.

- PYTHON_DOTENV_DISABLED: tau2 calls load_dotenv() at import and would pick up a
  `.env` from any parent directory, provider keys included (spike 04).
- LITELLM_LOCAL_MODEL_COST_MAP: LiteLLM otherwise fetches its price map over the
  network at import.
"""

import os

os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"

import subprocess
from pathlib import Path

import pytest

TAU2_PINNED_SHA = "989d3285ae669e49503324bdb9981bf14fccedeb"  # tag v2.0.0


def pinned_head(clone: Path) -> str | None:
    """The clone's HEAD, or None when the data folder is not inside a git checkout."""
    result = subprocess.run(
        ["git", "-C", str(clone), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


@pytest.fixture(scope="session")
def tau_data_dir() -> Path:
    """TAU2_DATA_DIR, checked to hold τ's domains at the pinned tag; skips when unset."""
    value = os.environ.get("TAU2_DATA_DIR")
    if not value:
        pytest.skip(
            "TAU2_DATA_DIR is not set: clone tau2-bench at tag v2.0.0 into .vendor/tau2-bench "
            "and set TAU2_DATA_DIR=<clone>/data (`make tau` clones it)"
        )
    data = Path(value).resolve()
    if not (data / "tau2" / "domains").is_dir():
        pytest.fail(f"TAU2_DATA_DIR has no tau2/domains folder: {value}")
    head = pinned_head(data.parent)
    if head is not None and head != TAU2_PINNED_SHA:
        pytest.fail(f"τ clone is at {head}, not the pinned v2.0.0 ({TAU2_PINNED_SHA})")
    return data
