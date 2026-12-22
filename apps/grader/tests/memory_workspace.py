"""A one-department workspace on the in-memory pack, written to a temporary directory."""

from pathlib import Path

import yaml

FILES: dict[str, object] = {
    "habitat.yaml": {"version": 0, "name": "memory_town", "packs": {"memory": {"source": "pack"}}},
    "org.yaml": {
        "version": 0,
        "departments": [{"id": "shop", "name": "Shop", "pack": "memory", "domain": "shop"}],
    },
    "agents/ana.yaml": {
        "version": 0,
        "id": "ana",
        "name": "Ana",
        "role_card": "Shop assistant.",
        "badges": ["shop"],
        "harness": "habitat.dspy_react",
        "modules": ["resolve"],
    },
    "models.yaml": {
        "version": 0,
        "backends": {"fake": {"kind": "openai_compatible", "base_url_env": "FAKE_LLM_BASE_URL"}},
        "roles": ["agent.ana.resolve", "customer.shop"],
        "profiles": {"test": {"*": {"backend": "fake", "model": "fake-model"}}},
    },
    "telemetry.yaml": {"version": 0, "pipelines": {"trace_store": False}},
    "constitution/budgets.yaml": {"version": 0, "default": {"tokens": 1000}},
    "constitution/splits.yaml": {"version": 0, "seed": 1, "validation_fraction": 0.2},
    "constitution/baselines.yaml": {
        "version": 0,
        "baselines": {
            "do_nothing": {"calls": []},
            "list_everything": {"reads_without_arguments": True},
        },
    },
    "pack/habitat-pack.yaml": {
        "version": 0,
        "name": "memory",
        "module": "memory_pack",
        "domains": ["shop"],
    },
}


def make_workspace(root: Path, gate_basis: object = "task") -> Path:
    for name, data in {
        **FILES,
        "constitution/grading.yaml": {"version": 0, "gate_basis": gate_basis},
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, sort_keys=False))
    return root
