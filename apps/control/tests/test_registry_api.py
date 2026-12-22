"""B024.2 and the registry endpoint: replay serves only artefacts the run registered."""

from pathlib import Path

from fastapi.testclient import TestClient
from habitat_core.context import AgentContext, context_id
from habitat_core.jsonl import Loaded, load

from habitat_control.api import create_app
from habitat_control.shell.artefacts import put_context
from habitat_control.shell.runner import artefact_store, run_episode

from .fake_services import DEFAULTS, HARNESS, REGISTRY, FakeServices, copy_reference, settings_for

RUN = "commerce-demo"


def replayed(tmp: Path) -> tuple[TestClient, str, str]:
    settings = settings_for(copy_reference(tmp), tmp / "runs")
    fakes = FakeServices()
    run_episode(
        settings, REGISTRY, department="retail", task_id="1", agent="ava", seed=0,
        run_id=RUN, client=fakes.client,
    )  # fmt: skip
    stranger = AgentContext(agent="ava", harness=HARNESS, instructions={**DEFAULTS, "resolve": "x"})
    put_context(artefact_store(settings), stranger)
    loaded = load((tmp / "runs" / RUN / "events.jsonl").read_text())
    assert isinstance(loaded, Loaded)
    app = create_app(loaded.log, web_dir=None, artefacts=artefact_store(settings))
    seed = context_id(AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS))
    return TestClient(app), seed, context_id(stranger)


def test_the_registry_shows_the_seed_as_active(tmp_path: Path) -> None:
    client, seed, _ = replayed(tmp_path)
    found = client.get("/api/registry").json()
    assert found["active"][0] == {"agent": "ava", "layer": "context", "artefact": seed, "since": 2}
    # Since Phase 5 the harness seed goes live right after the context seed (B040.6).
    assert [(a["layer"], a["since"]) for a in found["active"]] == [("context", 2), ("harness", 4)]


def test_a_registered_artefact_is_served(tmp_path: Path) -> None:
    client, seed, _ = replayed(tmp_path)
    response = client.get(f"/api/artefacts/{seed}")
    assert response.status_code == 200
    assert response.json()["kind"] == "context"


def test_an_artefact_the_run_never_registered_is_not_served(tmp_path: Path) -> None:
    """B024.2: the store holds it, but this run did not register it."""
    client, _, stranger = replayed(tmp_path)
    assert client.get(f"/api/artefacts/{stranger}").status_code == 404


def test_episode_rows_carry_their_context(tmp_path: Path) -> None:
    client, seed, _ = replayed(tmp_path)
    rows = client.get("/api/episodes").json()["episodes"]
    assert [r["context"] for r in rows] == [seed]


def test_the_environment_view_projects_a_variant_episode(tmp_path: Path) -> None:
    """Note 029: an episode on a variant registers it and names it in its row."""
    from habitat_core.environment import EnvVariant, variant_id

    settings = settings_for(copy_reference(tmp_path), tmp_path / "runs")
    found = EnvVariant(department="retail", task_id="1", rules="# a rule\n")
    run_episode(
        settings, REGISTRY, department="retail", task_id="1", agent="ava", seed=0,
        run_id=RUN, client=FakeServices().client, variant=found,
    )  # fmt: skip
    loaded = load((tmp_path / "runs" / RUN / "events.jsonl").read_text())
    assert isinstance(loaded, Loaded)
    client = TestClient(create_app(loaded.log, web_dir=None, artefacts=artefact_store(settings)))
    view = client.get("/api/environments").json()
    assert view["band"] == [0.3, 0.7]
    (row,) = client.get("/api/episodes").json()["episodes"]
    assert row["environment"] == variant_id(found)
    assert client.get(f"/api/artefacts/{variant_id(found)}").json()["kind"] == "environment"


def test_b1354_a_named_runs_registry_is_folded_from_its_log(tmp_path: Path) -> None:
    """Design note 135: `/api/registry?run=` serves another run's registry; 404 for a stranger."""
    settings = settings_for(copy_reference(tmp_path), tmp_path / "runs")
    run_episode(
        settings, REGISTRY, department="retail", task_id="1", agent="ava", seed=0,
        run_id="other", client=FakeServices().client,
    )  # fmt: skip
    loaded = load((tmp_path / "runs" / "other" / "events.jsonl").read_text())
    assert isinstance(loaded, Loaded)
    other = loaded.log

    def run_log(name: str) -> tuple[object, ...] | None:
        return other if name == "other" else None

    app = create_app((), web_dir=None, run_log=run_log)  # type: ignore[arg-type]
    client = TestClient(app)
    seed = context_id(AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS))
    found = client.get("/api/registry", params={"run": "other"})
    assert found.status_code == 200
    assert found.json()["active"][0]["artefact"] == seed
    assert client.get("/api/registry", params={"run": "stranger"}).status_code == 404
    assert client.get("/api/environments", params={"run": "stranger"}).status_code == 404


def test_b135_the_experiment_lists_only_its_own_models(tmp_path: Path) -> None:
    """Design note 135: the Model panel shows the experiment's baseline and options only."""
    from habitat_control.shell.lab import experiment_arms

    root = copy_reference(tmp_path)
    settings = settings_for(root, tmp_path / "runs")
    found = experiment_arms(root, settings.workspace, "layers-commerce-workstation")
    assert found is not None
    assert found.profile == "workstation_fast"
    first, *options = found.arms
    assert (first.option, first.model, first.reasoning) == (None, "qwen3.5:4b-16k", "low")
    assert {(a.model, a.reasoning) for a in options} == {
        ("gemma4:e4b-16k", "low"),
        ("gemma4:e4b-16k", "none"),
        ("qwen3.5:2b-16k", "low"),
        ("qwen3.5:4b-16k", "none"),
    }
    assert experiment_arms(root, settings.workspace, "no-such-experiment") is None
