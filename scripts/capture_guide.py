# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright==1.63.0", "pillow==11.3.0", "matplotlib==3.10.3"]
# ///
"""The screenshots and the telemetry diagram of the user guide (`docs/guide/`).

    make web-build
    uv run --script scripts/capture_guide.py [shots|diagram|all]

`shots` starts its own read-only replays (`habitat replay`) of the synthetic sample run and of
three of the frontend's fixture runs (people, alarms, desk), all synthetic, on ports 8171 to
8174, and captures each still at 1440x900 with reduced motion and the timeline paused. `diagram`
draws the telemetry pipeline. Everything lands in `docs/guide/images/`; a still over about
400 KB is reduced to a 256-colour palette. No keys, models or Docker.

The app's monospace stack ends at the generic `monospace`, which headless Chromium on macOS
resolves to Courier on some runs and Menlo on others; the stills give the stack Menlo as a
fallback before the generic family, so they look the same on every run. Nothing else is
changed on the page.
"""

import io
import os
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import Browser, Page, sync_playwright

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "docs" / "guide" / "images"
VIEWPORT = {"width": 1440, "height": 900}
LIMIT = 400_000
SETTLE_MS = 600
MONO = ':root { --mono: "SFMono-Regular", Menlo, Consolas, "Liberation Mono", monospace; }'

SAMPLE = "fixtures/sample-run/events.jsonl"
PEOPLE = "web/tests/fixtures/people-run/events.jsonl"
ALARMS = "web/tests/fixtures/alarms-run/events.jsonl"
DESK = "web/tests/fixtures/desk-run/events.jsonl"
WORKSPACE = "examples/commerce-demo"

# The sample run's two graded episodes: Ava on retail task 7, before and after her context
# round (fixtures/sample-run/README.md).
SEED = "sha256:54b7d4fa4192a4b62136997f491d51c7f60172d285190219fe1be373b53df85d"
LEARNED = "sha256:5b5cea6f5e3a723579eaa7d694b890c31fc6f0bc79c9e0afb13cc0b36d1384c7"


# --- Saving -----------------------------------------------------------------------------------


def save(png: bytes, name: str) -> None:
    """Write a still, palette-reduced when it would exceed the size limit."""
    from PIL import Image

    path = OUT / f"{name}.png"
    image = Image.open(io.BytesIO(png)).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    if buffer.tell() > LIMIT:
        buffer = io.BytesIO()
        image.quantize(colors=256, method=Image.Quantize.MEDIANCUT).save(
            buffer, format="PNG", optimize=True
        )
    path.write_bytes(buffer.getvalue())
    print(f"{name}.png  {image.width}x{image.height}  {buffer.tell() // 1000} KB")


# --- Replays ----------------------------------------------------------------------------------


