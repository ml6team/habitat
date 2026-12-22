"""The env runtime under parallel sessions (design note 090): recorded episodes replayed
against one env runtime, many sessions at once, with the stub as the customer.

    uv run --frozen --project apps/control python scripts/env_bench.py \\
        --archives runs/stub-gate/stub-gate/trajectories runs/stub-gate/sealed --sessions 32

It starts the stub and an env runtime from `--tree` (default: this checkout) on their own
ports, then plays each recorded episode's agent side as the rollout did: it opens the session
(the stub's customer speaks first), waits a seeded think time where the agent's model would
answer, makes each recorded agent tool call over MCP and says each recorded agent message,
and closes the session. It reports how long session opens, tool calls, customer turns and
closes take, the episode time, and the env runtime's CPU seconds and garbage collection, and
it checks that every replayed record equals the recorded one: the same transcript, call log,
digests and chain. With `--profile` the env runtime runs under yappi (CPU clock, all threads).
It measures the env runtime only: nothing here is a claim about real models.
"""

import argparse
import asyncio
import contextlib
import json
import os
import random
import secrets
import signal
import statistics
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from habitat_control.core.endpoints import endpoint
from habitat_core.episodes import EpisodeArchive, EpisodeRecord
from habitat_core.pacing import wait
from habitat_sdk.workspace import load_workspace
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

REPO = Path(__file__).resolve().parents[1]
SUMMARY = "The env runtime under parallel sessions, replaying recorded episodes (note 090)."
GREETING_TURNS = 1

# Runs inside the env runtime's own environment: uvicorn, garbage-collection timings, the
# process's CPU time, and yappi when asked. Written to files the bench reads afterwards.
SERVER = r"""
import gc, json, os, resource, signal, sys, time
import uvicorn
out = os.environ["BENCH_OUT"]
profiled = os.environ.get("BENCH_PROFILE") == "1"
counts, seconds, started = [0, 0, 0], [0.0, 0.0, 0.0], {}
longest, baseline = [0.0], [0.0]
def cpu():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return usage.ru_utime + usage.ru_stime
def timing(phase, info):
    generation = info["generation"]
    if phase == "start":
        started[generation] = time.perf_counter()
        return
    spent = time.perf_counter() - started.pop(generation, time.perf_counter())
    counts[generation] += 1
    seconds[generation] += spent
    longest[0] = max(longest[0], spent)
gc.callbacks.append(timing)
if profiled:
    import yappi
    yappi.set_clock_type("cpu")
    yappi.start()
def measure(*_):
    # The bench's episodes start: what start-up cost is left out of every number.
    counts[:], seconds[:], longest[0], baseline[0] = [0, 0, 0], [0.0, 0.0, 0.0], 0.0, cpu()
    if profiled:
        yappi.clear_stats()
signal.signal(signal.SIGUSR1, measure)
with open(out + ".pid", "w") as f:
    f.write(str(os.getpid()))
# A garbage-collection experiment, applied to the runtime as it starts (note 090).
thresholds = os.environ.get("BENCH_GC_THRESHOLDS", "")
if thresholds:
    gc.set_threshold(*(int(t) for t in thresholds.split(",")))
from habitat_env.api import create_app_from_environ
app = create_app_from_environ()
if os.environ.get("BENCH_GC_FREEZE") == "1":
    gc.freeze()
config = uvicorn.Config(
    app, host="127.0.0.1", port=int(os.environ["BENCH_PORT"]), log_level="warning",
    timeout_keep_alive=120,
)
server = uvicorn.Server(config)
try:
    server.run()
except KeyboardInterrupt:  # the bench interrupts the process group: uv and this process
    pass
usage = resource.getrusage(resource.RUSAGE_SELF)
report = {
    "cpu_seconds": cpu() - baseline[0], "max_rss_mb": usage.ru_maxrss / 2**20,
    "gc_counts": counts, "gc_seconds": seconds, "gc_longest": longest[0],
}
with open(out + ".process.json", "w") as f:
    json.dump(report, f)
if profiled:
    yappi.stop()
    stats = yappi.get_func_stats()
    stats.save(out + ".pstat", type="pstat")
    columns = {0: ("name", 90), 1: ("ncall", 12), 2: ("tsub", 10), 3: ("ttot", 10), 4: ("tavg", 10)}
    with open(out + ".functions.txt", "w") as f:
        f.write("By own time (tsub)\n")
        stats.sort("tsub").print_all(out=f, columns=columns)
    with open(out + ".inclusive.txt", "w") as f:
        f.write("By inclusive time (ttot)\n")
        stats.sort("ttot").print_all(out=f, columns=columns)
"""


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=SUMMARY)
    parser.add_argument("--archives", type=Path, nargs="+", required=True)
    parser.add_argument("--tree", type=Path, default=REPO, help="the checkout whose env runs")
    parser.add_argument("--workspace", default="examples/commerce-demo", help="within the tree")
    parser.add_argument("--sessions", type=int, default=32)
    parser.add_argument("--episodes", type=int, default=0, help="0: every archive")
    parser.add_argument("--think", default="1:3", help="LOW:HIGH seconds the agent's model takes")
    parser.add_argument("--latency", default="1:3", help="LOW:HIGH seconds per stub call")
    parser.add_argument("--throttle", type=float, default=0.05, help="share of calls answered 429")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--port", type=int, default=18981)
    parser.add_argument("--stub-port", type=int, default=18991)
    parser.add_argument("--profile", action="store_true", help="run the env runtime under yappi")
    parser.add_argument("--gc-thresholds", default="", help="an experiment: gc.set_threshold(...)")
    parser.add_argument("--gc-freeze", action="store_true", help="an experiment: gc.freeze()")
    parser.add_argument("--out", type=Path, required=True, help="a new directory for results")
    parser.add_argument("--label", default="", help="a name for this run in the report")
    return parser.parse_args()


