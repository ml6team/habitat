"""The environment's scenarios as the Overview and the Workplace read them (design note 143,
B143.21, B143.22): each scenario of the layout with its visits in order, from `habitat.yaml`,
and its latest outcome, from the latest learning loop over the scenarios on record."""

from pathlib import Path
from typing import cast

import yaml
from habitat_core.workspace import Workspace

from habitat_control.api import ScenarioLatest, ScenarioView, ScenarioVisit
from habitat_control.shell.runs import RunCards

TITLES = {
    "shopping_trip": "Shopping trip",
    "cancelled_trip": "Cancelled trip",
    "travel_abroad": "Travel abroad",
}


def _mapping(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def laid_out(root: Path) -> dict[str, dict[str, str]]:
    """The scenarios layout's visits (store to base task), in the order `habitat.yaml` lists
    them; none for a workspace without one."""
    found = _mapping(yaml.safe_load((root / "habitat.yaml").read_text(encoding="utf-8")))
    for pack in _mapping(found.get("packs")).values():
        journeys = _mapping(_mapping(_mapping(pack).get("options")).get("journeys"))
        scenarios = _mapping(_mapping(journeys.get("layouts")).get("scenarios"))
        if scenarios:
            return {
                name: {store: str(task) for store, task in _mapping(visits).items()}
                for name, visits in scenarios.items()
            }
    return {}


def layout_scenarios(root: Path, workspace: Workspace, cards: RunCards) -> tuple[ScenarioView, ...]:
    """Every scenario of the layout with its visits and its latest journey on record."""
    titles = {d.id: d.title or d.name for d in workspace.org.departments}
    latest = _latest(cards)
    return tuple(
        ScenarioView(
            id=name,
            title=TITLES.get(name, name),
            journey="",
            visits=tuple(
                ScenarioVisit(store=store, title=titles.get(store, store), task=task)
                for store, task in visits.items()
            ),
            latest=latest.get(name),
        )
        for name, visits in laid_out(root).items()
    )


def _latest(cards: RunCards) -> dict[str, ScenarioLatest]:
    """Each scenario's journey in the latest run of the processes of the latest loop over the
    scenarios: its repeat, else its run after an adoption, else its start."""
    view = cards.view()
    loops = sorted(
        (c for c in view.runs if c.kind == "experiment" and c.loop is not None and c.loop.agent),
        key=lambda c: c.last.isoformat() if c.last else "",
        reverse=True,
    )
    for card in loops:
        detail = cards.detail(card.run)
        report = detail.lab.scenarios if detail is not None and detail.lab is not None else None
        line = (report.repeat or report.after or report.start) if report is not None else None
        if line is None:
            continue
        at = card.last.isoformat() if card.last else ""
        found: dict[str, ScenarioLatest] = {}
        for journey in line.journeys:
            failed = next((v.store for v in journey.visits if v.outcome != "pass"), None)
            found[journey.scenario] = ScenarioLatest(
                run=card.run, outcome=journey.outcome,
                passed_visits=sum(v.outcome == "pass" for v in journey.visits),
                visits=len(journey.visits), failed_at=failed, at=at,
            )  # fmt: skip
        return found
    return {}
