"""Writes one response per endpoint of design note 150 §6 from control's own projections over
an export, each validated against its response model (B150.43): what the pages' recorded
responses are regenerated with.

    uv run --project apps/control python apps/control/tests/write_workbench_responses.py \\
        web/tests/fixtures/workbench/experiment web/tests/fixtures/workbench/responses \\
        --workspace examples/commerce-demo

The export is served as `habitat replay` serves it, and each file is the answer of one GET.
The file names are the recorded ones. With a workspace that has a verification policy, the
verification maps of the baseline condition and of the latest learning loop are made from the
export's logs and archives and held in memory for the run of the script, so
`verification.json` and the experiment's `people` are the projections' own; without one, the
verification change has no map to read and its file is left as it is, which the script says.
"""

import json
import sys
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient
from pydantic import BaseModel

from habitat_control.api import create_app
from habitat_control.cli import replay_workspace
from habitat_control.core.workbench import types as t
from habitat_control.core.workbench.reading import read_run
from habitat_control.shell.export import load_export
from habitat_control.shell.verification import record_map

# The session the fixture holds spans for: the second step of the shopping trip played after
# learning loop 3's adoption. Another export names its own.
TRACED_RUN = "exp-layers-commerce-workstation-layers-s2"
TRACED = "processes-after-3-0-shopping_trip-117d05-1"


def _get(client: TestClient, path: str, model: type[BaseModel]) -> BaseModel | None:
    answer = client.get(path)
    if answer.status_code == 404:
        return None
    assert answer.status_code == 200, (path, answer.status_code, answer.text)
    return model.model_validate(answer.json())


def write_responses(
    source: Path,
    out: Path,
    workspace: Path | None = None,
    *,
    run: str = TRACED_RUN,
    episode: str = TRACED,
) -> dict[str, bool]:
    """Write each endpoint's response into `out`; says which files were written."""
    held = load_export(source)
    organisation = links = policy = controls = None
    if workspace is not None:
        # The workspace's organisation, policy and controls, as a replay reads them.
        organisation, links, policy, controls = replay_workspace(workspace)
        rows = held.stores.runs.experiments()
        loops = [row.run for row in rows if row.part == "loop"]
        for name in [row.run for row in rows if row.part == "baseline"] + loops[-1:]:
            log = held.stores.runs.log(name)
            assert log is not None
            record_map(
                held.stores.reports,
                name,
                log.read(),
                held.stores.archives.read,
                workspace / "constitution",
            )
    client = TestClient(
        create_app(
            stores=held.stores,
            web_dir=None,
            telemetry=links,
            organisation=organisation,
            policy=policy,
            controls=controls,
        )
    )
    experiments = _get(client, "/api/experiments", t.ExperimentsView)
    assert isinstance(experiments, t.ExperimentsView)
    assert experiments.default is not None, "the export holds no experiment with an episode"
    name = experiments.default
    experiment = _get(client, f"/api/experiments/{name}", t.ExperimentView)
    assert isinstance(experiment, t.ExperimentView)
    log = held.stores.runs.log(run)
    assert log is not None, f"no run {run!r} in the export"
    case = read_run(run, log.read()).case_of(episode)
    assert case is not None, f"no episode {episode!r} in {run!r}"
    at = f"{quote(case, safe='')}"
    trace = _get(client, f"/api/episodes/{episode}/trace?run={run}&payload=1", t.SessionTrace)
    assert isinstance(trace, t.SessionTrace)
    span = trace.turns[0].calls[0].span if trace.turns else None
    agent = next((loop.agent for loop in experiment.loops if loop.agent), None)
    assert agent is not None, "the experiment has no learning loop"
    found: dict[str, BaseModel | None] = {
        "experiments": experiments,
        "experiment": experiment,
        "cases": _get(client, f"/api/cases?experiment={name}", t.CasesPage),
        "case": _get(client, f"/api/cases/{at}?run={run}", t.CaseDetail),
        "case-trace": _get(client, f"/api/cases/{at}/trace?run={run}", t.CaseTrace),
        "session-trace": trace,
        "call": _get(client, f"/api/episodes/{episode}/trace/{span}?run={run}", t.Call)
        if span is not None
        else None,
        "agent": _get(client, f"/api/agents/{agent}?experiment={name}", t.AgentDetail),
        "agents": _get(client, f"/api/agents?experiment={name}", t.AgentsView),
        "tools": _get(client, "/api/tools", t.ToolsView),
        "verification": _get(client, f"/api/experiments/{name}/verification", t.VerificationChange),
    }
    out.mkdir(parents=True, exist_ok=True)
    written: dict[str, bool] = {}
    for file, model in found.items():
        written[file] = model is not None
        if model is None:
            continue
        text = json.dumps(model.model_dump(mode="json"), indent=1, ensure_ascii=False)
        (out / f"{file}.json").write_text(text + "\n", encoding="utf-8")
    return written


def main(arguments: list[str]) -> int:
    workspace = None
    if "--workspace" in arguments:
        at = arguments.index("--workspace")
        workspace = Path(arguments[at + 1])
        arguments = arguments[:at] + arguments[at + 2 :]
    if len(arguments) != 2:
        print(__doc__)
        return 2
    written = write_responses(Path(arguments[0]), Path(arguments[1]), workspace)
    for file, done in written.items():
        print(f"{'wrote' if done else 'left '} {file}.json" + ("" if done else " (no answer)"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