def span(text: str) -> tuple[float, float]:
    low, high = text.split(":")
    return float(low), float(high)


def get_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.loads(response.read())


def wait_healthy(url: str, seconds: float = 180) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            get_json(f"{url}/healthz")
            return
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"{url} did not answer")


def load_archives(directories: list[Path]) -> list[EpisodeArchive]:
    found = [p for d in directories for p in sorted(d.glob("*.json"))]
    return [EpisodeArchive.model_validate_json(p.read_text()) for p in found]


def comparable(record: EpisodeRecord) -> dict[str, Any]:
    """What must be equal between a recorded episode and its replay: everything but the
    session's random id."""
    return record.model_dump(mode="json", exclude={"session_id"})


@dataclass
class Timings:
    opens: list[float] = field(default_factory=list[float])
    tools: list[float] = field(default_factory=list[float])
    turns: list[float] = field(default_factory=list[float])
    closes: list[float] = field(default_factory=list[float])
    episodes: list[float] = field(default_factory=list[float])
    same: int = 0
    different: list[str] = field(default_factory=list[str])


async def play(
    archive: EpisodeArchive,
    index: int,
    *,
    env_url: str,
    token: str,
    customer: dict[str, Any],
    think: tuple[float, float],
    seed: int,
    timings: Timings,
) -> None:
    record = archive.record
    rng = random.Random(f"{seed}:{index}")
    department = record.task.department
    request = {
        "department": department,
        "task_id": record.task.id,
        "seed": record.seed,
        "counterpart": "simulator",
        "customer_model": customer,
    }
    timeout = httpx.Timeout(connect=10, read=900, write=60, pool=10)
    async with httpx.AsyncClient(timeout=timeout) as http:
        # The triage call, before the first resolve step (the stub's script makes one).
        await asyncio.sleep(rng.uniform(*think))
        started = time.perf_counter()
        response = await http.post(
            f"{env_url}/sessions", json=request, headers={"Habitat-Sealed-Token": token}
        )
        response.raise_for_status()
        timings.opens.append(time.perf_counter() - started)
        session = response.json()["session_id"]
        transport = streamable_http_client(
            f"{env_url}/mcp/{department}", http_client=create_mcp_http_client()
        )
        async with Client(transport) as mcp:  # type: ignore[arg-type]
            for turn in record.transcript[GREETING_TURNS:]:
                if turn.kind == "call" and turn.side == "agent":
                    await asyncio.sleep(rng.uniform(*think))
                    begun = time.perf_counter()
                    await mcp.call_tool(
                        turn.name,
                        dict(turn.arguments),
                        meta={"habitat/session": session},  # type: ignore[typeddict-item]
                    )
                    timings.tools.append(time.perf_counter() - begun)
                elif turn.kind == "message" and turn.role == "agent":
                    await asyncio.sleep(rng.uniform(*think))
                    begun = time.perf_counter()
                    said = await http.post(
                        f"{env_url}/sessions/{session}/say", json={"content": turn.content}
                    )
                    said.raise_for_status()
                    timings.turns.append(time.perf_counter() - begun)
                    if said.json()["ended"]:
                        break
        begun = time.perf_counter()
        closed = await http.post(
            f"{env_url}/sessions/{session}/close", json={"reason": "agent_closed"}
        )
        closed.raise_for_status()
        now = time.perf_counter()
        timings.closes.append(now - begun)
        timings.episodes.append(now - started)
    replayed = EpisodeRecord.model_validate(closed.json())
    if comparable(replayed) == comparable(record):
        timings.same += 1
    else:
        timings.different.append(f"{department}/{record.task.id} seed {record.seed}")


