"""The Results page's fixtures (design notes 139, 140 and 141): a synthetic experiment of four
learning loops, one layer each, as control's run routes serve it, finished and caught at each
stage a person follows. Loop 1 (models) adopts its one positive option after its confirmation;
loop 2 (context) validates two positive interventions together and adopts them; loop 3
(harness) screens its variants, and its two positive interventions do not hold together, so it
passes a note on; loop 4 (environment) has no positive intervention. Synthetic: every number
here is the synthetic world's.

    uv run --project apps/control python web/tests/fixtures/branches/make_fixtures.py

Each state is a folder holding `runs.json` and one `loop<n>.json` per loop it has:
`finished`, `before` (loop 1 measured its start only), `diagnosing` (loop 2 diagnoses its
start), `branch` (loop 2 plays its second intervention), `confirmation` (loop 1 confirms its
option), `validation` (loop 2 validates its combination).
"""

import json
import shutil
import sys
import tempfile
from collections.abc import Callable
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
from habitat_core.context import AgentContext, PlaybookItem, Scope
from habitat_core.events import (
    Actor,
    Envelope,
    LabStepped,
    LabStepStarted,
    Log,
    Payload,
    PhaseDiagnosed,
    PhaseFinished,
)
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.jsonl import Loaded, load
from habitat_core.lab import PROMOTED, lab_state
from habitat_core.lab_learning import carry_over
from habitat_core.lab_types import OptionSettings
from habitat_core.lab_world import SyntheticLayer, SyntheticWorld

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "apps" / "control"))
from tests.fake_services import copy_reference, settings_for  # noqa: E402

