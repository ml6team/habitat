# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""The two demos: a recorded experiment, and the simulated organisation on the stub model.

    uv run --script scripts/demo.py recorded   # or: make demo
    uv run --script scripts/demo.py live       # or: make demo-live

Neither needs a model, a key or Docker. `recorded` serves an export that is in the repository:
a baseline condition and four learning loops played by open-weight models. `live` plays the
simulation: the stub answers every model role with scripted lines, so it checks the mechanics
(journeys visit by visit, handover notes, the baseline condition, the page), not how good any
agent is. It fetches τ-bench if it is absent, starts the stub and the services on a fresh data
directory (`runs/demo`, removed first), then serves the page until Ctrl-C and stops what it
started.
"""

import contextlib
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "runs" / "demo"
WORKSPACE = "examples/commerce-demo"
STUB_PORT = 18690
PAGE_PORT = 8095
STUB_LATENCY = "0.05:0.2"  # seconds per stub call: quick, still concurrent
RECORDED = "web/tests/fixtures/workbench/experiment"
BASELINE = "commerce-demo"
NOTE = "make demo-live: the commerce-demo environment on the stub model"
PROFILE = ("--profile", "stub", "--direct")


def step(text: str) -> None:
    print(f"== {time.strftime('%H:%M:%S')} {text}", flush=True)


def environment() -> dict[str, str]:
    # `uv run --script` sets VIRTUAL_ENV for this script; the projects have their own.
    inherited = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    return {
        **inherited,
        "HABITAT_DATA_DIR": str(DATA),
        "FAKE_LLM_BASE_URL": f"http://127.0.0.1:{STUB_PORT}/v1",
    }


def habitat(*args: str) -> None:
    command = ["uv", "run", "--frozen", "--project", "apps/control", "habitat", *args]
    subprocess.run(command, cwd=REPO, env=environment(), check=True)


def listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def build_page() -> None:
    if not (REPO / "web" / "out" / "index.html").is_file():
        step("building the page (once)")
        subprocess.run(["make", "web-install", "web-build"], cwd=REPO, check=True)


def recorded() -> None:
    build_page()
    step(f"a recorded experiment on http://127.0.0.1:{PAGE_PORT} (Ctrl-C to stop)")
    with contextlib.suppress(KeyboardInterrupt):
        habitat("replay", RECORDED, "--port", str(PAGE_PORT), "--workspace", WORKSPACE)


def prepare() -> None:
    if not (REPO / ".vendor" / "tau2-bench").is_dir():
        step("fetching τ-bench (once, about 1 GB)")
        subprocess.run(["make", "tau"], cwd=REPO, check=True)
    build_page()
    if DATA.exists():
        # An earlier demo that was not stopped left its services running, and their registry
        # is in DATA: stop them before it goes, or their ports refuse this demo's services.
        subprocess.run(
            ["uv", "run", "--frozen", "--project", "apps/control", "habitat", "down"],
            cwd=REPO, env=environment(), check=False,
        )  # fmt: skip
        shutil.rmtree(DATA)
    DATA.mkdir(parents=True)


def start_stub() -> subprocess.Popen[bytes]:
    if listening(STUB_PORT):
        sys.exit(f"port {STUB_PORT} is in use: stop the other stub first")
    step(f"stub model on 127.0.0.1:{STUB_PORT}")
    command = ["uv", "run", "--frozen", "--project", "apps/stub", "habitat-stub", "serve",
               "--port", str(STUB_PORT), "--latency", STUB_LATENCY]  # fmt: skip
    log = (DATA / "stub.log").open("wb")
    stub = subprocess.Popen(
        command, cwd=REPO, env=environment(), stdout=log, stderr=subprocess.STDOUT
    )
    for _ in range(120):
        if listening(STUB_PORT):
            return stub
        time.sleep(0.5)
    stub.terminate()
    sys.exit(f"the stub did not start; see {DATA / 'stub.log'}")


def live() -> None:
    prepare()
    stub = start_stub()
    try:
        step("services (env, rollout, grader)")
        habitat("up", "--workspace", WORKSPACE)
        step("one journey, visit by visit")
        habitat("journey", *PROFILE, "--run", "demo-journey")
        step("the baseline condition: adopt, then measure")
        habitat("baseline", "adopt", BASELINE, "--reason", "new_scan", "--note", NOTE, *PROFILE)
        habitat("baseline", "measure", BASELINE, "--budget", "5", "--terminal", *PROFILE)
        step(f"the page on http://127.0.0.1:{PAGE_PORT} (Ctrl-C to stop)")
        habitat("orchestrate", "--serve", "--port", str(PAGE_PORT), "--workspace", WORKSPACE)
    except KeyboardInterrupt:
        pass
    finally:
        step("stopping the services and the stub")
        subprocess.run(
            ["uv", "run", "--frozen", "--project", "apps/control", "habitat", "down"],
            cwd=REPO, env=environment(), check=False,
        )  # fmt: skip
        stub.terminate()


if __name__ == "__main__":
    demos = {"recorded": recorded, "live": live}
    chosen = demos.get(sys.argv[1] if len(sys.argv) == 2 else "")
    if chosen is None:
        sys.exit(f"usage: demo.py {'|'.join(demos)}")
    try:
        chosen()
    except subprocess.CalledProcessError as error:
        sys.exit(f"the demo stopped: `{' '.join(error.cmd)}` failed; its reason is above")
