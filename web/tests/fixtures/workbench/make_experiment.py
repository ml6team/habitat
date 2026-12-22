"""Lays out the workbench's recorded fixture (design note 150, the overnight build's step 0):
an export in format 1 of the commerce demo's baseline condition and its first four learning
loops (three that adopted, one that did not), with the open spans of one short episode.

    uv run --project apps/control python web/tests/fixtures/workbench/make_experiment.py \
        --source <a copy of the data volume's run directories> \
        --spans <the collector's span lines that mention the episode>

The source is a read-only copy of a stack's control volume (`docker cp`), and the span lines
are taken read-only from the span files through a throwaway container (`grep` for the
episode's id and its env session). Everything in it is τ-bench data and model output. Spans
marked sealed are dropped, as are spans of other episodes that shared a batch. Archives are
kept for the episodes the pages show (every visit of a run of the processes, and the baseline
condition's) and for every episode of two loops, to keep the fixture under 6 MB.
"""

import argparse
import json
import shutil
from pathlib import Path

from habitat_control.shell.export import (
    ARCHIVES,
    ARTEFACTS,
    BASELINES,
    EVENTS,
    MANIFEST,
    REPORT_FILES,
    REPORTS,
    RUNS,
    SPANS,
    Counts,
    Manifest,
    load_export,
)
from habitat_core.canonical import canonical_json
from habitat_core.events import ArtefactRegistered, EpisodeGraded, ScenariosRan
from habitat_core.jsonl import Loaded, load
from habitat_core.trace_record import derive, is_sealed, otlp_export, spans_of

HERE = Path(__file__).parent
OUT = HERE / "experiment"
EXPERIMENT = "layers-commerce-workstation"
BASELINE = "baseline-commerce-demo-v1"
LOOPS = tuple(f"exp-{EXPERIMENT}-layers-s{seed}" for seed in range(4))
# The loops whose every episode keeps its archive: one that adopted and the one that did not.
WHOLE = (LOOPS[0], LOOPS[3])
EPISODE_RUN = LOOPS[2]
EPISODE = "processes-after-3-0-shopping_trip-117d05-1"
SESSION = "b67d38d1588d413cb0c337ec46681a4d"
LIMIT_BYTES = 6_000_000


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--spans", type=Path, required=True)
    args = parser.parse_args()
    source: Path = args.source
    if OUT.exists():
        shutil.rmtree(OUT)
    events = archives = artefacts = 0
    wanted_artefacts: set[str] = set()
    for run in (BASELINE, *LOOPS):
        text = (source / run / EVENTS).read_text(encoding="utf-8")
        loaded = load(text)
        assert isinstance(loaded, Loaded), run
        target = OUT / RUNS / run
        target.mkdir(parents=True)
        (target / EVENTS).write_text(text, encoding="utf-8")
        events += len(loaded.log)
        shown = {
            visit.episode
            for e in loaded.log
            if isinstance(e.payload, ScenariosRan)
            for journey in e.payload.journeys
            for visit in journey.visits
            if visit.run == run and visit.episode
        }
        for envelope in loaded.log:
            payload = envelope.payload
            if isinstance(payload, ArtefactRegistered):
                wanted_artefacts.add(payload.artefact_id)
            keep = run == BASELINE or run in WHOLE
            if isinstance(payload, EpisodeGraded) and (keep or payload.episode_id in shown):
                name = payload.trajectory.removeprefix("sha256:") + ".json"
                held = source / run / "trajectories" / name
                if held.is_file():
                    (OUT / ARCHIVES).mkdir(exist_ok=True)
                    shutil.copyfile(held, OUT / ARCHIVES / name)
                    archives += 1
        for _, _, exported, in_volume in REPORT_FILES:
            if (source / run / in_volume).is_file():
                (target / REPORTS).mkdir(exist_ok=True)
                shutil.copyfile(source / run / in_volume, target / REPORTS / exported)
    for artefact in sorted(wanted_artefacts):
        name = artefact.removeprefix("sha256:") + ".json"
        if (source / ARTEFACTS / name).is_file():
            (OUT / ARTEFACTS).mkdir(exist_ok=True)
            shutil.copyfile(source / ARTEFACTS / name, OUT / ARTEFACTS / name)
            artefacts += 1
    if (source / BASELINES / EVENTS).is_file():
        (OUT / BASELINES).mkdir()
        shutil.copyfile(source / BASELINES / EVENTS, OUT / BASELINES / EVENTS)
    kept = []
    for line in args.spans.read_text(encoding="utf-8").splitlines():
        for span in spans_of(json.loads(line)):
            found = derive(span)
            mine = found.episode == EPISODE or f'"{SESSION}"' in json.dumps(span.attributes)
            if mine and not is_sealed(span) and found.call in ("model", "tool"):
                kept.append(span)
    kept.sort(key=lambda s: (s.start_time_unix_nano, s.span_id))
    lines = [canonical_json(otlp_export(kept[n : n + 8])) for n in range(0, len(kept), 8)]
    (OUT / RUNS / EPISODE_RUN / SPANS).write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest = Manifest(
        experiment=EXPERIMENT,
        runs=(BASELINE, *LOOPS),
        counts=Counts(events=events, archives=archives, artefacts=artefacts, spans=len(kept)),
        spans=True,
    )
    (OUT / MANIFEST).write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")
    size = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    assert size < LIMIT_BYTES, f"the fixture is {size} bytes"
    loaded = load_export(OUT)
    assert loaded.stores.recorded
    print(f"wrote {OUT.name}: {manifest.counts}, {size} bytes")


if __name__ == "__main__":
    main()
