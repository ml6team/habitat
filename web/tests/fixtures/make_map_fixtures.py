"""Generate the map's three organisations (design note 146, B146.8).

What `/api/organisation` serves for each of the three environments the map renders through the
same code: the commerce demo, the library front desk and the back office, which has no requester.
Each is read from the environment's own declarations by the function the replay server uses.

    uv run --project apps/control python web/tests/fixtures/make_map_fixtures.py
"""

import json
from pathlib import Path

from habitat_control.api import OrganisationView
from habitat_control.shell.declared import replay_organisation

REPO = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent / "map"
ENVIRONMENTS = {
    "commerce-demo": REPO / "examples" / "commerce-demo",
    "library-desk": REPO / "fixtures" / "library-desk",
    "back-office": REPO / "fixtures" / "back-office",
}


def main() -> None:
    OUT.mkdir(exist_ok=True)
    for name, root in ENVIRONMENTS.items():
        found = replay_organisation(root)
        if not isinstance(found, OrganisationView):
            raise SystemExit(f"{name}: {found}")
        text = json.dumps(found.model_dump(mode="json"), indent=2, sort_keys=True)
        (OUT / f"{name}.organisation.json").write_text(text + "\n", encoding="utf-8")
        print(f"wrote {name}.organisation.json")


if __name__ == "__main__":
    main()
