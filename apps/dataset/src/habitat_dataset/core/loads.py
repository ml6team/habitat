"""Loads, declared (design note 163 §8). Pure.

A load spec names its sources, each with the adapter that reads it (`name@version`), and the
settings that say what the items mean. Its key is the digest of its settings, its sources'
digests and its adapters' digests; the load is the run `load-<name>-<first 12 of the key>`.
"""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from habitat_dataset.core.derive import RIGHT, Settings, Verdict

NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,80}")
ADAPTER = re.compile(r"([a-z][a-z0-9-]{0,62})@([1-9][0-9]*)")
CASE = re.compile(r"trace|conversation|attribute:\s*[A-Za-z0-9_.\-]+")


class SpecRefused(ValueError):  # noqa: N818
    pass


@dataclass(frozen=True)
class SourceRef:
    source: str
    adapter: str
    version: int

    @property
    def adapter_id(self) -> str:
        return f"{self.adapter}@{self.version}"


@dataclass(frozen=True)
class LoadSpec:
    load: str
    sources: tuple[SourceRef, ...]
    settings: Settings
    held_out: float = 0.5
    seed: int = 0
    raw: Mapping[str, Any] = field(default_factory=dict[str, Any])

    def settings_json(self) -> dict[str, Any]:
        verdict = self.settings.verdict
        return {
            "case": self.settings.case,
            "verdict": None
            if verdict is None
            else {
                "evaluation": verdict.evaluation,
                "right": list(verdict.right),
                "at_least": verdict.at_least,
            },
            "departments": dict(sorted(self.settings.departments.items())),
            "process": self.settings.process,
            "held_out": self.held_out,
            "seed": self.seed,
        }


def spec_of(data: object) -> LoadSpec:
    """A load spec from its parsed YAML, or refused with every reason."""
    if not isinstance(data, Mapping):
        raise SpecRefused("a load spec is a mapping")
    held = cast(Mapping[str, Any], data)
    problems: list[str] = []
    name = held.get("load")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        problems.append("load: a name in lower case")
    sources: list[SourceRef] = []
    for entry in cast(list[object], held.get("sources") or []):
        found: Mapping[str, Any] = (
            cast(Mapping[str, Any], entry) if isinstance(entry, Mapping) else {}
        )
        adapter = ADAPTER.fullmatch(str(found.get("adapter") or ""))
        if not found.get("source") or adapter is None:
            problems.append("sources: each a source and an adapter as name@version")
            continue
        sources.append(SourceRef(str(found["source"]), adapter.group(1), int(adapter.group(2))))
    if not sources:
        problems.append("sources: one or more")
    case = str(held.get("case") or "trace").strip()
    if not CASE.fullmatch(case):
        problems.append("case: trace, conversation or attribute: <name>")
    verdict: Verdict | None = None
    raw_verdict = held.get("verdict")
    if raw_verdict is not None:
        given: Mapping[str, Any] = (
            cast(Mapping[str, Any], raw_verdict) if isinstance(raw_verdict, Mapping) else {}
        )
        if not given.get("evaluation"):
            problems.append("verdict: an evaluation's name, with right labels and at_least")
        else:
            right: list[object] = given.get("right") or list(RIGHT)
            verdict = Verdict(
                str(given["evaluation"]),
                tuple(str(r).lower() for r in right),
                float(given.get("at_least", 0.5)),
            )
    departments: object = held.get("departments") or {}
    if not isinstance(departments, Mapping):
        problems.append("departments: a mapping of agent to department")
        departments = {}
    held_out = held.get("held_out", 0.5)
    if not isinstance(held_out, int | float) or not 0 <= float(held_out) < 1:
        problems.append("held_out: at least 0 and below 1")
        held_out = 0.5
    seed = held.get("seed", 0)
    if not isinstance(seed, int) or isinstance(seed, bool):
        problems.append("seed: a whole number")
        seed = 0
    if problems:
        raise SpecRefused("; ".join(problems))
    settings = Settings(
        case="attribute:" + case.split(":", 1)[1].strip() if case.startswith("attribute") else case,
        verdict=verdict,
        departments={str(k): str(v) for k, v in cast(Mapping[object, object], departments).items()},
        process=None if held.get("process") is None else str(held["process"]),
    )
    return LoadSpec(str(name), tuple(sources), settings, float(held_out), seed, dict(held))


def load_key(spec: LoadSpec, sources: Mapping[str, str], adapters: Mapping[str, str]) -> str:
    """The digest of the spec's settings, its sources' digests and its adapters' digests."""
    body = {
        "load": spec.load,
        "settings": spec.settings_json(),
        "sources": [
            {
                "source": s.source,
                "digest": sources[s.source],
                "adapter": s.adapter_id,
                "adapter_digest": adapters[s.adapter_id],
            }
            for s in spec.sources
        ],
    }
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def run_of(spec: LoadSpec, key: str) -> str:
    return f"load-{spec.load}-{key[:12]}"


def new_cases(cases: Sequence[str], partitioned: set[str]) -> list[str]:
    """The cases that have no partition yet: only they are drawn (B163.20)."""
    return [c for c in cases if c not in partitioned]
