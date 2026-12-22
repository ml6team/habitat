# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright==1.63.0", "pillow==11.3.0"]
# ///
"""The experiments guide's screenshots (`docs/guide/experiments.md`, design note 098).

    make web-build
    uv run --script scripts/capture_lab.py

Simulates one layer experiment on the synthetic world (no model, no cost) into a scratch data
directory, replays its run read-only on port 8175, and captures the Experiments view's
Layer experiment tab and its parts at 1440 wide; then the synthetic sample run's Layer race
and Frontier race. Every number in them is synthetic, and the views say so. Stills land in
`docs/guide/images/`.
"""

import io
import os
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "docs" / "guide" / "images"
EXPERIMENT = "layers-retail"
SEED = 1
PORT = 8175
SAMPLE = "fixtures/sample-run/events.jsonl"
LIMIT = 400_000
MONO = ':root { --mono: "SFMono-Regular", Menlo, Consolas, "Liberation Mono", monospace; }'


def save(png: bytes, name: str) -> None:
    from PIL import Image

    image = Image.open(io.BytesIO(png)).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    if buffer.tell() > LIMIT:
        buffer = io.BytesIO()
        image.quantize(colors=256, method=Image.Quantize.MEDIANCUT).save(
            buffer, format="PNG", optimize=True
        )
    (OUT / f"{name}.png").write_bytes(buffer.getvalue())
    print(f"{name}.png  {image.width}x{image.height}  {buffer.tell() // 1000} KB")


def habitat(*args: str, data: Path) -> subprocess.Popen[bytes]:
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env["HABITAT_DATA_DIR"] = str(data)
    command = ["uv", "run", "--frozen", "--project", "apps/control", "habitat", *args]
    return subprocess.Popen(command, cwd=REPO, env=env, stdout=subprocess.DEVNULL)


def capture(page: Page, base: str) -> None:
    page.goto(f"{base}/#experiments/lab")
    page.add_style_tag(content=MONO)
    page.get_by_test_id("lab-layers").wait_for(timeout=60_000)
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(600)
    save(page.screenshot(full_page=False), "experiments-lab-view")
    for part in ("lab-summary", "lab-layers", "lab-steps", "lab-learnings"):
        save(page.get_by_test_id(part).screenshot(), f"experiments-{part}")


def races(page: Page, base: str) -> None:
    """The sample run's Layer race and Frontier race: the views a recorded run already has."""
    for tab, part in (("layers", "layer-race"), ("frontier", "frontier-race")):
        page.goto(f"{base}/#experiments/{tab}")
        page.add_style_tag(content=MONO)
        page.get_by_test_id(part).wait_for(timeout=60_000)
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(600)
        save(page.get_by_test_id(part).screenshot(), f"experiments-{part}")


def serve(log: str, data: Path) -> tuple[subprocess.Popen[bytes], str]:
    server = habitat("replay", log, "--port", str(PORT), "--web-dir", "web/out", data=data)
    base = f"http://127.0.0.1:{PORT}"
    for _ in range(120):
        try:
            with urllib.request.urlopen(f"{base}/healthz", timeout=1):
                return server, base
        except OSError:
            time.sleep(0.5)
    server.terminate()
    raise SystemExit(f"the replay of {log} did not start")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        data = Path(scratch)
        run = habitat(
            "experiment", EXPERIMENT, "--simulate", "--seed", str(SEED),
            "--workspace", "examples/commerce-demo", "--direct", data=data,
        )  # fmt: skip
        if run.wait(timeout=300) != 0:
            raise SystemExit("the simulated run failed")
        log = data / f"sim-{EXPERIMENT}-s{SEED}" / "events.jsonl"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(
                viewport={"width": 1440, "height": 900}, reduced_motion="reduce"
            )
            for target, shoot in ((str(log), capture), (SAMPLE, races)):
                server, base = serve(target, data)
                try:
                    shoot(page, base)
                finally:
                    server.terminate()
                    server.wait(timeout=10)
            browser.close()


if __name__ == "__main__":
    main()
