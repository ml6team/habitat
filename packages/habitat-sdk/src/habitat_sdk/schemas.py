"""JSON Schemas for every workspace manifest, for editor validation (design note 002, B002.11).

Run `uv run python -m habitat_sdk.schemas schemas` to regenerate the committed files.
"""

import json
import sys
from pathlib import Path

from habitat_core.demand import FloorSettings
from habitat_core.organisation import Organisation
from habitat_core.pools import PoolsManifest
from habitat_core.splits import SplitPolicy
from habitat_core.utility import UtilityManifest
from habitat_core.workspace import (
    AgentManifest,
    BudgetsManifest,
    HabitatManifest,
    ModelsManifest,
    OrgManifest,
    PackManifest,
    PricesManifest,
    TelemetryManifest,
)
from pydantic import BaseModel

MANIFESTS: dict[str, type[BaseModel]] = {
    "habitat": HabitatManifest,
    "org": OrgManifest,
    "agent": AgentManifest,
    "models": ModelsManifest,
    "telemetry": TelemetryManifest,
    "budgets": BudgetsManifest,
    "pack": PackManifest,
    "splits": SplitPolicy,
    "floor": FloorSettings,
    "prices": PricesManifest,
    # Design notes 104 and 106: the held-out pools and the utility people own.
    "pools": PoolsManifest,
    "utility": UtilityManifest,
    # Design note 110: the organisation map.
    "organisation": Organisation,
}


def export_schemas() -> dict[str, str]:
    return {
        f"{name}.schema.json": json.dumps(model.model_json_schema(), indent=2, sort_keys=True)
        + "\n"
        for name, model in MANIFESTS.items()
    }


def write_schemas(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in export_schemas().items():
        (directory / name).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    write_schemas(Path(sys.argv[1] if len(sys.argv) > 1 else "schemas"))