NAME = "layers-retail"
LOOPS = ["model", "prompt", "harness", "environment"]
WORLD = SyntheticWorld(
    base_rate=0.15,
    task_sd=0.8,
    layers={
        "prompt": SyntheticLayer(gain=0.0, sd=0.1),
        "harness": SyntheticLayer(gain=0.0, sd=0.1),
        "environment": SyntheticLayer(gain=0.0, sd=0.1),
    },
    attempts={
        "prompt": (1.0, -0.6, 1.0),
        "harness": (1.2, 1.2, -0.8),
        "environment": (-0.8, -0.2),
    },
    interaction={"prompt": 1.0, "harness": -1.0},
    variants={"harness": (0.5, -2.0)},
    options={"lite-low": (-2.0, 0.6), "lite-high": (-0.3, 1.6), "flash-low": (0.9, 0.7)},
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


def experiment(offset: int) -> tuple[Path, Path, list[tuple[str, Log]]]:
    tmp = Path(tempfile.mkdtemp())
    root = copy_reference(tmp)
    data = tmp / "runs"
    path = spec_file(root, "constitution", NAME)
    spec_data = yaml.safe_load(path.read_text(encoding="utf-8"))
    spec_data.update({"seeds": [0, 1, 2, 3], "chain": True, "measure": False, "loops": LOOPS})
    spec_data["panel"] = {"tasks": 13, "repeats": 3}
    spec_data["budget"]["eur"] = 500.0
    spec_data["policy"].update(
        {
            "schedule": "phases", "promote_probability": 0.9, "confirm": True, "validate": True,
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
            spec=spec, seed=seed + offset, world=WORLD,
            earlier_runs=tuple((n, lab_state(log).runs) for n, log in reversed(logs)),
            earlier_logs=tuple(reversed(logs)), option_settings=SETTINGS,
            start_label="Qwen3.5 4B, low reasoning",
        )  # fmt: skip
        store = Store(root, data, run_id, seed)
        LabRunner(
            store=store, loaded=loaded, seed=seed, executor=executor, synthetic=False,
            carried=carried,
        ).run()  # fmt: skip
        logs.append((run_id, store.read()))
    return tmp, data, logs


def _finished(log: Log) -> PhaseFinished:
    found = next(e.payload for e in log if isinstance(e.payload, PhaseFinished))
    assert isinstance(found, PhaseFinished)
    return found


def _steps(log: Log) -> list[LabStepped]:
    return [e.payload for e in log if isinstance(e.payload, LabStepped)]


def wanted(logs: list[tuple[str, Log]]) -> bool:
    """Every loop in the state the fixtures show."""
    one, two, three, four = (log for _, log in logs)
    confirm = [s for s in _steps(one) if s.phase == "confirm"]
    validate_two = [s for s in _steps(two) if s.phase == "validate"]
    validate_three = [s for s in _steps(three) if s.phase == "validate"]
    return (
        len(confirm) == 1
        and confirm[0].outcome in PROMOTED
        and len(validate_two) == 1
        and validate_two[0].outcome in PROMOTED
        and len(validate_three) == 1
        and validate_three[0].outcome == "not_confirmed"
        and _finished(four).adopted_by is None
        and not _finished(four).positive
    )


def cut_at(path: Path, keep: Callable[[Envelope], bool]) -> None:
    """The run's log up to and including the first event `keep` holds for."""
    found = load(path.read_text(encoding="utf-8"))
    assert isinstance(found, Loaded), found
    lines = path.read_text(encoding="utf-8").splitlines()
    cut = next(i for i, e in enumerate(found.log) if keep(e)) + 1
    path.write_text("\n".join(lines[:cut]) + "\n", encoding="utf-8")


def write_state(name: str, data: Path, loops: int, cut: Callable[[Path], None] | None) -> None:
    copy = data.parent / f"state-{name}"
    shutil.copytree(data, copy)
    runs = sorted(p for p in copy.iterdir() if p.name.startswith(f"exp-{NAME}-layers-s"))
    for extra in runs[loops:]:
        shutil.rmtree(extra)
    if cut is not None:
        cut(runs[loops - 1] / "events.jsonl")
    cards = RunCards(copy)
    out = HERE / name
    out.mkdir(exist_ok=True)
    for stale in out.glob("*.json"):
        stale.unlink()
    (out / "runs.json").write_text(json.dumps(cards.view().model_dump(mode="json"), indent=1))
    for index, run in enumerate(runs[:loops], start=1):
        detail = cards.detail(run.name)
        assert detail is not None
        (out / f"loop{index}.json").write_text(json.dumps(detail.model_dump(mode="json"), indent=1))


def started(phase: str | None = None, attempt: int | None = None, items: bool = True):
    def keep(e: Envelope) -> bool:
        p = e.payload
        return (
            isinstance(p, LabStepStarted)
            and (phase is None or p.phase == phase)
            and (attempt is None or p.attempt == attempt)
            and (bool(p.items) if items else True)
        )

    return keep


def artefacts(logs: list[tuple[str, Log]]) -> dict[str, dict[str, object]]:
    """Each context and harness profile the steps name, with text that differs from its
    parent's, so every step's page has a diff to show (synthetic ids, synthetic text)."""
    base = {
        "triage": "Read the start of a customer service conversation and choose the process.",
        "resolve": "You are a customer service agent. Follow the policy exactly.",
    }
    found: dict[str, dict[str, object]] = {}
    for _, log in logs:
        for step in lab_state(log).steps:
            for config in (step.incumbent, step.candidate):
                if config is None:
                    continue
                if config.context not in found:
                    n = len(found)
                    items = tuple(
                        PlaybookItem(
                            id=f"p{k}", type="strategy", scope=Scope(department="retail"),
                            text=f"Check the order before change {k}.", source="reflection",
                            episodes=("e1",),
                        )
                        for k in range(1, n % 3 + 1)
                    )  # fmt: skip
                    context = AgentContext(
                        agent="gus", harness="habitat.dspy_react", instructions=base,
                        playbook=items,
                    )  # fmt: skip
                    found[config.context] = {
                        "kind": "context", "level": 0,
                        "content": context.model_dump_json(), "parents": [],
                    }  # fmt: skip
                if config.harness and config.harness not in found:
                    steps = 40 - len(found) % 10
                    profile = HarnessProfile(
                        agent="gus", harness="habitat.dspy_react",
                        settings=HarnessSettings(max_steps=steps),
                    )  # fmt: skip
                    found[config.harness] = {
                        "kind": "harness", "level": 0,
                        "content": profile.model_dump_json(), "parents": [],
                    }  # fmt: skip
    return found


def main() -> None:
    for offset in range(40):
        tmp, data, logs = experiment(offset)
        if wanted(logs):
            break
        shutil.rmtree(tmp)
    else:
        raise SystemExit("no seed offset gives every loop's state; change the world")
    print("seed offset", offset)
    write_state("finished", data, 4, None)
    write_state("before", data, 1, lambda p: cut_at(p, lambda e: isinstance(e.payload, LabStepped)))
    write_state(
        "diagnosing", data, 2, lambda p: cut_at(p, started(items=True))
    )
    write_state("branch", data, 2, lambda p: cut_at(p, started(attempt=2)))
    write_state("confirmation", data, 1, lambda p: cut_at(p, started(phase="confirm")))
    write_state("validation", data, 2, lambda p: cut_at(p, started(phase="validate")))
    (HERE / "artefacts.json").write_text(json.dumps(artefacts(logs), indent=1))
    diagnosed = [e for _, log in logs for e in log if isinstance(e.payload, PhaseDiagnosed)]
    print("diagnoses", len(diagnosed))
    shutil.rmtree(tmp)
    print("wrote", ", ".join(sorted(str(p.relative_to(HERE)) for p in HERE.rglob("*.json"))))


if __name__ == "__main__":
    main()
