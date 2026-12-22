# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""The README's figure of environment engineering's three strands.

    uv run --script scripts/build_strands.py   # writes docs/images/three-strands.png

Draws an SVG in the page's colours and font, and renders it with the web app's Playwright
(`make web-install` first). Three sines a third of a turn apart make the braid: a strand is
over its neighbour where sin(2 * angle) is positive, and under it elsewhere.
"""

import subprocess
import tempfile
from html import escape
from math import cos, pi, sin
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "docs" / "images" / "three-strands.png"
FONT = REPO / "web" / "public" / "fonts" / "BricolageGrotesque.woff2"
SCALE = 2  # pixels per unit
WIDTH, HEIGHT = 1040, 560
PAPER, INK, SOFT = "#fbf6ea", "#1c1727", "#5b5566"

# Name, question, what Habitat has for it, colour, and the height of its line on the left.
STRANDS = (
    ("Sandbox", "What can the agent safely see and do?",
     "isolation · scoped keys · limits · logs", "#112f3a", 150),
    ("Enterprise environment", "What does it act on, and is that agent-ready?",
     "MCP tools · policies · databases · customers", "#f4c455", 280),
    ("Learning environment", "What counts as better, and what gets promoted?",
     "graders · replay · gates · rollback", "#2e8c8c", 410),
)  # fmt: skip
# The two strands that cross, near which x, on which side their note stands, and its words.
CROSSINGS = (
    (0, 1, 770, "above", "Sandbox + enterprise", "Rehearse the work",
     ("Tools, policies and", "customers, all simulated.")),
    (0, 2, 570, "above", "Sandbox + learning", "Try changes safely",
     ("Generated code runs", "isolated, before adoption.")),
    (1, 2, 820, "below", "Enterprise + learning", "Learn from the work",
     ("Failures become diagnoses,", "then changes to the agent.")),
)  # fmt: skip

LEFT, LINE_END, JOIN, START = 40, 370, 498, 510
CENTRE, AMPLITUDE, PERIOD = 280, 52, 300
STROKE = 18


def angle(strand: int, x: float) -> float:
    """Starts between two crossings, with the strands in the order of their lines."""
    return 0.42 * pi + strand * 2 * pi / 3 + 2 * pi * (x - START) / PERIOD


def height(strand: int, x: float) -> float:
    return CENTRE - AMPLITUDE * sin(angle(strand, x))


def path(strand: int, start: float, end: float) -> str:
    steps = max(2, int(end - start))
    xs = [start + (end - start) * i / steps for i in range(steps + 1)]
    return "M" + " L".join(f"{x:.2f} {height(strand, x):.2f}" for x in xs)


def stroke(d: str, colour: str, width: float) -> str:
    return f'<path d="{d}" fill="none" stroke="{colour}" stroke-width="{width}"/>'


def lead_in(strand: int) -> str:
    colour, y = STRANDS[strand][3], STRANDS[strand][4]
    slope = -AMPLITUDE * cos(angle(strand, JOIN)) * 2 * pi / PERIOD
    leave, arrive = (JOIN - LINE_END) * 0.5, (JOIN - LINE_END) * 0.35
    end = height(strand, JOIN)
    return stroke(
        f"M{LEFT} {y} H{LINE_END} C{LINE_END + leave} {y} {JOIN - arrive} "
        f"{end - slope * arrive:.2f} {JOIN} {end:.2f} L{JOIN + 1} {end + slope:.2f}",
        colour,
        STROKE,
    )


def braid() -> list[str]:
    """Under-passing pieces first; each over-passing piece clears its way in paper."""
    quarter = PERIOD / 4
    under: list[str] = []
    over: list[str] = []
    for strand, (*_, colour, _y) in enumerate(STRANDS):
        x = JOIN - (angle(strand, JOIN) % (pi / 2)) / (2 * pi) * PERIOD
        while x < WIDTH + quarter:
            a, b = max(x, JOIN), x + quarter
            if b > a:
                is_over = sin(2 * angle(strand, x + quarter / 2)) > 0
                piece = stroke(path(strand, a, b + 0.6), colour, STROKE)
                if is_over:
                    over += [stroke(path(strand, a + 4, b - 4), PAPER, STROKE + 7), piece]
                else:
                    under.append(piece)
            x = b
    return under + over


def crossing(first: int, second: int, near: float, side: str) -> tuple[float, float]:
    """Where two strands meet closest to `near`, on the side of the rope the note stands."""
    xs = [START + i / 4 for i in range((WIDTH - START - 40) * 4)]
    gaps = [height(first, x) - height(second, x) for x in xs]
    meets = [xs[i] for i in range(1, len(xs)) if gaps[i - 1] * gaps[i] <= 0]
    facing = [x for x in meets if (height(first, x) < CENTRE) == (side == "above")]
    x = min(facing, key=lambda meet: abs(meet - near))
    return x, height(first, x)


def text(x: float, y: float, words: str, size: float, colour: str, weight: int = 400) -> str:
    return (
        f'<text x="{x}" y="{y}" font-size="{size}" fill="{colour}" '
        f'font-weight="{weight}">{escape(words)}</text>'
    )


def figure() -> str:
    parts = [f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{PAPER}"/>']
    parts += [lead_in(strand) for strand in range(3)]
    parts += braid()
    for name, question, keywords, _, y in STRANDS:
        parts += [
            text(LEFT, y - 62, name, 24, INK, 650),
            text(LEFT, y - 39, question, 16.5, INK),
            text(LEFT, y - 18, keywords, 15, SOFT),
        ]
    for first, second, near, side, pair, title, lines in CROSSINGS:
        x, y = crossing(first, second, near, side)
        top = 92 if side == "above" else 418
        end = top + 56 if side == "above" else top - 42
        parts += [
            f'<path d="M{x} {y} V{end}" stroke="{INK}" stroke-width="1.5"/>',
            f'<circle cx="{x}" cy="{y}" r="6.5" fill="{INK}" stroke="{PAPER}" stroke-width="2.5"/>',
            text(x - 8, top - 23, pair, 14, SOFT),
            text(x - 8, top, title, 20, INK, 650),
            *(text(x - 8, top + 23 + 19 * i, line, 15.5, INK) for i, line in enumerate(lines)),
        ]
    parts.append(
        text(LEFT, HEIGHT - 34, "The whole rope is environment engineering. "
             "Pull one strand out and it comes apart.", 18, INK, 650)
    )  # fmt: skip
    return "".join(parts)


def page() -> str:
    return (
        "<!doctype html><meta charset=utf-8><style>"
        f"@font-face{{font-family:B;src:url({FONT.as_uri()});font-weight:200 800}}"
        "body{margin:0}svg{display:block;font-family:B}</style>"
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH * SCALE}" '
        f'height="{HEIGHT * SCALE}" viewBox="0 0 {WIDTH} {HEIGHT}">{figure()}</svg>'
    )


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "strands.html"
        source.write_text(page(), encoding="utf-8")
        subprocess.run(
            [REPO / "web/node_modules/.bin/playwright", "screenshot",
             f"--viewport-size={WIDTH * SCALE},{HEIGHT * SCALE}", "--wait-for-timeout=300",
             source.as_uri(), OUT],
            check=True, stdout=subprocess.DEVNULL,
        )  # fmt: skip
    print(f"wrote {OUT.relative_to(REPO)}")


if __name__ == "__main__":
    main()