def describe(values: list[float]) -> dict[str, float]:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(values),
        "mean": statistics.fmean(values),
        "p50": ordered[len(ordered) // 2],
        "p95": ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))],
        "max": ordered[-1],
    }


def customer_endpoint(tree: Path, workspace: str, stub_url: str) -> dict[str, Any]:
    """The customer's endpoint as control resolves it for a direct `stub` episode."""
    loaded = load_workspace(tree / workspace)
    if isinstance(loaded, tuple):
        raise SystemExit("; ".join(p.render() for p in loaded))
    found = endpoint(
        loaded, profile="stub", role="customer.retail", transport="direct", gateway_url=None,
        keys={}, environ={"FAKE_LLM_BASE_URL": f"{stub_url}/v1"},
    )  # fmt: skip
    if not hasattr(found, "model_dump"):
        raise SystemExit(f"no customer endpoint: {found}")
    return found.model_dump(mode="json")  # type: ignore[union-attr]


async def run_all(
    archives: list[EpisodeArchive], args: argparse.Namespace, customer: dict[str, Any], token: str
) -> tuple[Timings, float]:
    timings = Timings()
    slots = asyncio.Semaphore(args.sessions)
    env_url = f"http://127.0.0.1:{args.port}"

    async def one(index: int, archive: EpisodeArchive) -> None:
        async with slots:
            for attempt in range(1, 4):
                try:
                    await play(
                        archive, index, env_url=env_url, token=token, customer=customer,
                        think=span(args.think), seed=args.seed, timings=timings,
                    )  # fmt: skip
                    return
                except (httpx.HTTPError, OSError) as error:
                    print(f"episode {index} attempt {attempt}: {error!r}", file=sys.stderr)
                    await asyncio.sleep(wait(customer_backoff(customer), attempt, 0.5))
            timings.different.append(f"episode {index}: failed")

    started = time.perf_counter()
    await asyncio.gather(*(one(i, a) for i, a in enumerate(archives)))
    return timings, time.perf_counter() - started


def customer_backoff(customer: dict[str, Any]) -> Any:
    from habitat_core.pacing import Backoff

    retry = customer.get("retry")
    return Backoff.model_validate(retry) if retry else Backoff()


