"""The stub gate (design notes 068, 069 and 071): a full gate against the stub, measured
against the speed arithmetic. Nightly in spirit; never part of `make check`.

    make stub-gate                                   # 1 to 3 s a stub call, 5% 429s
    make stub-gate STUB_LATENCY=0.2:0.6              # faster, and the report says so

It starts the stub and the native services on their own ports, seeds the agent on the
`stub` profile, proposes a harness candidate, runs `habitat gate --full --defer` (the
validation pairs in control, then the sealed set in the grader, both at the backend's
slots), and writes a report beside the run: episodes, slots, throttled calls and retries,
the measured wall-clock against the predicted one, and the token cost of every episode.
It proves plumbing only: nothing here is a speed, quality or cost claim about real models.
It runs in the control app's environment, so the arithmetic is Habitat's own
(`habitat_core.pacing`) and the archives are read as the values they are.
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from habitat_control.shell.pacing import agent_backends, narrowest
from habitat_core.episodes import EpisodeArchive
from habitat_core.pacing import Pacing, expected_wait, plain_waves, ramped_waves
from habitat_sdk.workspace import load_workspace

REPO = Path(__file__).resolve().parents[1]
HABITAT = ["uv", "run", "--frozen", "--project", str(REPO / "apps" / "control"), "habitat"]
SUMMARY = "The stub gate against the speed arithmetic (design notes 068, 069, 071)."


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=SUMMARY)
    parser.add_argument("--workspace", type=Path, default=REPO / "examples" / "commerce-demo")
    parser.add_argument("--agent", default="ava")
    parser.add_argument("--data", type=Path, default=REPO / "runs" / "stub-gate")
    parser.add_argument("--run", default="stub-gate")
    parser.add_argument("--latency", default="1:3", help="LOW:HIGH seconds per stub call")
    parser.add_argument("--throttle", type=float, default=0.05, help="share of calls answered 429")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--port-base", type=int, default=18600)
    parser.add_argument("--stub-port", type=int, default=18690)
    parser.add_argument("--settings", default='{"max_steps": 30}', help="the harness candidate")
    parser.add_argument(
        "--grader-workers", type=int, default=3, help="processes that grade (0: in the grader)"
    )
    parser.add_argument("--keep", action="store_true", help="leave the services running")
    return parser.parse_args()


def environment(args: argparse.Namespace) -> dict[str, str]:
    return {
        **{k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"},
        "HABITAT_DATA_DIR": str(args.data),
        "HABITAT_PORT_BASE": str(args.port_base),
        "FAKE_LLM_BASE_URL": f"http://127.0.0.1:{args.stub_port}/v1",
        "PYTHON_DOTENV_DISABLED": "1",
        # Note 069: a replay is CPU work; one grading process bounds the episodes per second.
        "HABITAT_GRADER_WORKERS": str(args.grader_workers),
    }


def run(command: list[str], env: dict[str, str]) -> str:
    shown = command[len(HABITAT) - 1 :] if command[: len(HABITAT)] == HABITAT else command
    print("$", " ".join(shown), flush=True)
    done = subprocess.run(command, cwd=REPO, env=env, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        print(done.stdout[-3000:], done.stderr[-3000:], sep="\n", file=sys.stderr)
        raise SystemExit(f"failed ({done.returncode}): {' '.join(shown)}")
    return done.stdout


def get_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.loads(response.read())


def wait_healthy(url: str, seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            get_json(f"{url}/healthz")
            return
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"{url} did not answer")


def first_train_task(workspace: Path, department: str) -> str:
    lock = json.loads((workspace / "constitution" / "splits.lock.json").read_text())
    return str(lock["departments"][department]["train"][0])


def events(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def archives(directory: Path) -> list[EpisodeArchive]:
    return [
        EpisodeArchive.model_validate_json(p.read_text()) for p in sorted(directory.glob("*.json"))
    ]


def stub_pacing(workspace: Path, agent: str) -> Pacing:
    """The pacing the gate's episodes ran at: the narrowest of the agent's backends."""
    loaded = load_workspace(workspace)
    if isinstance(loaded, tuple):
        raise SystemExit("; ".join(p.render() for p in loaded))
    found = narrowest(loaded, agent_backends(loaded, "stub", agent))
    return found if found is not None else Pacing(slots=1, ramp_from=1)


def row(name: str, value: object) -> str:
    return f"| {name} | {value} |"


def report(args: argparse.Namespace, wall: float, stats: Any) -> str:
    log = events(args.data / args.run / "events.jsonl")
    validation = [
        a
        for a in archives(args.data / args.run / "trajectories")
        if a.record.task.split == "validation"
    ]
    sealed = archives(args.data / "sealed")
    starts = [
        e["at"]
        for e in log
        if e["payload"]["type"] == "EpisodeStarted" and e["payload"].get("split") == "validation"
    ]
    decided = [e for e in log if e["payload"]["type"] == "GateDecided"][-1]
    pacing = stub_pacing(args.workspace, args.agent)
    models = stats["models"]
    calls = sum(m["calls"] for m in models.values())
    throttled = sum(m["throttled"] for m in models.values())
    latency = sum(m["latency_seconds"] for m in models.values()) / max(1, calls)
    episodes = validation + sealed
    per_episode = calls / max(1, len(episodes))
    backoff = expected_wait(pacing.backoff, args.throttle)
    predicted = per_episode * (latency + backoff)
    phases = (len(validation), len(sealed))
    plain = sum(plain_waves(n, pacing.slots) for n in phases)
    ramped = sum(ramped_waves(n, pacing) for n in phases)
    measured = [a.seconds for a in episodes if a.seconds is not None]
    mean = sum(measured) / max(1, len(measured))

    def phase_mean(found: list[EpisodeArchive]) -> float:
        times = [a.seconds for a in found if a.seconds is not None]
        return sum(times) / max(1, len(times))

    # The same arithmetic fed the measured episode time of each phase (note 071).
    from_measured = sum(
        ramped_waves(len(found), pacing) * phase_mean(found) for found in (validation, sealed)
    )
    usage = [u for a in episodes for u in (a.summary.usage if a.summary else ())]
    retries = sum(u.throttled or 0 for u in usage)
    waited = sum(u.waited or 0.0 for u in usage)
    costs = [a.cost_usd for a in episodes]
    priced = [c for c in costs if c is not None]
    reasons = "; ".join(f"{r['rule']} {r['verdict']}" for r in decided["payload"]["reasons"])
    lines = [
        f"# Stub gate, {time.strftime('%Y-%m-%d %H:%M %Z')}",
        "",
        "The stub proves plumbing only: no speed, quality or cost claim about real models.",
        "",
        "| Measure | Value |",
        "|---|---|",
        row(
            "Episodes",
            f"{len(episodes)} ({len(validation)} validation in control, "
            f"{len(sealed)} sealed in the grader)",
        ),
        row("Slots", f"{pacing.slots} per process, ramping from {pacing.start}"),
        row("Grading processes", args.grader_workers or "1 (in the grader)"),
        row("Stub latency", f"{args.latency} s a call (mean served {latency:.2f} s)"),
        row("Throttle rate", f"{args.throttle:.0%} of calls"),
        row("Model calls answered", f"{calls} ({per_episode:.1f} per episode)"),
        row("Calls answered 429 (the stub's ledger)", throttled),
        row(
            "Throttled answers retried by the rollout (agent roles)",
            f"{retries}, {waited:.0f} s waited in backoff in all",
        ),
        row(
            "Episode time, predicted (calls x (mean latency + expected backoff))",
            f"{predicted:.1f} s ({per_episode:.1f} x ({latency:.2f} + {backoff:.3f}) s)",
        ),
        row("Episode time, measured mean (session open to close)", f"{mean:.1f} s"),
        row("Waves, the speed arithmetic (episodes / slots, per phase)", plain),
        row("Waves with the ramp", ramped),
        row("Wall-clock predicted, plain", f"{plain * predicted / 60:.1f} min"),
        row("Wall-clock predicted, with the ramp", f"{ramped * predicted / 60:.1f} min"),
        row(
            "Wall-clock predicted from each phase's measured episode time, with the ramp",
            f"{from_measured / 60:.1f} min (validation {phase_mean(validation):.1f} s, "
            f"sealed {phase_mean(sealed):.1f} s an episode)",
        ),
        row("Wall-clock measured (the gate command)", f"{wall / 60:.1f} min"),
        row("Gate in the log", f"first validation start {min(starts)}, decision {decided['at']}"),
        row("Decision", f"{decided['payload']['outcome']}: {reasons}"),
        row(
            "Token cost per episode",
            f"{len(priced)} of {len(costs)} priced; mean ${sum(priced) / max(1, len(priced)):.6f},"
            f" total ${sum(priced):.4f} (the stub priced as the Fast models)",
        ),
        "",
        "Calls per stub model (the provider-side ledger):",
        "",
        "| Model | Calls | 429s | Input | Cached input | Output | Mean latency |",
        "|---|---|---|---|---|---|---|",
        *(
            f"| {name} | {m['calls']} | {m['throttled']} | {m['input_tokens']:,} | "
            f"{m['cached_input_tokens']:,} | {m['output_tokens']:,} | "
            f"{m['latency_seconds'] / max(1, m['calls']):.2f} s |"
            for name, m in sorted(models.items())
        ),
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    args = arguments()
    args.data = args.data.resolve()
    args.workspace = args.workspace.resolve()
    if (args.data / args.run).exists():
        raise SystemExit(f"{args.data / args.run} exists: pass another --run or --data")
    args.data.mkdir(parents=True, exist_ok=True)
    env = environment(args)
    stub = subprocess.Popen(
        [
            "uv", "run", "--frozen", "--project", str(REPO / "apps" / "stub"), "habitat-stub",
            "serve", "--port", str(args.stub_port), "--latency", args.latency,
            "--throttle", str(args.throttle), "--seed", str(args.seed),
        ],
        cwd=REPO, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )  # fmt: skip
    stub_url = f"http://127.0.0.1:{args.stub_port}"
    try:
        wait_healthy(stub_url)
        run([*HABITAT, "up", "--workspace", str(args.workspace)], env)
        workspace = ["--workspace", str(args.workspace)]
        models = ["--profile", "stub", "--direct", "--run", args.run]
        task = first_train_task(args.workspace, "retail")
        print(run([*HABITAT, "episode", *workspace, "--department", "retail", "--task", task,
                   "--agent", args.agent, *models], env))  # fmt: skip
        print(run([*HABITAT, "harness", "propose", *workspace, "--agent", args.agent,
                   "--settings", args.settings, "--run", args.run], env))  # fmt: skip
        started = time.monotonic()
        print(run([*HABITAT, "gate", *workspace, "--agent", args.agent, "--layer", "harness",
                   "--full", "--defer", *models], env)[-3000:])  # fmt: skip
        wall = time.monotonic() - started
        stats = get_json(f"{stub_url}/stats")
        text = report(args, wall, stats)
        spend = run([*HABITAT, "spend", *workspace, "--run", args.run, "--sealed",
                     str(args.data / "sealed"), "--profile", "stub"], env)  # fmt: skip
        text += "\nSpend per role (validation and sealed archives, the rollout's usage):\n\n```\n"
        text += spend + "```\n"
        (args.data / args.run / "stub-gate.md").write_text(text)
        (args.data / args.run / "stub-stats.json").write_text(json.dumps(stats, indent=2))
        print(text)
    finally:
        if not args.keep:
            subprocess.run([*HABITAT, "down"], cwd=REPO, env=env, check=False)
            stub.terminate()
            stub.wait(timeout=30)


if __name__ == "__main__":
    main()
