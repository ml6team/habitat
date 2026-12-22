# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Habitat's overview diagrams in the Research Arcade design language, from one spec.

    uv run --script scripts/build_diagrams.py               # the HTML page of every diagram
    uv run --script scripts/build_diagrams.py --svg local-stack    # also one diagram as a standalone SVG

Writes `docs/design/diagrams/habitat-diagrams.html` (inline SVG) from the frozen values below,
and with `--svg KEY` that diagram as `docs/design/diagrams/<KEY>.svg`. Colours and type follow
`docs/design/mockups/research-arcade.html`; icons are the instrument set, read from
`web/src/town/art/icons.ts`. A PNG for the docs is Chrome's screenshot of the SVG:

    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless --hide-scrollbars \
      --window-size=2400,1500 --force-device-scale-factor=1 \
      --screenshot=docs/design/diagrams/<KEY>.png docs/design/diagrams/<KEY>.svg
"""

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "design" / "diagrams"
ICON_SOURCE = ROOT / "web" / "src" / "town" / "art" / "icons.ts"


def load_icons() -> dict[str, list[list[list[float]]]]:
    """The instrument set's polylines (24-unit grid) from the frontend's source, so the
    diagrams draw the same icons as the app."""
    text = ICON_SOURCE.read_text(encoding="utf-8")
    body = text[text.index("ICON_PATHS = {") + len("ICON_PATHS = ") : text.index("} as const") + 1]
    body = re.sub(r"//[^\n]*", "", body)
    body = re.sub(r"(\w+):", r'"\1":', body)
    body = re.sub(r",(\s*[\]}])", r"\1", body)
    return json.loads(body)


ICONS = load_icons()

# Research Arcade tokens (design study 11).
VOID = "#090B12"
GRAPHITE = "#131B29"
PANEL = "#0D121D"
LINE = "#344158"
PLANNED_LINE = "#5C708C"
INK = "#EDF3FF"
MUTED = "#A0ADC3"
ORANGE = "#FF6A1A"
CYAN = "#4DE4FF"
GREEN = "#56F5A1"
YELLOW = "#FFD348"
RED = "#FF526B"
COBALT = "#527BFF"
EDGE = "#5E8CAF"
# The four learning loops (the learning loops diagram's colours) and their tags on a card.
LOOP_COLORS = {"model": YELLOW, "prompt": ORANGE, "harness": CYAN, "environment": GREEN}
LOOP_TAG_H = 22

SANS_CSS = "'Avenir Next','Helvetica Neue',Arial,sans-serif"
MONO_CSS = "'SFMono-Regular',Consolas,'Liberation Mono',monospace"

W, H = 1600, 900
COLS = (96, 466, 836, 1206)
CARD_W = 260


@dataclass(frozen=True)
class Node:
    id: str
    x: int
    y: int
    label: str
    sub: str = ""
    kicker: str = ""
    w: int = CARD_W
    h: int = 120
    border: str = LINE
    kicker_color: str = MUTED
    swatch: str = ""
    planned: bool = False
    fill: str = GRAPHITE
    # An instrument-set icon drawn at the card's top right, in the kicker's colour.
    icon: str = ""
    # Type sizes: the label, the line under it and the kicker.
    label_size: int = 22
    sub_size: int = 14
    kicker_size: int = 12
    # Learning loops that run in or change this component, drawn as tags on its bottom edge.
    loops: tuple[str, ...] = ()


@dataclass(frozen=True)
class Edge:
    a: str
    b: str
    sa: str = "right"
    sb: str = "left"
    color: str = EDGE
    label: str = ""
    dashed: bool = False
    # Waypoints between the two anchors, for routes the default elbows would cross, and where
    # along each side the edge attaches (0 to 1; the middle by default).
    via: tuple[tuple[int, int], ...] = ()
    ta: float = 0.5
    tb: float = 0.5


@dataclass(frozen=True)
class Text:
    x: int
    y: int  # baseline
    body: str
    size: int = 14
    color: str = MUTED
    mono: bool = True
    bold: bool = False
    anchor: str = "start"


@dataclass(frozen=True)
class Box:
    """A plain rectangle: a panel, a track, a chip or a marker."""

    x: int
    y: int
    w: int
    h: int
    fill: str = PANEL
    stroke: str = LINE
    dashed: bool = False
    content: str = ""
    content_color: str = INK
    content_size: int = 13
    link: str = ""


@dataclass(frozen=True)
class Diagram:
    key: str
    number: str
    name: str
    headline: str
    sub: str
    chip: str
    chip_color: str
    nodes: tuple[Node, ...] = ()
    edges: tuple[Edge, ...] = ()
    boxes: tuple[Box, ...] = ()
    texts: tuple[Text, ...] = ()
    chip_dashed: bool = False
    extra: dict[str, str] = field(default_factory=dict)
    width: int = W
    height: int = H


def human(node_id: str, x: int, y: int, label: str, sub: str, **kw: object) -> Node:
    return Node(node_id, x, y, label, sub, "HUMAN-OWNED", border=COBALT, kicker_color=COBALT, **kw)  # type: ignore[arg-type]


def planned(node_id: str, x: int, y: int, label: str, sub: str, kicker: str, **kw: object) -> Node:
    return Node(node_id, x, y, label, sub, kicker, border=PLANNED_LINE, planned=True, **kw)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------------------------
# The diagrams. One message each; labels of three words or fewer; one line of detail.
# ---------------------------------------------------------------------------------------------

PHASES = (
    ("0", "Scaffold", "done"),
    ("1", "Skeleton", "done"),
    ("2", "Context", "done"),
    ("3", "Environment", "done"),
    ("4", "Workplace", "next"),
    ("5", "Harness", "planned"),
    ("6", "Model", "planned"),
    ("7", "Recursion", "planned"),
    ("8", "Self-mod", "planned"),
    ("9", "Recording", "planned"),
    ("10", "Stretch", "planned"),
)

STAGES = (
    ("01", "Architecture", "CLEARED", GREEN, "architecture"),
    ("02", "Environment layer", "CLEARED", GREEN, "environment"),
    ("03", "Local stack", "RUNS TODAY", GREEN, "local"),
    ("04", "Cloud", "PLANNED", MUTED, "cloud"),
    ("05", "Learning loops", "2 OF 4 LIVE", ORANGE, "loops"),
    ("06", "Evaluation", "CLEARED", GREEN, "evaluation"),
    ("07", "Profiles", "1 OF 4 RUNS", ORANGE, "profiles"),
)
# The overview's grid holds 00 to 07; 09 is reached from the page's navigation (08, the
# workplace, lives on the Miro board only).


def overview() -> Diagram:
    boxes: list[Box] = []
    texts: list[Text] = [Text(64, 318, "PHASES", 13), Text(64, 518, "DIAGRAMS", 13)]
    for i, (num, name, state) in enumerate(PHASES):
        x = 64 + i * 132
        style = {
            "done": {"fill": PANEL, "stroke": GREEN, "content_color": GREEN},
            "next": {"fill": ORANGE, "stroke": ORANGE, "content_color": VOID},
            "planned": {
                "fill": PANEL,
                "stroke": PLANNED_LINE,
                "content_color": MUTED,
                "dashed": True,
            },
        }[state]
        boxes.append(Box(x, 336, 120, 76, content=f"{num}<br/>{name.upper()}", **style))  # type: ignore[arg-type]
    for i, (num, name, status, color, key) in enumerate(STAGES):
        x = 64 + i * 210
        boxes.append(Box(x, 536, 198, 140, fill=GRAPHITE, stroke=LINE, link=key))
        texts += [
            Text(x + 20, 568, num, 13, ORANGE),
            Text(x + 20, 606, name, 20, INK, mono=False),
            Text(x + 20, 650, status, 12, color),
        ]
    legend = (
        (GREEN, False, "Cleared, verified"),
        (ORANGE, False, "Next, an action"),
        (PLANNED_LINE, True, "Planned"),
        (COBALT, False, "Human-owned"),
        (CYAN, False, "The gateway"),
        (RED, False, "Refused, alarm"),
    )
    for i, (color, dashed, label) in enumerate(legend):
        x = 64 + i * 236
        boxes.append(
            Box(x, 742, 16, 16, fill=PANEL if dashed else color, stroke=color, dashed=dashed)
        )
        texts.append(Text(x + 28, 756, label, 14, MUTED))
    texts.append(
        Text(64, 840, "As of 8 Oct 2026, from the repository's design notes and ADRs.", 13)
    )
    return Diagram(
        "overview",
        "00",
        "Overview",
        "Agents may improve everything except the definition of better.",
        "Open-source environment engineering. Phases 0 to 3 cleared; the workplace is next.",
        "PHASE 4 NEXT",
        ORANGE,
        boxes=tuple(boxes),
        texts=tuple(texts),
    )


def architecture() -> Diagram:
    r1, r2, r3 = 270, 470, 670
    c1, c2, c3, c4 = COLS
    return Diagram(
        "architecture",
        "01",
        "Architecture",
        "Every model and tool call passes the gateway.",
        "Apps sit in trust zones. People own the grader and the rules.",
        "CLEARED · PHASES 0 TO 3",
        GREEN,
        nodes=(
            Node("learn", c1, r1, "Learners", "GEPA · environment search", "TRUSTED"),
            Node("control", c1, r2, "Control plane", "event log · registry · gate", "TRUSTED"),
            Node("rollout", c2, r2, "Rollout workers", "the agent's harness", "UNTRUSTED · gVISOR"),
            Node(
                "gateway",
                c3,
                r2,
                "Gateway",
                "keys · budgets · badges",
                "ENFORCEMENT",
                border=CYAN,
                kicker_color=CYAN,
            ),
            Node("models", c4, r2, "Models", "local or cloud, by role", "EXTERNAL"),
            Node("env", c3, r1, "Env runtime", "sessions · customers", "TRUSTED"),
            Node("sandbox", c4, r1, "Sandbox", "LLM-written rules", "UNTRUSTED · gVISOR"),
            human("grader", c1, r3, "Grader", "replays every call"),
            human("constitution", c2, r3, "Constitution", "splits · reward · gate"),
        ),
        edges=(
            Edge("learn", "control", "bottom", "top", label="jobs"),
            Edge("control", "rollout", label="episodes"),
            Edge("rollout", "gateway", label="every call"),
            Edge("gateway", "models"),
            Edge("gateway", "env", "top", "bottom", CYAN, "MCP tools"),
            Edge("env", "sandbox", label="rules"),
            Edge("control", "grader", "bottom", "top", label="grade"),
            Edge("constitution", "grader", "left", "right", COBALT),
        ),
    )


def environment() -> Diagram:
    y = 300
    c1, c2, c3, c4 = COLS
    track_x, track_w, track_y = 96, 1360, 612

    def at(p: float) -> int:
        return track_x + round(track_w * p)

    points = (
        ("e02 · too hard", 0.18, MUTED),
        ("e03 · adopted", 0.55, ORANGE),
        ("base · too easy", 0.90, MUTED),
    )
    boxes = [
        Box(track_x, track_y, track_w, 28, fill=PANEL, stroke=LINE),
        Box(at(0.3), track_y, at(0.7) - at(0.3), 28, fill="#144638", stroke="#144638"),
    ]
    texts = [
        Text(track_x, 590, "PASS RATE UNDER A FROZEN AGENT", 13),
        Text(at(0.3) + 12, track_y + 19, "learnable band · 30 to 70%", 13, GREEN),
        Text(track_x, 672, "0%", 12),
        Text(at(1.0) - 34, 672, "100%", 12),
    ]
    for label, p, color in points:
        boxes.append(Box(at(p) - 7, track_y + 7, 14, 14, fill=color, stroke=color))
        texts.append(Text(at(p), 704, label, 13, color, anchor="middle"))
    boxes.append(
        Box(
            96,
            760,
            236,
            36,
            fill=PANEL,
            stroke=RED,
            content="VERIFIER TOUCH · REFUSED",
            content_color=RED,
        )
    )
    texts.append(Text(352, 784, "Rules run in a gVisor sandbox on a copy of the state.", 15))
    return Diagram(
        "environment",
        "02",
        "Environment layer",
        "Harder tasks. The same definition of success.",
        "Variants keep a frozen agent at the edge of its ability.",
        "CLEARED · PHASE 3",
        GREEN,
        nodes=(
            Node(
                "propose",
                c1,
                y,
                "Propose variants",
                "designer · AB-MCTS · bandit",
                "3 ARMS · EQUAL BUDGET",
            ),
            human("solvable", c2, y, "Prove solvable", "the grader replays gold"),
            Node("score", c3, y, "Score learnability", "k rollouts, same seeds", "FROZEN AGENT"),
            human("adopt", c4, y, "A person adopts", "the curriculum"),
        ),
        edges=(
            Edge("propose", "solvable"),
            Edge("solvable", "score"),
            Edge("score", "adopt", color=ORANGE),
        ),
        boxes=tuple(boxes),
        texts=tuple(texts),
    )


def local() -> Diagram:
    return Diagram(
        "local",
        "03",
        "Local stack",
        "One laptop runs the whole loop.",
        "No provider key leaves the gateway.",
        "RUNS TODAY",
        GREEN,
        nodes=(
            Node("cli", 104, 330, "habitat CLI", "up · episode · replay", "HOST", w=300),
            Node("apps", 504, 330, "Apps under uv", "control · env · rollout", "HOST", w=300),
            Node("ollama", 104, 560, "Ollama on Metal", "small open models", "HOST", w=300),
            Node(
                "sandboxes", 944, 330, "gVisor sandboxes", "no network · no keys", "LINUX VM", w=520
            ),
            Node(
                "gw",
                944,
                560,
                "Gateway",
                "agentgateway · Langfuse",
                "LINUX VM",
                w=520,
                border=CYAN,
                kicker_color=CYAN,
            ),
        ),
        edges=(
            Edge("cli", "apps", label="habitat up"),
            Edge("apps", "sandboxes", label="rules"),
            Edge("apps", "gw", "bottom", "top", label="model calls"),
            Edge("gw", "ollama", "left", "right", CYAN, "governed"),
        ),
        boxes=(
            Box(64, 260, 780, 460, fill=PANEL, stroke=LINE),
            Box(904, 260, 600, 460, fill=PANEL, stroke=LINE),
        ),
        texts=(
            Text(84, 292, "APPLE SILICON LAPTOP", 13),
            Text(924, 292, "COLIMA · LINUX VM · DOCKER", 13),
        ),
    )


def cloud() -> Diagram:
    r1, r2 = 300, 540
    c1, c2, c3, c4 = COLS
    return Diagram(
        "cloud",
        "04",
        "Cloud",
        "The same workspace, one EU project.",
        "All Terraform, tested with mock providers. Not yet applied.",
        "PLANNED · NOT APPLIED",
        MUTED,
        chip_dashed=True,
        nodes=(
            Node("control", c1, r1, "Control plane", "Cloud Run or GKE", "TRUSTED"),
            Node("gke", c2, r1, "GKE sandbox", "rollouts and rules, gVisor", "UNTRUSTED · gVISOR"),
            Node(
                "gw",
                c3,
                r1,
                "Gateway",
                "the only model caller",
                "ENFORCEMENT",
                border=CYAN,
                kicker_color=CYAN,
            ),
            Node("platform", c4, r1, "Agent Platform", "models by role", "EXTERNAL"),
            Node("state", c1, r2, "Cloud SQL, buckets", "event store · artefacts", "TRUSTED"),
            human("grader", c2, r2, "Grader", "sole reader of sealed tasks"),
            human("constitution", c3, r2, "Constitution", "only people write it"),
            Node(
                "budget",
                c4,
                r2,
                "Budget alerts",
                "pause improvers at 100%",
                "GUARD",
                border=YELLOW,
                kicker_color=YELLOW,
            ),
        ),
        edges=(
            Edge("control", "gke"),
            Edge("gke", "gw", label="egress"),
            Edge("gw", "platform"),
            Edge("control", "state", "bottom", "top"),
            Edge("constitution", "grader", "left", "right", COBALT, "reads"),
        ),
    )


def loops() -> Diagram:
    layer_y = (262, 372, 482, 592)
    layers = (
        ("context", "Context", "instructions · lessons", ORANGE, "CLEARED · PHASE 2", False),
        ("harness", "Harness", "tools · checks · loop", CYAN, "PLANNED · PHASE 5", True),
        ("model", "Model", "an owned LoRA adapter", YELLOW, "PLANNED · PHASE 6", True),
        ("environment", "Environment", "variants · curriculum", GREEN, "CLEARED · PHASE 3", False),
    )
    nodes: list[Node] = []
    for (key, label, sub, color, kicker, is_planned), y in zip(layers, layer_y, strict=True):
        border = PLANNED_LINE if is_planned else LINE
        kc = MUTED if is_planned else GREEN
        nodes.append(
            Node(
                key,
                96,
                y,
                label,
                sub,
                kicker,
                w=320,
                h=96,
                border=border,
                kicker_color=kc,
                swatch=color,
                planned=is_planned,
            )
        )
    nodes += [
        Node(
            "gate",
            540,
            262,
            "The gate",
            "sealed tasks · paired evidence",
            "HUMAN-OWNED",
            w=360,
            h=206,
            border=COBALT,
            kicker_color=COBALT,
        ),
        human("adopt", 540, 592, "A person adopts", "no gate: a curriculum", w=360, h=96),
        Node(
            "promote",
            1040,
            262,
            "Promote",
            "the new version goes live",
            "VERIFIED",
            w=340,
            h=96,
            border=GREEN,
            kicker_color=GREEN,
        ),
        Node(
            "reject",
            1040,
            372,
            "Reject",
            "logged, never served",
            "REJECTED",
            w=340,
            h=96,
            border=RED,
            kicker_color=RED,
        ),
        Node(
            "rollback",
            1040,
            482,
            "Roll back",
            "every promotion can be undone",
            "ALWAYS AVAILABLE",
            w=340,
            h=96,
        ),
    ]
    return Diagram(
        "loops",
        "05",
        "Learning loops",
        "Four loops. One gate. A person decides.",
        "Learners propose. Nothing they do changes the definition of better.",
        "2 OF 4 LAYERS LIVE",
        ORANGE,
        nodes=tuple(nodes),
        edges=(
            Edge("context", "gate", color=ORANGE),
            Edge("harness", "gate", dashed=True),
            Edge("model", "gate", dashed=True),
            Edge("environment", "adopt", color=GREEN),
            Edge("gate", "promote", color=GREEN, label="approved"),
            Edge("gate", "reject", color=RED),
            Edge("promote", "rollback", "right", "right", dashed=True),
        ),
        boxes=(
            Box(
                96,
                752,
                1284,
                72,
                fill=PANEL,
                stroke=COBALT,
                content="CONSTITUTION · graders, sealed tasks, budgets · no loop can write it",
                content_color=INK,
                content_size=15,
            ),
        ),
    )


def evaluation() -> Diagram:
    y = 320
    c1, c2, c3, c4 = COLS
    return Diagram(
        "evaluation",
        "06",
        "Evaluation",
        "The grader replays every episode.",
        "Its verdict is the only score that counts. Judges advise.",
        "CLEARED · GRADING BY REPLAY",
        GREEN,
        nodes=(
            Node("episode", c1, y, "Episode", "agent · simulated customer", "TRUSTED"),
            Node("log", c2, y, "Call log", "hash-chained events", "TRUSTED"),
            human("replay", c3, y, "Grader replay", "its own copy of the pack"),
            Node(
                "verdict",
                c4,
                y,
                "Pass or fail",
                "database state vs gold",
                "VERIFIED",
                border=GREEN,
                kicker_color=GREEN,
            ),
            Node(
                "alarm",
                c3,
                540,
                "Tamper alarm",
                "replay and report differ",
                "ALARM",
                border=RED,
                kicker_color=RED,
            ),
            Node(
                "judges",
                c1,
                540,
                "Rubric judges",
                "Langfuse, over traces",
                "ADVISORY · NEVER PROMOTES",
                w=640,
            ),
        ),
        edges=(
            Edge("episode", "log"),
            Edge("log", "replay"),
            Edge("replay", "verdict", color=GREEN),
            Edge("replay", "alarm", "bottom", "top", RED, "mismatch", dashed=True),
        ),
    )


def profiles() -> Diagram:
    cards = (
        (
            "Local",
            "RUNS TODAY",
            GREEN,
            LINE,
            False,
            ("Ollama on a laptop.", "Nothing leaves it.", "Slow; small models."),
        ),
        (
            "Fast",
            "NEXT",
            ORANGE,
            ORANGE,
            False,
            ("Small hosted models.", "Parallel rollouts at", "per-token prices."),
        ),
        (
            "Workstation",
            "AFTER V1",
            MUTED,
            PLANNED_LINE,
            True,
            ("An owned GPU box.", "Open weights with", "per-agent adapters."),
        ),
        (
            "Cloud",
            "NEEDS TERRAFORM APPLY",
            MUTED,
            PLANNED_LINE,
            True,
            ("One EU project.", "Frontier models and", "managed tuning."),
        ),
    )
    boxes: list[Box] = []
    texts: list[Text] = []
    for (name, status, color, border, dashed, lines), x in zip(cards, COLS, strict=True):
        boxes.append(Box(x, 270, CARD_W, 250, fill=GRAPHITE, stroke=border, dashed=dashed))
        texts += [
            Text(x + 24, 310, status, 12, color),
            Text(x + 24, 360, name, 30, INK if not dashed else MUTED, mono=False),
        ]
        texts += [Text(x + 24, 420 + i * 26, line, 15) for i, line in enumerate(lines)]
    texts.append(
        Text(96, 600, "Same grader, same gate and same constitution on every profile.", 16)
    )
    return Diagram(
        "profiles",
        "07",
        "Profiles",
        "One constitution, four machines.",
        "A profile changes only which models the gateway routes to.",
        "1 OF 4 RUNS",
        ORANGE,
        boxes=tuple(boxes),
        texts=tuple(texts),
    )


# Design note 124's amendment: the stack on the Mac, its models on the Mac or on a workstation.
RUNS_W, RUNS_H = 3660, 1640
# Five columns inside the Linux VM, the Mac's host on either side, the workstation last.
C1, C2, C3, C4, C5 = 500, 900, 1300, 1700, 2100
HL, HR, WS = 96, 2520, 2992
# Rows: what runs an episode (A, B), the gateway, what grades and records it (D, E).
RA, RB, RG, RD, RE = 340, 600, 790, 1010, 1200
CW, CH = 320, 130
# The workstation_fast servers' memory split for the whole profile, from `habitat serve-plan
# --profile workstation_fast --commands` (22 Oct 2026): GiB of the 104 GiB budget, of the 119.7
# GiB the OS reports; weights are estimates until step 0 reads them from vLLM's startup log.
WS_SHARES = (
    ("ws_q4b", ":8191", "Qwen3.5-4B", "agent · reflection · person", 9.0, 37.6),
    ("ws_e4b", ":8192", "Gemma 4 E4B", "customer · judges", 16.0, 42.2),
    ("ws_q2b", ":8193", "Qwen3.5-2B", "options qwen2b-*", 4.5, 9.4),
    ("ws_e2b", ":8194", "Gemma 4 E2B", "options e2b-*", 10.0, 14.9),
)
WS_TOTAL_GIB = 119.7
RUN = ORANGE  # the components of a run


def card(node_id: str, x: int, y: int, label: str, sub: str, kicker: str, **kw: object) -> Node:
    """A card of the runs diagram: larger type than the 1600 x 900 diagrams."""
    base: dict[str, object] = {
        "w": CW,
        "h": CH,
        "label_size": 26,
        "sub_size": 15,
        "kicker_size": 13,
    }
    return Node(node_id, x, y, label, sub, kicker, **{**base, **kw})  # type: ignore[arg-type]


def bar(
    x: int, y: int, w: int, total: float, parts: tuple[tuple[str, float, str, bool], ...]
) -> tuple[list[Box], list[Text]]:
    """A memory bar: segments of `total` GiB, each (label, GiB, colour, dashed), labelled below."""
    boxes: list[Box] = []
    texts: list[Text] = []
    at = float(x)
    for i, (label, gib, color, dashed) in enumerate(parts):
        width = round(w * gib / total)
        boxes.append(
            Box(round(at), y, max(width - 4, 4), 28, fill=PANEL, stroke=color, dashed=dashed)
        )
        texts.append(Text(round(at) + 4, y + 50 + (i % 2) * 20, f"{label} {gib:g}", 14, color))
        at += width
    return boxes, texts


def runs() -> Diagram:
    gw_x, gw_w = C2, C5 + CW - C2
    nodes = (
        # The Mac's host, left.
        card("browser", HL, RA, "Browser", "web app · Langfuse", "HOST", w=300, h=100, icon="desk"),
        card(
            "cli",
            HL,
            RA + 130,
            "habitat CLI",
            "make · compose exec",
            "HOST",
            w=300,
            h=100,
            icon="engineer",
        ),
        # Row A: what plays an episode.
        card(
            "control",
            C1,
            RA,
            "Control",
            "orchestrator · event log · jobs",
            "APP",
            h=220,
            icon="overview",
        ),
        card(
            "rollout",
            C2,
            RA,
            "Company agent",
            "DSPy harness · gVisor",
            "RUN · ROLLOUT APP",
            kicker_color=RUN,
            border=RED,
            icon="agent",
            loops=("prompt", "harness"),
        ),
        card(
            "env",
            C3,
            RA,
            "Env runtime",
            "sessions · MCP tools",
            "APP",
            icon="environment",
            loops=("environment",),
        ),
        card(
            "sandbox",
            C4,
            RA,
            "Sandbox pool",
            "4 workers · gVisor",
            "APP",
            border=RED,
            icon="workplace",
            loops=("harness", "environment"),
        ),
        card(
            "learn",
            C5,
            RA,
            "Learn",
            "GEPA · learner rounds",
            "APP",
            icon="recursion",
            loops=("prompt", "harness"),
        ),
        # Row B.
        human(
            "grader",
            C1,
            RB,
            "Grader",
            "τ evaluator · sealed set",
            w=CW,
            h=CH,
            label_size=26,
            sub_size=15,
            kicker_size=13,
            icon="gate",
        ),
        card(
            "customer",
            C3,
            RB,
            "Customer agent",
            "τ user simulator",
            "RUN · IN ENV RUNTIME",
            kicker_color=RUN,
            icon="support",
        ),
        planned(
            "stub",
            C4,
            RB,
            "Stub models",
            "fake-llm · scripted-model",
            "TEST PROFILE",
            w=CW,
            h=CH,
            label_size=26,
            sub_size=15,
            kicker_size=13,
            icon="step",
        ),
        # The gateway, between what calls models and tools and what they reach.
        card(
            "gateway",
            gw_x,
            RG,
            "agentgateway",
            "virtual keys · budgets · routes · :4000 models · :3000 MCP tools",
            "INFRA · ENFORCEMENT",
            w=gw_w,
            h=140,
            border=CYAN,
            kicker_color=CYAN,
            icon="harness",
            loops=("model",),
        ),
        # Row D: what grades and records an episode.
        card("postgres", C1, RD, "Postgres", "event store · job queue", "INFRA", icon="document"),
        card(
            "judges",
            C2,
            RD,
            "LLM judges",
            "rubrics · judge.* roles",
            "RUN · IN GRADER",
            kicker_color=RUN,
            icon="review",
        ),
        card(
            "otel",
            C3,
            RD,
            "OTel collector",
            "OTLP · 400 MiB limit",
            "RUN · OBSERVABILITY",
            kicker_color=RUN,
            icon="timeline",
        ),
        planned(
            "langfuse",
            C4,
            RD,
            "Langfuse",
            "6 services · :3100",
            "RUN · OBSERVABILITY",
            w=CW,
            h=CH,
            label_size=26,
            sub_size=15,
            kicker_size=13,
            kicker_color=RUN,
            icon="trajectories",
        ),
        card(
            "metrics",
            C5,
            RD,
            "Metrics",
            "grades · meter · cost",
            "RUN · IN CONTROL",
            kicker_color=RUN,
            icon="experiments",
        ),
        # Row E.
        card(
            "oneshot",
            C1,
            RE,
            "One-shot jobs",
            "gateway-config · volumes-init",
            "INFRA",
            icon="play",
        ),
        card(
            "envsearch",
            C2,
            RE,
            "envsearch · evalsync",
            "subprocesses of control",
            "APP",
            icon="context",
            loops=("environment",),
        ),
        card(
            "traces",
            C3,
            RE,
            "Trace store",
            "every span",
            "RUN · OBSERVABILITY",
            kicker_color=RUN,
            icon="download",
        ),
        card(
            "usage",
            C4,
            RE,
            "Usage stream",
            "model calls · tokens",
            "RUN · OBSERVABILITY",
            kicker_color=RUN,
            icon="operations",
        ),
        # The Mac's host, right: models, and the way to the workstation.
        card(
            "ollama",
            HR,
            RG,
            "Ollama",
            "local_fast · :11434",
            "MODELS · METAL",
            border=YELLOW,
            kicker_color=YELLOW,
            icon="model",
            loops=("model",),
        ),
        card("tunnel", HR, RD, "SSH tunnel", "ports 8191 to 8194", "HOST", icon="expand"),
        # The workstation.
        card(
            "vllm",
            WS,
            RA,
            "vLLM v0.32.0",
            "workstation_fast · Docker",
            "MODELS · CUDA",
            w=556,
            border=YELLOW,
            kicker_color=YELLOW,
            icon="model",
            loops=("model",),
        ),
        *(
            card(
                key,
                WS,
                500 + i * 120,
                model,
                f"{weights:g} GiB weights · {roles}",
                f"{key.upper()} {port}",
                w=556,
                h=104,
                kicker_color=YELLOW,
                label_size=24,
            )
            for i, (key, port, model, roles, weights, _) in enumerate(WS_SHARES)
        ),
    )

    def top(x: int) -> float:
        return (x - gw_x) / gw_w

    edges = (
        Edge("browser", "control", tb=0.23, label=":8080"),
        Edge("cli", "control", tb=0.82, label="habitat"),
        Edge("control", "grader", "bottom", "top", COBALT, "grade"),
        Edge(
            "control",
            "postgres",
            "left",
            "left",
            label="events",
            ta=0.95,
            via=((480, 549), (480, 1075)),
        ),
        Edge("control", "rollout", label="episodes", ta=0.3, tb=0.5),
        Edge("rollout", "env", label="messages", ta=0.3, tb=0.3),
        Edge("env", "sandbox", label="rules", ta=0.3, tb=0.3),
        Edge("env", "customer", "bottom", "top", label="turns"),
        Edge(
            "rollout", "gateway", "bottom", "top", CYAN, "model + tool calls", tb=top(C2 + CW // 2)
        ),
        Edge(
            "gateway",
            "env",
            "top",
            "left",
            CYAN,
            "MCP tools",
            ta=top(1260),
            tb=0.75,
            via=((1260, 437),),
        ),
        Edge("customer", "gateway", "bottom", "top", CYAN, "model calls", tb=top(C3 + CW // 2)),
        Edge("learn", "gateway", "bottom", "top", CYAN, "reflection", tb=top(C5 + CW // 2)),
        Edge("grader", "judges", "right", "left", COBALT, "rubrics", via=((860, 665), (860, 1075))),
        Edge("judges", "gateway", "top", "bottom", CYAN, "judge calls", tb=top(C2 + CW // 2)),
        Edge("gateway", "otel", "bottom", "top", CYAN, "spans", ta=top(C3 + CW // 2)),
        Edge("otel", "langfuse", label="open spans"),
        Edge("otel", "traces", "bottom", "top", label="all spans", ta=0.3, tb=0.3),
        Edge(
            "otel",
            "usage",
            "bottom",
            "top",
            label="usage",
            ta=0.8,
            via=((1556, 1170), (1860, 1170)),
        ),
        Edge("usage", "metrics", "right", "left", label="meter", via=((2060, 1265), (2060, 1075))),
        Edge("gateway", "ollama", "right", "left", YELLOW, "local_fast", ta=0.464),
        Edge(
            "gateway",
            "tunnel",
            "right",
            "left",
            YELLOW,
            "workstation_fast",
            ta=0.9,
            via=((2480, 916), (2480, 1075)),
        ),
        Edge("tunnel", "vllm", "right", "left", YELLOW, "ssh -L", via=((2920, 1075), (2920, 405))),
    )
    weights = sum(w for *_, w, _ in WS_SHARES)
    ws_boxes, ws_texts = bar(
        WS, 1040, 556, WS_TOTAL_GIB,
        (*((k.removeprefix("ws_"), share, YELLOW, False) for k, _, _, _, _, share in WS_SHARES),
         ("OS", round(WS_TOTAL_GIB - 104, 1), MUTED, True)),
    )  # fmt: skip
    mac_boxes, mac_texts = bar(
        HL, 1470, 2744, 16.0,
        (("macOS and apps", 4.0, MUTED, True), ("Colima VM", 8.0, CYAN, False),
         ("Ollama and host processes", 4.0, YELLOW, False)),
    )  # fmt: skip
    legend = (
        (RUN, False, "RUN COMPONENT"),
        (RED, False, "UNTRUSTED · gVISOR"),
        (COBALT, False, "HUMAN-OWNED"),
        (CYAN, False, "ENFORCEMENT"),
        (YELLOW, False, "MODELS"),
        (PLANNED_LINE, True, "OPTIONAL PROFILE"),
    )
    legend_boxes = [
        Box(
            1300 + i * 380,
            108,
            18,
            18,
            fill=PANEL if dashed else color,
            stroke=color,
            dashed=dashed,
        )
        for i, (color, dashed, _) in enumerate(legend)
    ]
    legend_texts = [
        Text(1330 + i * 380, 123, label, 15, color if color != PLANNED_LINE else MUTED)
        for i, (color, _, label) in enumerate(legend)
    ]
    loop_x = 1300
    legend_texts.append(Text(loop_x, 163, "LEARNING LOOPS", 15, INK))
    for name, color in LOOP_COLORS.items():
        w = round(len(name) * 7.8 + 16)
        loop_x += 190 if name == "model" else 0
        legend_boxes.append(
            Box(
                loop_x,
                148,
                w,
                LOOP_TAG_H,
                fill=color,
                stroke=color,
                content=name.upper(),
                content_color=VOID,
                content_size=12,
            )
        )
        loop_x += w + 24
    boxes = (
        Box(64, 200, 2816, 1380, fill=PANEL, stroke=LINE),  # the Mac
        Box(460, 270, 2000, 1150, fill=VOID, stroke=CYAN, dashed=True),  # its Linux VM
        Box(2960, 200, 620, 1380, fill=PANEL, stroke=YELLOW),  # the workstation
        *legend_boxes,
        *mac_boxes,
        *ws_boxes,
    )
    texts = (
        Text(84, 236, "APPLE SILICON MAC · 10 CORES (4P + 6E) · 16 GB UNIFIED MEMORY", 15, INK),
        Text(480, 304, "COLIMA VM · 6 vCPU · 8 GiB · DOCKER COMPOSE", 15, CYAN),
        Text(2980, 236, "DGX SPARK-CLASS WORKSTATION · 20 ARM CORES", 15, INK),
        Text(2980, 262, "128 GB UNIFIED · 119.7 GiB VISIBLE · 273 GB/s", 15, MUTED),
        Text(
            500,
            1370,
            "VOLUMES  control-data · postgres-data · learn-data · grader-sealed · gateway-config · gateway-data · trace-store · usage-store",
            14,
            MUTED,
        ),
        Text(
            500,
            1396,
            "NETWORKS  core · grader · learning · sealed · judging · jobs · models · tools · sandbox · telemetry · ollama · stub · egress · edge",
            14,
            MUTED,
        ),
        Text(2992, 1020, f"MEMORY · 104 GiB BUDGET · {weights:g} GiB WEIGHTS", 15, INK),
        Text(96, 1456, "MEMORY · 16 GB", 15, INK),
        *legend_texts,
        *mac_texts,
        *ws_texts,
    )
    return Diagram(
        "local-stack",
        "09",
        "Local stack",
        "Local stack architecture",
        "",
        "",
        GREEN,
        nodes=nodes,
        edges=edges,
        boxes=boxes,
        texts=texts,
        width=RUNS_W,
        height=RUNS_H,
    )


DIAGRAMS = (
    overview(),
    architecture(),
    environment(),
    local(),
    cloud(),
    loops(),
    evaluation(),
    profiles(),
    runs(),
)


# ---------------------------------------------------------------------------------------------
# Shared geometry.
# ---------------------------------------------------------------------------------------------


def anchor(n: Node, side: str, t: float = 0.5) -> tuple[int, int]:
    return {
        "left": (n.x, n.y + round(n.h * t)),
        "right": (n.x + n.w, n.y + round(n.h * t)),
        "top": (n.x + round(n.w * t), n.y),
        "bottom": (n.x + round(n.w * t), n.y + n.h),
    }[side]


def route(a: Node, b: Node, e: Edge) -> list[tuple[int, int]]:
    (x1, y1), (x2, y2) = anchor(a, e.sa, e.ta), anchor(b, e.sb, e.tb)
    if e.via:
        return [(x1, y1), *e.via, (x2, y2)]
    horizontal = {"left", "right"}
    if e.sa in horizontal and e.sb in horizontal:
        if e.sa == e.sb:
            far = max(x1, x2) + 40 if e.sa == "right" else min(x1, x2) - 40
            return [(x1, y1), (far, y1), (far, y2), (x2, y2)]
        mid = (x1 + x2) // 2
        return [(x1, y1), (mid, y1), (mid, y2), (x2, y2)]
    if e.sa not in horizontal and e.sb not in horizontal:
        mid = (y1 + y2) // 2
        return [(x1, y1), (x1, mid), (x2, mid), (x2, y2)]
    if e.sa in horizontal:
        return [(x1, y1), (x2, y1), (x2, y2)]
    return [(x1, y1), (x1, y2), (x2, y2)]


def check(d: Diagram) -> None:
    ids = {n.id for n in d.nodes}
    for e in d.edges:
        assert e.a in ids, (d.key, e)
        assert e.b in ids, (d.key, e)
    for n in d.nodes:
        assert len(n.sub) * n.sub_size * 0.6 <= n.w - 32, (d.key, n.id, n.sub)
        assert len(n.label) * n.label_size * 0.55 <= n.w - 32, (d.key, n.id, n.label)
        assert len(n.kicker) * n.kicker_size * 0.6 <= n.w - 72, (d.key, n.id, n.kicker)
        assert n.x + n.w <= d.width - 64, (d.key, n.id)
        assert n.y + n.h <= d.height - 40, (d.key, n.id)
        assert not n.icon or n.icon in ICONS, (d.key, n.id, n.icon)


# ---------------------------------------------------------------------------------------------
# HTML (inline SVG) for local review.
# ---------------------------------------------------------------------------------------------


def svg_text(t: Text) -> str:
    family = MONO_CSS if t.mono else SANS_CSS
    weight = ' font-weight="700"' if t.bold else ""
    anchor = f' text-anchor="{t.anchor}"' if t.anchor != "start" else ""
    return (
        f'<text x="{t.x}" y="{t.y}" font-family="{family}" font-size="{t.size}" '
        f'fill="{t.color}"{weight}{anchor}>{escape(t.body)}</text>'
    )


def svg_box(b: Box) -> str:
    dash = ' stroke-dasharray="6 5"' if b.dashed else ""
    rect = f'<rect x="{b.x}" y="{b.y}" width="{b.w}" height="{b.h}" fill="{b.fill}" stroke="{b.stroke}" stroke-width="1.5"{dash}/>'
    if not b.content:
        return rect
    lines = b.content.split("<br/>")
    lh = b.content_size + 6
    top = b.y + b.h / 2 - (len(lines) - 1) * lh / 2 + b.content_size * 0.35
    spans = "".join(
        f'<text x="{b.x + b.w / 2}" y="{top + i * lh:.1f}" text-anchor="middle" font-family="{MONO_CSS}" '
        f'font-size="{b.content_size}" fill="{b.content_color}">{escape(line)}</text>'
        for i, line in enumerate(lines)
    )
    return rect + spans


def svg_node(n: Node) -> str:
    dash = ' stroke-dasharray="6 5"' if n.planned else ""
    ink = MUTED if n.planned else INK
    parts = [
        f'<rect x="{n.x}" y="{n.y}" width="{n.w}" height="{n.h}" fill="{n.fill}" stroke="{n.border}" stroke-width="1.5"{dash}/>'
    ]
    tx = n.x + 16
    if n.swatch:
        parts.append(f'<rect x="{tx}" y="{n.y + 46}" width="12" height="12" fill="{n.swatch}"/>')
        tx += 24
    if n.kicker:
        parts.append(
            svg_text(
                Text(n.x + 16, n.y + 14 + n.kicker_size, n.kicker, n.kicker_size, n.kicker_color)
            )
        )
    label_y = n.y + 36 + n.label_size
    parts.append(svg_text(Text(tx, label_y, n.label, n.label_size, ink, mono=False)))
    if n.sub:
        default = (n.label_size, n.sub_size) == (22, 14)
        sub_y = (n.y + 86 if n.h > 100 else n.y + 82) if default else label_y + n.sub_size + 14
        parts.append(svg_text(Text(n.x + 16, sub_y, n.sub, n.sub_size, MUTED)))
    if n.icon:
        parts.append(svg_icon(n.icon, n.x + n.w - 40, n.y + 14, 24, n.kicker_color))
    for x, y, w, name in loop_tags(n):
        parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{LOOP_TAG_H}" fill="{LOOP_COLORS[name]}"/>'
            f'<text x="{x + w / 2:g}" y="{y + 16}" text-anchor="middle" font-family="{MONO_CSS}" '
            f'font-size="12" font-weight="700" fill="{VOID}">{escape(name.upper())}</text>'
        )
    return "".join(parts)


def loop_tags(n: Node) -> list[tuple[int, int, int, str]]:
    """(x, y, width, loop) of each tag: right-aligned, straddling the card's bottom edge."""
    tags: list[tuple[int, int, int, str]] = []
    right = n.x + n.w - 12
    for name in reversed(n.loops):
        w = round(len(name) * 7.8 + 16)
        right -= w
        tags.append((right, n.y + n.h - LOOP_TAG_H // 2, w, name))
        right -= 6
    return list(reversed(tags))


def svg_icon(name: str, x: float, y: float, size: float, color: str) -> str:
    """An instrument-set icon: 2px strokes on the 24-unit grid, square caps, miter joins."""
    paths = "".join(
        f'<path d="{"M" + " L".join(f"{px:g} {py:g}" for px, py in line)}"/>'
        for line in ICONS[name]
    )
    return (
        f'<g transform="translate({x:g} {y:g}) scale({size / 24:g})" fill="none" stroke="{color}" '
        f'stroke-width="2" stroke-linecap="square" stroke-linejoin="miter">{paths}</g>'
    )


def svg_edge(d: Diagram, e: Edge) -> str:
    nodes = {n.id: n for n in d.nodes}
    pts = route(nodes[e.a], nodes[e.b], e)
    path = " ".join(f"{'M' if i == 0 else 'L'}{x} {y}" for i, (x, y) in enumerate(pts))
    dash = ' stroke-dasharray="6 5"' if e.dashed else ""
    marker = f"arrow-{e.color.lstrip('#')}"
    out = f'<path d="{path}" fill="none" stroke="{e.color}" stroke-width="2"{dash} marker-end="url(#{marker})"/>'
    if e.label:
        (ax, ay), (bx, by) = pts[len(pts) // 2 - 1], pts[len(pts) // 2]
        mx, my = (ax + bx) / 2, (ay + by) / 2
        w = len(e.label) * 7.8 + 12
        out += f'<rect x="{mx - w / 2:.1f}" y="{my - 11:.1f}" width="{w:.1f}" height="20" fill="{VOID}"/>'
        out += f'<text x="{mx:.1f}" y="{my + 4:.1f}" text-anchor="middle" font-family="{MONO_CSS}" font-size="13" fill="{e.color}">{escape(e.label)}</text>'
    return out


def svg_chrome(d: Diagram) -> str:
    W = d.width  # noqa: N806 - the chip sits at the diagram's own right edge
    chip_w = len(d.chip) * 8.4 + 32
    dash = ' stroke-dasharray="6 5"' if d.chip_dashed else ""
    parts = [
        svg_text(Text(64, 72, f"{d.number} / {d.name.upper()}", 14, ORANGE)),
        svg_text(Text(64, 134, d.headline, 40, INK, mono=False)),
    ]
    if d.sub:
        parts.append(svg_text(Text(64, 184, d.sub, 20, MUTED, mono=False)))
    if d.chip:
        parts += [
            f'<rect x="{W - 64 - chip_w:.1f}" y="52" width="{chip_w:.1f}" height="34" fill="none" stroke="{d.chip_color}" stroke-width="1.5"{dash}/>',
            f'<text x="{W - 64 - chip_w / 2:.1f}" y="74" text-anchor="middle" font-family="{MONO_CSS}" font-size="13" fill="{d.chip_color}">{escape(d.chip)}</text>',
        ]
    return "".join(parts)


def markers(diagrams: tuple[Diagram, ...]) -> str:
    colors = sorted({e.color for d in diagrams for e in d.edges})
    return "".join(
        f'<marker id="arrow-{c.lstrip("#")}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{c}"/></marker>'
        for c in colors
    )


def svg_body(d: Diagram) -> str:
    """Panels first, then edges, then cards and free text, so lines run under the cards."""
    body = (
        svg_chrome(d)
        + "".join(svg_box(b) for b in d.boxes)
        + "".join(svg_edge(d, e) for e in d.edges)
    )
    body += "".join(svg_node(n) for n in d.nodes) + "".join(svg_text(t) for t in d.texts)
    if d.key == "overview":
        for b in d.boxes:
            if b.link:
                body += f'<a href="#{b.link}"><rect x="{b.x}" y="{b.y}" width="{b.w}" height="{b.h}" fill="transparent"/></a>'
    return body


def svg_document(d: Diagram) -> str:
    """One diagram as a standalone SVG file."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{d.width}" height="{d.height}" '
        f'viewBox="0 0 {d.width} {d.height}" role="img" aria-label="{escape(d.headline)}">'
        f'<defs>{markers((d,))}</defs><rect width="{d.width}" height="{d.height}" fill="{VOID}"/>'
        f"{svg_body(d)}</svg>\n"
    )


def html() -> str:
    defs = markers(DIAGRAMS)
    sections = [
        f'<section id="{d.key}"><svg viewBox="0 0 {d.width} {d.height}" role="img" aria-label="{escape(d.headline)}">'
        f'<defs>{defs}</defs><rect width="{d.width}" height="{d.height}" fill="{VOID}"/>{svg_body(d)}</svg></section>'
        for d in DIAGRAMS
    ]
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark">
<title>Habitat diagrams</title>
<style>
:root{{--void:{VOID};--ink:{INK};--muted:{MUTED};--line:{LINE};--orange:{ORANGE}}}
body{{margin:0;background:var(--void);color:var(--ink);font-family:{SANS_CSS}}}
header{{width:min(1392px,calc(100% - 32px));margin:auto;padding:32px 0 8px;border-bottom:1px solid var(--line)}}
header p{{font:12px {MONO_CSS};color:var(--muted);margin:6px 0 0}}
header strong{{font-weight:500;font-size:22px;letter-spacing:-.5px}}
nav{{display:flex;flex-wrap:wrap;gap:16px;margin-top:14px;font:12px {MONO_CSS}}}
nav a{{color:var(--muted);text-decoration:none}}nav a:hover{{color:var(--orange)}}
main{{width:min(1392px,calc(100% - 32px));margin:auto;padding:24px 0 64px;display:grid;gap:24px}}
section svg{{display:block;width:100%;height:auto;border:1px solid var(--line)}}
</style>
</head>
<body>
<header><strong>habitat / diagrams</strong><p>Research Arcade design language · generated by scripts/build_diagrams.py</p>
<nav>{"".join(f'<a href="#{d.key}">{d.number} {escape(d.name)}</a>' for d in DIAGRAMS)}</nav></header>
<main>{"".join(sections)}</main>
</body>
</html>
"""


def main() -> None:
    for d in DIAGRAMS:
        check(d)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "habitat-diagrams.html").write_text(html())
    print(f"wrote {len(DIAGRAMS)} diagrams to {OUT}")
    if "--svg" in sys.argv:
        key = sys.argv[sys.argv.index("--svg") + 1]
        found = next(d for d in DIAGRAMS if d.key == key)
        (OUT / f"{key}.svg").write_text(svg_document(found))
        print(f"wrote {OUT / f'{key}.svg'}")


if __name__ == "__main__":
    main()