@contextmanager
def replay(log: str, port: int, workspace: str | None = None) -> Iterator[str]:
    """`habitat replay` of one log, served until the block ends."""
    command = ["uv", "run", "--frozen", "--project", "apps/control", "habitat", "replay", log]
    command += ["--port", str(port), "--web-dir", "web/out"]
    command += ["--workspace", workspace] if workspace else []
    # This script's own environment is not control's.
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    server = subprocess.Popen(command, cwd=REPO, env=env, stdout=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(120):
            try:
                with urllib.request.urlopen(f"{base}/healthz", timeout=1):
                    break
            except OSError:
                time.sleep(0.5)
        else:
            raise SystemExit(f"replay of {log} did not start on port {port}")
        yield base
    finally:
        server.terminate()
        server.wait(timeout=10)


# --- Driving the page -------------------------------------------------------------------------


def open_run(page: Page, base: str) -> int:
    """Load the run, pause the timeline and return the number of events."""
    page.goto(f"{base}/#workplace")
    page.add_style_tag(content=MONO)
    page.wait_for_function(
        "() => { const s = document.querySelector('[data-testid=scrub]');"
        " return s !== null && Number(s.getAttribute('max')) > 0 }",
        timeout=60_000,
    )
    play = page.get_by_test_id("play")
    if (play.get_attribute("aria-label") or "").startswith("Pause"):
        play.click()
    return int(page.get_by_test_id("scrub").get_attribute("max") or 0)


def seek(page: Page, cursor: int) -> None:
    """Move the timeline to `cursor` events applied, on the Workplace, and let walks settle."""
    page.evaluate("() => { window.location.hash = '#workplace' }")
    page.get_by_test_id("scrub").wait_for()
    page.get_by_test_id("scrub").fill(str(cursor))
    page.wait_for_function(
        "() => (document.querySelector('[data-testid=town]')?.dataset.walking ?? '0') === '0'",
        timeout=10_000,
    )
    page.wait_for_timeout(SETTLE_MS)


def go(page: Page, hash_: str, selector: str) -> None:
    page.evaluate("h => { window.location.hash = h }", hash_)
    page.locator(selector).first.wait_for()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(SETTLE_MS)


def view(page: Page, name: str) -> None:
    """The viewport as a person sees it: header, navigation, the view and the status line."""
    page.evaluate("() => window.scrollTo(0, 0)")
    page.wait_for_timeout(200)
    save(page.screenshot(animations="disabled"), name)


def part(page: Page, name: str, selector: str, pad: int = 0) -> None:
    """One element, with `pad` pixels of the page around it."""
    target = page.locator(selector).first
    target.scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    if pad == 0:
        save(target.screenshot(animations="disabled"), name)
        return
    box = target.bounding_box()
    assert box is not None, selector
    clip = {
        "x": max(box["x"] - pad, 0),
        "y": max(box["y"] - pad, 0),
        "width": box["width"] + 2 * pad,
        "height": box["height"] + 2 * pad,
    }
    save(page.screenshot(clip=clip, animations="disabled"), name)


def span(page: Page, name: str, top: str, bottom: str, pad: int = 16, *, full: bool = True) -> None:
    """From the top of one element to the bottom of another: on the full page, or, for a
    part of the overlay (`full=False`), in the viewport."""
    a = page.locator(top).first.bounding_box()
    b = page.locator(bottom).first.bounding_box()
    assert a is not None, top
    assert b is not None, bottom
    scroll = page.evaluate("window.scrollY") if full else 0
    x0 = min(a["x"], b["x"]) - pad
    x1 = max(a["x"] + a["width"], b["x"] + b["width"]) + pad
    y0 = a["y"] + scroll - pad
    y1 = max(a["y"] + a["height"], b["y"] + b["height"]) + scroll + pad
    clip = {"x": max(x0, 0), "y": max(y0, 0), "width": x1 - x0, "height": y1 - y0}
    save(page.screenshot(full_page=full, clip=clip, animations="disabled"), name)


TRACE_TOP = "[data-testid=trace-panel] .app-kicker"
TRACE_TOKENS = "[data-testid=trace-panel] [data-testid=trace-tokens]"
EVAL_TOP = "[data-testid=evaluations-panel] .app-kicker"
EVAL_END = "[data-testid=evaluations-panel] p:last-of-type"


def mark(page: Page, episode: str) -> None:
    page.locator(f"[data-testid=trajectory-row][data-episode='{episode}'] input").check()


# --- The stills -------------------------------------------------------------------------------


def sample_run(browser: Browser) -> None:
    with replay(SAMPLE, 8171, WORKSPACE) as base:
        page = browser.new_page(viewport=VIEWPORT, reduced_motion="reduce")
        total = open_run(page, base)
        midday = round(total * 0.3)  # day one, early afternoon

        # The Workplace.
        seek(page, midday)
        go(page, "#workplace/retail", "[data-testid=inspector][data-department=retail]")
        view(page, "workplace-floor")
        part(page, "workplace-department-panel", "[data-testid=inspector]")
        part(page, "workplace-department-scorecard-sample", "[data-testid=scorecard]")
        # Three cases handed off within the last 15 simulated minutes (seqs 674, 696, 718).
        seek(page, 722)
        go(page, "#workplace/telecom", "[data-testid=inspector][data-department=telecom]")
        page.get_by_test_id("layer-caseflow").click()
        page.wait_for_timeout(SETTLE_MS)
        part(page, "workplace-case-flow", ".world-panel")
        page.get_by_test_id("layer-floorplan").click()
        go(page, "#case/d1c0100", "[data-testid=case-story]")
        part(page, "workplace-case-story", "[data-testid=case-view]", pad=8)
        seek(page, round(total * 0.6))  # day two, mid-morning
        go(page, "#agent/ava", "[data-testid=agent-bundle]")
        view(page, "workplace-agent-view")

        # Trajectories.
        seek(page, total)
        go(page, "#trajectories", "[data-testid=trajectory-table]")
        mark(page, "ep-ava-7-seed")
        mark(page, "ep-ava-7-a")
        view(page, "trajectories-table")
        go(page, f"#trajectories/{LEARNED}", "[data-testid=trace-steps]")
        view(page, "trajectories-trace")
        span(page, "observability-trace-facts", TRACE_TOP, TRACE_TOKENS, full=False)
        go(page, f"#trajectories/{SEED}", "[data-testid=trace-steps]")
        span(page, "trajectories-evaluations-fail", EVAL_TOP, EVAL_END, full=False)
        page.get_by_test_id("trajectory-overlay-close").click()
        go(page, f"#diff/{SEED}/{LEARNED}", "[data-testid=aligned-turns]")
        view(page, "trajectories-compare")
        part(
            page,
            "trajectories-compare-gold",
            "[data-testid=diff-view] > div.diff-columns:last-of-type",
        )

        # The Timeline, and where its evidence and waiting candidates are.
        go(page, "#timeline", "[data-testid=timeline-chart]")
        span(
            page, "timeline-everyone", "[data-testid=timeline-view] .agent-links", ".legend", pad=10
        )
        go(page, "#timeline/ava", "[data-testid=timeline-chart]")
        view(page, "timeline-ava")
        go(page, "#timeline/dev", "[data-testid=timeline-chart]")
        part(page, "timeline-dev", "[data-testid=timeline-view] .app-card")
        # The decisions table is wider than its card at 1440 pixels; at 1600 every column shows.
        page.set_viewport_size({"width": 1600, "height": 1000})
        go(page, "#gate/ava", "[data-testid=decisions]")
        part(page, "timeline-gate-evidence", "[data-card=decisions]")
        page.set_viewport_size(VIEWPORT)
        go(page, "#overview", "[data-testid=overview-table]")
        part(page, "timeline-overview-waiting", "[data-testid=overview-table]")
        page.close()


def people_run(browser: Browser) -> None:
    with replay(PEOPLE, 8172, WORKSPACE) as base:
        page = browser.new_page(viewport=VIEWPORT, reduced_motion="reduce")
        total = open_run(page, base)
        seek(page, total)
        go(page, "#workplace/retail", "[data-testid=scorecard]")
        part(page, "workplace-department-scorecard-people", "[data-testid=scorecard]")
        go(page, "#timeline", "[data-testid=timeline-chart]")
        view(page, "timeline-people")
        go(page, "#trajectories", "[data-testid=trajectory-table]")
        mark(page, "ep-a1")
        mark(page, "ep-a2")
        span(
            page,
            "trajectories-different-tasks",
            "[data-testid=trajectory-filters]",
            "[data-testid=trajectory-table]",
        )
        page.close()


def alarms_run(browser: Browser) -> None:
    with replay(ALARMS, 8173) as base:
        page = browser.new_page(viewport=VIEWPORT, reduced_motion="reduce")
        total = open_run(page, base)
        seek(page, total)
        go(page, "#overview", "[data-testid=alarms]")
        part(page, "observability-alarms", "header.app-top")
        page.close()


def desk_run(browser: Browser) -> None:
    with replay(DESK, 8174) as base:
        page = browser.new_page(viewport=VIEWPORT, reduced_motion="reduce")
        total = open_run(page, base)
        seek(page, total)
        go(page, "#trajectories", "[data-testid=trajectory-table]")
        rows = page.locator("[data-testid=trajectory-row]")
        governed = rows.filter(has_text="retail").first.get_attribute("data-episode")
        tamper = rows.filter(has_text="TAMPER").first.get_attribute("data-episode")
        for episode, name, top, bottom in (
            (governed, "observability-governed-trace", TRACE_TOP, TRACE_TOKENS),
            (tamper, "trajectories-tamper-alarm", EVAL_TOP, EVAL_END),
        ):
            link = page.locator(f"[data-testid=trajectory-row][data-episode='{episode}'] a")
            link.click()
            page.locator("[data-testid=trace-panel]").wait_for()
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(SETTLE_MS)
            span(page, name, top, bottom, full=False)
            page.get_by_test_id("trajectory-overlay-close").click()
            page.wait_for_timeout(SETTLE_MS)
        page.close()


def shots() -> None:
    if not (REPO / "web" / "out" / "index.html").is_file():
        raise SystemExit("no built frontend in web/out: run `make web-build` first")
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        sample_run(browser)
        people_run(browser)
        alarms_run(browser)
        desk_run(browser)
        browser.close()


# --- The telemetry diagram --------------------------------------------------------------------

# Research Arcade tokens (docs/design/mockups/research-arcade.html, scripts/build_diagrams.py).
VOID = "#090B12"
GRAPHITE = "#131B29"
LINE = "#344158"
INK = "#EDF3FF"
MUTED = "#A0ADC3"
ORANGE = "#FF6A1A"
CYAN = "#4DE4FF"
GREEN = "#56F5A1"
RED = "#FF526B"
COBALT = "#527BFF"
EDGE = "#5E8CAF"

# (x, y, width, height, kicker, title, detail lines, border colour); pixels, origin top left.
# Facts: design notes 001, 009, 016, 039, 067, 077, 078, 080, 095; collector/config.yaml; the
# apps emit no spans of their own yet, so agentgateway is the trace source (compose.yaml).
BOXES = (
    (
        60,
        150,
        300,
        240,
        "TRUSTED · SINGLE WRITER",
        "Control",
        (
            "jobs, gates, people's",
            "answers; judges' scores",
            "(evalsync); the grader's",
            "verdicts and alarms",
        ),
        LINE,
    ),
    (
        450,
        150,
        330,
        120,
        "SOURCE OF TRUTH",
        "Event log",
        ("append-only, hash-chained;", "one envelope per line"),
        ORANGE,
    ),
    (
        450,
        290,
        330,
        100,
        "ONE PER GRADED EPISODE",
        "Trajectory archives",
        ("content-addressed JSON",),
        ORANGE,
    ),
    (
        870,
        150,
        300,
        120,
        "GET ONLY",
        "Control's read API",
        ("projections of the log;", "archives; telemetry link"),
        LINE,
    ),
    (
        1260,
        150,
        280,
        120,
        "WHAT PEOPLE SEE",
        "Web app",
        ("every view projects the", "log and its archives"),
        LINE,
    ),
    (
        60,
        470,
        300,
        120,
        "ZONES B AND C",
        "Agents, tools, learners",
        ("rollout, env runtime,", "learners, judges"),
        LINE,
    ),
    (
        60,
        660,
        300,
        130,
        "ENFORCEMENT",
        "agentgateway",
        ("a span per model and tool", "call; an access log with", "no payloads"),
        CYAN,
    ),
    (
        450,
        660,
        330,
        130,
        "OPENTELEMETRY COLLECTOR",
        "Three pipelines",
        ("traces: every span", "traces/advisory: filtered", "logs: the access log"),
        LINE,
    ),
    (
        870,
        470,
        300,
        120,
        "THE GRADER'S ZONE",
        "Trace store",
        ("every span, sealed ones", "included; the access log"),
        COBALT,
    ),
    (
        1260,
        470,
        280,
        120,
        "HUMAN-OWNED",
        "Grader",
        ("witness 1: spans against", "the log; canary uses"),
        COBALT,
    ),
    (
        870,
        670,
        300,
        110,
        "BEFORE ANY ADVISORY SINK",
        "filter/sealed",
        ("drops sealed spans and", "the gateway's outbound ones"),
        RED,
    ),
    (
        1260,
        615,
        280,
        115,
        "ADVISORY",
        "Langfuse",
        ("open episodes' spans;", "rubric judges"),
        GREEN,
    ),
    (
        1260,
        750,
        280,
        95,
        "OFF BY DEFAULT",
        "Cloud Trace, MLflow,",
        ("LangSmith, Azure Monitor",),
        GREEN,
    ),
)

# (points, colour, dashed, label, label position, label rotation)
ROUTES = (
    (((360, 210), (450, 210)), ORANGE, False, "appends", (405, 200), 0),
    (((360, 340), (450, 340)), ORANGE, False, "writes", (405, 330), 0),
    (((780, 210), (870, 210)), EDGE, False, "", None, 0),
    (((780, 340), (1020, 340), (1020, 270)), EDGE, False, "", None, 0),
    (((1170, 210), (1260, 210)), EDGE, False, "", None, 0),
    (((210, 590), (210, 660)), CYAN, False, "every model and tool call", (222, 630), 0),
    (((360, 725), (450, 725)), CYAN, False, "OTLP", (405, 715), 0),
    (
        ((780, 700), (825, 700), (825, 530), (870, 530)),
        COBALT,
        False,
        "traces, logs",
        (832, 610),
        0,
    ),
    (((780, 740), (870, 740)), RED, False, "advisory", (825, 760), 0),
    (((1170, 530), (1260, 530)), COBALT, False, "read-only", (1215, 520), 0),
    (((1170, 725), (1215, 725), (1215, 672), (1260, 672)), GREEN, False, "", None, 0),
    (((1215, 725), (1215, 797), (1260, 797)), GREEN, False, "", None, 0),
    (
        ((1300, 470), (1300, 410), (300, 410), (300, 390)),
        COBALT,
        True,
        "verdicts, tamper alarms and canary uses, recorded by control",
        (800, 400),
        0,
    ),
    (
        ((1540, 210), (1575, 210), (1575, 672), (1540, 672)),
        GREEN,
        True,
        "link to the traces",
        (1588, 440),
        90,
    ),
)


def diagram() -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    width, height = 1600, 900
    fig = plt.figure(figsize=(width / 100, height / 100), dpi=100, facecolor=VOID)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, width)
    ax.set_ylim(height, 0)
    ax.axis("off")
    mono = {"family": "monospace"}
    ax.text(60, 52, "OBSERVABILITY", color=ORANGE, fontsize=11, fontdict=mono)
    ax.text(
        60,
        92,
        "The log is the record. Telemetry is advisory, except for the grader.",
        color=INK,
        fontsize=21,
    )
    ax.text(
        60,
        122,
        "What each part records, who reads it, and where sealed spans stop.",
        color=MUTED,
        fontsize=12,
    )
    ax.text(1540, 140, "THE RECORD", color=MUTED, fontsize=9, ha="right", fontdict=mono)
    ax.text(1540, 455, "THE TELEMETRY PIPELINE", color=MUTED, fontsize=9, ha="right", fontdict=mono)
    ax.plot([60, 1540], [432, 432], color=LINE, linewidth=1, linestyle=(0, (2, 4)))
    for x, y, w, h, kicker, title, lines, border in BOXES:
        ax.add_patch(Rectangle((x, y), w, h, facecolor=GRAPHITE, edgecolor=border, linewidth=1.6))
        kicker_colour = MUTED if border == LINE else border
        ax.text(x + 16, y + 26, kicker, color=kicker_colour, fontsize=8.5, fontdict=mono)
        ax.text(x + 16, y + 56, title, color=INK, fontsize=15)
        for index, line in enumerate(lines):
            ax.text(x + 16, y + 84 + 19 * index, line, color=MUTED, fontsize=9.5, fontdict=mono)
    for points, colour, dashed, label, at, rotation in ROUTES:
        style = (0, (4, 3)) if dashed else "-"
        xs, ys = zip(*points, strict=True)
        ax.plot(xs, ys, color=colour, linewidth=1.5, linestyle=style)
        ax.annotate(
            "",
            xy=points[-1],
            xytext=points[-2],
            arrowprops={
                "arrowstyle": "-|>",
                "color": colour,
                "lw": 1.5,
                "mutation_scale": 14,
                "shrinkA": 0,
                "shrinkB": 1,
            },
        )
        if label and at is not None:
            centre = rotation == 0 and label not in ("every model and tool call", "traces, logs")
            ax.text(
                at[0],
                at[1],
                label,
                color=colour,
                fontsize=9,
                fontdict=mono,
                ha="center" if centre else "left",
                va="center",
                rotation=rotation,
                bbox={"facecolor": VOID, "edgecolor": "none", "pad": 2},
            )
    ax.text(
        60,
        872,
        "Sealed episodes' transcripts never reach the log, and their spans never "
        "reach an advisory platform. The apps emit no spans of their own yet.",
        color=MUTED,
        fontsize=10.5,
    )
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", facecolor=VOID)
    plt.close(fig)
    OUT.mkdir(parents=True, exist_ok=True)
    save(buffer.getvalue(), "observability-pipeline")


def main() -> None:
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("shots", "all"):
        shots()
    if what in ("diagram", "all"):
        diagram()


if __name__ == "__main__":
    main()