def report(args: argparse.Namespace, timings: Timings, wall: float, process: dict[str, Any]) -> str:
    episodes = len(timings.episodes)
    rows = [
        ("Session open (the customer's first turn included)", describe(timings.opens)),
        ("Customer turn (an agent message and the customer's answer)", describe(timings.turns)),
        ("Agent tool call over MCP", describe(timings.tools)),
        ("Session close (the record's self-check included)", describe(timings.closes)),
        ("Episode (open to close)", describe(timings.episodes)),
    ]
    lines = [
        f"# Env bench {args.label or ''}".rstrip(),
        "",
        f"Tree `{args.tree}`, {args.sessions} sessions at once, {episodes} episodes, think "
        f"{args.think} s, stub {args.latency} s with {args.throttle:.0%} answered 429"
        + (f", gc thresholds {args.gc_thresholds}" if args.gc_thresholds else "")
        + (", gc frozen after start-up" if args.gc_freeze else "")
        + ".",
        "",
        "| Operation | n | Mean s | p50 s | p95 s | Max s |",
        "|---|---|---|---|---|---|",
        *(
            f"| {name} | {d['n']} | {d.get('mean', 0):.3f} | {d.get('p50', 0):.3f} | "
            f"{d.get('p95', 0):.3f} | {d.get('max', 0):.3f} |"
            for name, d in rows
        ),
        "",
        f"Wall-clock {wall:.1f} s. Env runtime: {process.get('cpu_seconds', 0):.1f} CPU s "
        f"({process.get('cpu_seconds', 0) / max(1, episodes):.3f} per episode), "
        f"peak RSS {process.get('max_rss_mb', 0):.0f} MB, garbage collections "
        f"{process.get('gc_counts')} taking {[round(s, 2) for s in process.get('gc_seconds', [])]}"
        f" s (longest {process.get('gc_longest', 0):.3f} s).",
        "",
        f"Replayed records equal to the recorded ones: {timings.same} of {episodes}"
        + (f"; different: {', '.join(timings.different[:20])}" if timings.different else ""),
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    args = arguments()
    args.tree = args.tree.resolve()
    args.out = args.out.resolve()
    if args.out.exists():
        raise SystemExit(f"{args.out} exists: pass a new --out")
    args.out.mkdir(parents=True)
    archives = load_archives(args.archives)
    if args.episodes:
        archives = archives[: args.episodes]
    token = secrets.token_urlsafe(16)
    base = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    stub = subprocess.Popen(
        [
            "uv", "run", "--frozen", "--project", str(REPO / "apps" / "stub"), "habitat-stub",
            "serve", "--port", str(args.stub_port), "--latency", args.latency,
            "--throttle", str(args.throttle), "--seed", str(args.seed),
        ],
        cwd=REPO, env=base, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
        start_new_session=True,
    )  # fmt: skip
    stub_url = f"http://127.0.0.1:{args.stub_port}"
    vendored = REPO / ".vendor" / "tau2-bench" / "data"
    env_vars = {
        **base,
        "HABITAT_WORKSPACE": str(args.tree / args.workspace),
        "HABITAT_SEALED_TOKEN": token,
        "PYTHON_DOTENV_DISABLED": "1",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        "PYTHONHASHSEED": "0",
        "TAU2_DATA_DIR": base.get("TAU2_DATA_DIR", str(vendored)),
        "BENCH_OUT": str(args.out / "env"),
        "BENCH_PORT": str(args.port),
        "BENCH_PROFILE": "1" if args.profile else "0",
        "BENCH_GC_THRESHOLDS": args.gc_thresholds,
        "BENCH_GC_FREEZE": "1" if args.gc_freeze else "0",
    }
    extra = ["--with", "yappi"] if args.profile else []
    with (args.out / "env.log").open("wb") as log:
        env = subprocess.Popen(
            ["uv", "run", "--frozen", "--project", str(args.tree / "apps" / "env"), *extra,
             "python", "-c", SERVER],
            cwd=args.tree, env=env_vars, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,
        )  # fmt: skip
    try:
        wait_healthy(stub_url)
        wait_healthy(f"http://127.0.0.1:{args.port}")
        pid = int((args.out / "env.pid").read_text())
        os.kill(pid, signal.SIGUSR1)
        customer = customer_endpoint(args.tree, args.workspace, stub_url)
        timings, wall = asyncio.run(run_all(archives, args, customer, token))
    finally:
        for process in (env, stub):
            with contextlib.suppress(OSError):  # it already stopped
                os.killpg(process.pid, signal.SIGINT)
        env.wait(timeout=120)
        stub.wait(timeout=30)
    found = args.out / "env.process.json"
    process = json.loads(found.read_text()) if found.is_file() else {}
    text = report(args, timings, wall, process)
    (args.out / "bench.md").write_text(text)
    (args.out / "bench.json").write_text(
        json.dumps(
            {
                "label": args.label,
                "tree": str(args.tree),
                "sessions": args.sessions,
                "wall": wall,
                "process": process,
                "opens": timings.opens,
                "turns": timings.turns,
                "tools": timings.tools,
                "closes": timings.closes,
                "episodes": timings.episodes,
                "same": timings.same,
                "different": timings.different,
            },
            indent=1,
        )
    )
    print(text)


if __name__ == "__main__":
    main()
