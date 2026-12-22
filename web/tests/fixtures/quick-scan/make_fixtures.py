"""The quick scan's page fixtures (design note 138): a synthetic experiment of three learning
loops in phases, as control's run routes serve it. Loop 1 runs the model phase, loop 2 the
prompt phase (one attempt refused, one rejected, one adopted), loop 3 the harness phase and is
caught while its second attempt plays. Synthetic: every number here is the synthetic world's.

    uv run --project apps/control python web/tests/fixtures/quick-scan/make_fixtures.py
"""

import json
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import yaml
from habitat_control.shell.lab import (
    LabRunner,
    LoadedLab,
    SyntheticExecutor,
    load_layers,
    spec_file,
)
from habitat_control.shell.runner import ensure_run
from habitat_control.shell.runs import RunCards
from habitat_core.context import AgentContext
from habitat_core.events import Actor, LabStepStarted, Log, Payload
from habitat_core.jsonl import Loaded, load
from habitat_core.lab import lab_state
from habitat_core.lab_learning import carry_over
from habitat_core.lab_types import OptionSettings
from habitat_core.lab_world import SyntheticLayer, SyntheticWorld

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "apps" / "control"))
from tests.fake_services import copy_reference, settings_for  # noqa: E402

NAME = "layers-retail"
WORLD = SyntheticWorld(
    base_rate=0.45,
    task_sd=0.8,
    layers={
        "prompt": SyntheticLayer(gain=1.6, sd=0.2, decay=0.9),
        "harness": SyntheticLayer(gain=-0.2, sd=0.3, decay=0.9),
        "environment": SyntheticLayer(gain=0.0, sd=0.1),
    },
    options={"lite-low": (-1.8, 0.6), "lite-high": (-0.4, 1.6), "flash-low": (-0.1, 0.9)},
)
SETTINGS = {
    "lite-low": OptionSettings(backend="ws_e4b", model="gemma4:e4b-16k", reasoning="none"),
    "lite-high": OptionSettings(backend="ws_q2b", model="qwen3.5:2b-16k", reasoning="low"),
    "flash-low": OptionSettings(backend="ws_e4b", model="gemma4:e4b-16k", reasoning="low"),
}


class Store:
    def __init__(self, root: Path, data: Path, run_id: str, seed: int) -> None:
        self.inner = ensure_run(settings_for(root, data), run_id, seed)

    def read(self) -> Log:
        return self.inner.read()

    def append(self, payload: Payload, actor: Actor, at: datetime) -> object:
        return self.inner.append(payload, actor, at)


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    root = copy_reference(tmp)
    data = tmp / "runs"
    path = spec_file(root, "constitution", NAME)
    spec_data = yaml.safe_load(path.read_text(encoding="utf-8"))
    spec_data.update({"seeds": [0, 1, 2], "chain": True, "measure": False})
    spec_data["panel"] = {"tasks": 13, "repeats": 3}
    spec_data["budget"]["eur"] = 500.0
    spec_data["policy"].update(
        {
            "schedule": "phases", "promote_probability": 0.9, "confirm": True,
            "adoption": "frontier",
            "efficiency": {"margin": 0.05, "min_saving": 0.2, "confidence": 0.9},
        }
    )  # fmt: skip
    path.write_text(yaml.safe_dump(spec_data, sort_keys=False), encoding="utf-8")
    settings = settings_for(root, data)
    loaded = load_layers(path, NAME, models=settings.workspace.models, profile="fast")
    assert isinstance(loaded, LoadedLab), loaded
    spec = loaded.spec
    logs: list[tuple[str, Log]] = []
    for seed in spec.seeds:
        run_id = f"exp-{NAME}-layers-s{seed}"
        carried = carry_over(logs[-1][1], spec, logs[-1][0], len(logs) + 1) if logs else None
        executor = SyntheticExecutor(
            spec=spec, seed=seed + 7, world=WORLD,
            earlier_runs=tuple((n, lab_state(log).runs) for n, log in reversed(logs)),
            earlier_logs=tuple(reversed(logs)), refuse=frozenset({1}) if seed == 1 else frozenset(),
            option_settings=SETTINGS, start_label="Qwen3.5 4B, low reasoning",
        )  # fmt: skip
        store = Store(root, data, run_id, seed)
        LabRunner(
            store=store, loaded=loaded, seed=seed, executor=executor, synthetic=False,
            carried=carried,
        ).run()  # fmt: skip
        logs.append((run_id, store.read()))
    # Loop 3 caught while its second attempt plays: its log up to that step's start and a
    # few of its episodes.
    third = data / logs[2][0] / "events.jsonl"
    found = load(third.read_text(encoding="utf-8"))
    assert isinstance(found, Loaded)
    lines = third.read_text(encoding="utf-8").splitlines()
    starts = [
        i for i, e in enumerate(found.log)
        if isinstance(e.payload, LabStepStarted) and e.payload.attempt == 2 and e.payload.items
    ]  # fmt: skip
    assert starts, "loop 3 has a second attempt's panel"
    cut = starts[0] + 1
    third.write_text("\n".join(lines[:cut]) + "\n", encoding="utf-8")
    cards = RunCards(data)
    out = HERE
    (out / "runs.json").write_text(json.dumps(cards.view().model_dump(mode="json"), indent=1))
    for index, (run_id, _) in enumerate(logs, start=1):
        detail = cards.detail(run_id)
        assert detail is not None
        (out / f"loop{index}.json").write_text(json.dumps(detail.model_dump(mode="json"), indent=1))
    # Each candidate context the steps name, with the seed's instructions rewritten, so a
    # step's page has something to diff (synthetic ids, synthetic text).
    base = {
        "triage": "Read the start of a customer service conversation and choose the process.",
        "resolve": "You are a customer service agent. Follow the policy exactly.",
    }
    artefacts: dict[str, dict[str, object]] = {}
    for _, log in logs:
        state = lab_state(log)
        for step in state.steps:
            for config in (step.incumbent, step.candidate):
                if config is None or config.context in artefacts:
                    continue
                n = len(artefacts)
                extra = f" Before any change, look the order up and quote its id ({n})."
                text = base["resolve"] + ("" if n == 0 else extra)
                context = AgentContext(
                    agent="gus", harness="habitat.dspy_react",
                    instructions={**base, "resolve": text},
                )  # fmt: skip
                artefacts[config.context] = {
                    "kind": "context", "level": 0,
                    "content": context.model_dump_json(), "parents": [],
                }  # fmt: skip
    (out / "artefacts.json").write_text(json.dumps(artefacts, indent=1))
    shutil.rmtree(tmp)
    print("wrote", ", ".join(sorted(p.name for p in out.glob("*.json"))))


if __name__ == "__main__":
    main()
