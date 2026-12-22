# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright==1.63.0"]
# ///
"""Screenshots of every view and key state of the Research Arcade design study.

    uv run --script scripts/capture_design_study.py [study.html] [out_dir]

Defaults to `docs/design/mockups/research-arcade.html`, writing PNGs next to it; it also
renders the README's diagrams from `docs/design/diagrams/habitat-diagrams.html`. The study is a
working file that this repository does not hold: pass your own page. Uses the Chromium build
that Playwright 1.63.0 pins, the same one the web app's e2e tests use.
"""

import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

MOCKUPS = Path(__file__).resolve().parent.parent / "docs" / "design" / "mockups"
HTML = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else MOCKUPS / "research-arcade.html"
OUT = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else HTML.parent
DIAGRAMS = MOCKUPS.parent / "diagrams"
README_DIAGRAMS = ("architecture", "loops")  # rendered to PNG for the repository README
VIEWPORT = {"width": 1480, "height": 1000}
SCALE = 2
SETTLE_MS = 250


def shot(page: Page, name: str, selector: str = "#workspace") -> None:
    page.wait_for_timeout(SETTLE_MS)
    page.locator(selector).first.screenshot(path=OUT / f"{name}.png", animations="disabled")
    print(name)


def clip(page: Page, name: str, top: str, bottom: str) -> None:
    page.wait_for_timeout(SETTLE_MS)
    a = page.locator(top).first.bounding_box()
    b = page.locator(bottom).first.bounding_box()
    sy = page.evaluate("window.scrollY")
    y0, y1 = a["y"] + sy, b["y"] + b["height"] + sy
    x0 = min(a["x"], b["x"])
    x1 = max(a["x"] + a["width"], b["x"] + b["width"])
    pad = 24
    page.screenshot(
        path=OUT / f"{name}.png",
        full_page=True,
        clip={
            "x": x0 - pad,
            "y": max(0, y0 - pad),
            "width": x1 - x0 + 2 * pad,
            "height": y1 - y0 + 2 * pad,
        },
        animations="disabled",
    )
    print(name)


def route(page: Page, name: str) -> None:
    page.evaluate(f"location.hash = 'app/{name}'")
    page.wait_for_timeout(SETTLE_MS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    url = HTML.as_uri()
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=SCALE,
            color_scheme="dark",
            reduced_motion="reduce",
        )
        page = ctx.new_page()
        page.goto(url)
        page.wait_for_load_state("load")

        clip(page, "01-home-hero-and-layer-cards", ".topbar", ".product-intro")

        route(page, "overview")
        shot(page, "02-workspace-overview-four-layer-rings")

        route(page, "town")
        shot(page, "03-workspace-workplace-office-floorplan-retail")
        page.click('[data-dept="banking"]')
        shot(page, "04-workplace-console-banking-selected", "#world .console")
        page.click('[data-dept="retail"]')
        page.click('[data-layer="paths"]')
        shot(page, "05-workplace-console-case-flow-layer", "#world .console")
        page.click('[data-layer="world"]')
        page.select_option("#palette", "phosphor")
        shot(page, "06-workplace-console-phosphor-terminal-display", "#world .console")
        page.select_option("#palette", "cartridge")
        shot(page, "07-workplace-role-sprite-gallery", ".role-library")

        route(page, "agent")
        shot(page, "08-workspace-agent-inspector-ava")

        route(page, "desk")
        page.select_option("#desk-role", "watch")
        shot(page, "09-workspace-desk-watch-recorded-episode")
        page.select_option("#desk-role", "customer")
        shot(page, "10-workspace-desk-play-the-customer")
        page.select_option("#desk-role", "agent")
        shot(page, "11-workspace-desk-play-the-agent")
        page.select_option("#desk-role", "watch")

        for i, (layer, label) in enumerate(
            [
                ("context", "gepa-lineage-pareto-and-diff"),
                ("harness", "profile-and-cost-frontier"),
                ("model", "sft-loss-and-adapter-registry"),
                ("environment", "search-trees-and-learnability-band"),
            ]
        ):
            route(page, layer)
            shot(page, f"{12 + i}-workspace-learning-{layer}-{label}")

        route(page, "trajectories")
        shot(page, "16-workspace-trajectories-episode-explorer-and-diff")

        route(page, "gate")
        page.select_option("#gate-candidate", "c08")
        page.evaluate(
            "document.querySelector('#gate-candidate').dispatchEvent(new Event('change'))"
        )
        shot(page, "17-workspace-gate-c08-awaiting-review")
        page.select_option("#gate-candidate", "c09")
        page.evaluate("document.querySelector('.constitution').open = true")
        shot(page, "18-workspace-gate-c09-reward-hack-rejected-with-constitution")
        page.evaluate("document.querySelector('.constitution').open = false")
        page.select_option("#gate-candidate", "c08")

        route(page, "experiments")
        for i, (key, label) in enumerate(
            [
                ("layers", "layer-race"),
                ("search", "environment-search"),
                ("diffusion", "lesson-diffusion"),
            ]
        ):
            page.click(f'[data-experiment="{key}"]')
            shot(page, f"{19 + i}-workspace-experiments-{label}")

        route(page, "recursion")
        shot(page, "22-workspace-recursion-improver-lineage")

        route(page, "timeline")
        shot(page, "23-workspace-timeline-version-history")

        route(page, "overview")
        page.click("[data-open-round]")
        page.wait_for_timeout(SETTLE_MS)
        page.screenshot(
            path=OUT / "24-dialog-configure-a-learning-round.png", animations="disabled"
        )
        print("24-dialog-configure-a-learning-round")
        page.click("#close-round")

        shot(page, "25-design-language-palette-and-type", "#language")
        clip(page, "26-design-language-identity-and-icon-set", "#identity", ".icon-library")
        shot(page, "27-design-language-components-and-rules", "#components")
        shot(page, "28-field-notes-feedback-form", "#feedback")

        full = browser.new_context(
            viewport=VIEWPORT, device_scale_factor=1, color_scheme="dark", reduced_motion="reduce"
        )
        fp = full.new_page()
        fp.goto(url)
        fp.wait_for_load_state("load")
        fp.wait_for_timeout(SETTLE_MS)
        fp.screenshot(path=OUT / "00-full-page-overview.png", full_page=True, animations="disabled")
        print("00-full-page-overview")
        diagrams = DIAGRAMS / "habitat-diagrams.html"
        if diagrams.exists():
            dp = browser.new_page(
                viewport={"width": 1640, "height": 1000}, device_scale_factor=SCALE
            )
            dp.goto(diagrams.as_uri())
            for key in README_DIAGRAMS:
                dp.locator(f"section#{key} svg").screenshot(path=DIAGRAMS / f"{key}.png")
                print(f"diagrams/{key}")
        browser.close()


if __name__ == "__main__":
    main()
