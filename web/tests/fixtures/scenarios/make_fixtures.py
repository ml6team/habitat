"""Results' fixtures for an experiment over the environment's processes (design note 143): a
synthetic chain of learning loops, one agent each, as control's run routes serve it, finished
and caught at each stage a person follows. One loop adopts a change, one adopts a faster model
and has its context step withdrawn by a break it caused, one finds nothing positive, and the
fourth plays the checkpoint on the evaluation layout. Synthetic: every number is the synthetic
world's.

    uv run --project apps/control python web/tests/fixtures/scenarios/make_fixtures.py

Each state is a folder holding `runs.json` and one `loop<n>.json` per loop it has: `before`
(loop 1 recorded its start and ranking only), `screening` (loop 1 screens its model options),
`processes` (loop 1 plays every scenario after an adoption), `adopted` (loop 1 finished),
`checkpoint` (loop 4 plays the evaluation layout) and `finished`.
"""

import json
import shutil
import sys
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import yaml
from habitat_control.shell.lab import LabRunner, LoadedLab, load_layers, spec_file
from habitat_control.shell.lab_scenarios_synthetic import (
    DEFAULT_SCENARIO_WORLD,
    ScenarioWorld,
    SyntheticScenariosExecutor,
)
from habitat_control.shell.runner import ensure_run
from habitat_control.shell.runs import RunCards
from habitat_core.context import AgentContext, PlaybookItem, Scope
from habitat_core.events import (
    Actor,
    AgentLoopFinished,
    Envelope,
    LabStepStarted,
    Log,
    Payload,
    ScenariosRan,
)
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.jsonl import Loaded, load
from habitat_core.lab import lab_state
from habitat_core.lab_types import OptionSettings

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "apps" / "control"))
from tests.fake_services import copy_reference, settings_for  # noqa: E402

NAME = "layers-commerce-workstation"
LOOPS = 4
QUIET = {
    (agent, layer): (0.0, 0.0)
    for agent in ("gus", "jun", "lena", "dev", "kai", "fatima")
    for layer in ("prompt", "harness", "environment")
}
WORLD = ScenarioWorld(
    base={
        **DEFAULT_SCENARIO_WORLD.base,
        ("shopping_trip", "retail"): -5.0,
        ("shopping_trip", "airline"): 5.0,
        ("cancelled_trip", "airline"): -5.0,
        ("cancelled_trip", "retail"): -5.0,
        ("cancelled_trip", "banking_knowledge"): 5.0,
        ("travel_abroad", "airline"): 5.0,
        ("travel_abroad", "telecom"): 5.0,
    },
    attempts={**QUIET, ("lena", "prompt"): (10.0, 0.0), ("dev", "prompt"): (10.0, -12.0)},
)
SETTINGS = {
    "e4b-low": OptionSettings(backend="ws_e4b", model="gemma4:e4b-16k", reasoning="low"),
    "e4b-none": OptionSettings(backend="ws_e4b", model="gemma4:e4b-16k", reasoning="none"),
    "qwen2b-low": OptionSettings(backend="ws_q2b", model="qwen3.5:2b-16k", reasoning="low"),
    "qwen4b-none": OptionSettings(backend="ws_q4b", model="qwen3.5:4b-16k", reasoning="none"),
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
    spec_data.update({"seeds": list(range(LOOPS)), "baseline": None})
    path.write_text(yaml.safe_dump(spec_data, sort_keys=False), encoding="utf-8")
    settings = settings_for(root, data)
    loaded = load_layers(path, NAME, models=settings.workspace.models, profile="workstation_fast")
    assert isinstance(loaded, LoadedLab), loaded
    logs: list[tuple[str, Log]] = []
    for seed in loaded.spec.seeds:
        run_id = f"exp-{NAME}-layers-s{seed}"
        executor = SyntheticScenariosExecutor(
            spec=loaded.spec, seed=seed + offset, run_id=run_id, world=WORLD,
            earlier_logs=tuple(reversed(logs)), option_settings=SETTINGS,
        )  # fmt: skip
        store = Store(root, data, run_id, seed)
        LabRunner(store=store, loaded=loaded, seed=seed, executor=executor).run()  # type: ignore[arg-type]
        logs.append((run_id, store.read()))
    return tmp, data, logs


def _end(log: Log) -> AgentLoopFinished | None:
    return next((e.payload for e in log if isinstance(e.payload, AgentLoopFinished)), None)


def wanted(logs: list[tuple[str, Log]]) -> bool:
    """A loop that adopted, one that adopted nothing, one with a withdrawn step, and loop 4's
    checkpoint."""
    ends = [_end(log) for _, log in logs]
    if any(e is None for e in ends):
        return False
    adopted = [e for e in ends if e is not None and e.adopted and not e.withdrawn]
    nothing = [e for e in ends if e is not None and e.nothing_adopted and not e.withdrawn]
    withdrawn = [e for e in ends if e is not None and e.withdrawn]
    checkpoint = any(
        isinstance(e.payload, ScenariosRan) and e.payload.purpose == "checkpoint"
        for e in logs[3][1]
    )
    return bool(adopted and nothing and withdrawn and checkpoint)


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


def started(label: str) -> Callable[[Envelope], bool]:
    def keep(e: Envelope) -> bool:
        return isinstance(e.payload, LabStepStarted) and label in e.payload.label

    return keep


def first(kind: type, purpose: str | None = None) -> Callable[[Envelope], bool]:
    def keep(e: Envelope) -> bool:
        return isinstance(e.payload, kind) and (
            purpose is None or getattr(e.payload, "purpose", None) == purpose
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
                for agent, pieces in config.agents.items():
                    if pieces.context not in found:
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
                            agent=agent, harness="habitat.dspy_react", instructions=base,
                            playbook=items,
                        )  # fmt: skip
                        found[pieces.context] = {
                            "kind": "context", "level": 0,
                            "content": context.model_dump_json(), "parents": [],
                        }  # fmt: skip
                    if pieces.harness and pieces.harness not in found:
                        profile = HarnessProfile(
                            agent=agent, harness="habitat.dspy_react",
                            settings=HarnessSettings(max_steps=40 - len(found) % 10),
                        )  # fmt: skip
                        found[pieces.harness] = {
                            "kind": "harness", "level": 0,
                            "content": profile.model_dump_json(), "parents": [],
                        }  # fmt: skip
    return found


def main() -> None:
    for offset in range(60):
        tmp, data, logs = experiment(offset)
        if wanted(logs):
            break
        shutil.rmtree(tmp)
    else:
        raise SystemExit("no seed offset gives every state; change the world")
    print("seed offset", offset)
    write_state("finished", data, LOOPS, None)
    write_state("before", data, 1, lambda p: cut_at(p, first(ScenariosRan, "start")))
    write_state("screening", data, 1, lambda p: cut_at(p, started("screening")))
    write_state("processes", data, 1, lambda p: cut_at(p, started("playing every scenario")))
    write_state("adopted", data, 1, None)
    write_state("checkpoint", data, LOOPS, lambda p: cut_at(p, started("the checkpoint")))
    (HERE / "artefacts.json").write_text(json.dumps(artefacts(logs), indent=1))
    shutil.rmtree(tmp)


if __name__ == "__main__":
    main()
