"""The configuration frontier's report (design note 123 §6). Pure: the run's state in,
Markdown and one SVG chart per agent out.

The experiment once, an overview row per agent, then one section per agent: its arms by model,
reasoning level and plain or tuned (never by option), the frontier chart, what tuning bought
per model, the model x tuning interaction, substitution claims and the tuned artefacts.
Nothing is pooled across agents.
"""

import math
import statistics
from collections.abc import Mapping, Sequence
from html import escape
from itertools import combinations
from typing import Final

from .cfrontier import (
    CfState,
    Interaction,
    configuration,
    configurations,
    interaction,
    outcomes_of,
    parse_key,
    plays_of,
    substitution,
    tuning_effect,
)
from .cfrontier_types import CfPlay, RegisteredAgent
from .comparison import CheaperClaim
from .domain import Value
from .environment import beta_quantile, posterior
from .frontier import ArmRecord, frontier_probability, on_frontier
from .gate import t_quantile
from .model_arms import arm_label
from .simulators import MemberCounts, Sensitivity, simulator_sensitivity

WIDTH: Final = 640
HEIGHT: Final = 400
PAD: Final = 56
INK: Final = "#1f2933"
MUTED: Final = "#7b8794"
GRID: Final = "#e4e7eb"
SERIES: Final = ("#2f6fde", "#d9480f", "#2b8a3e", "#9c36b5", "#c92a2a", "#0b7285")


class ConfigStats(Value):
    key: str
    model: str
    reasoning: str
    tuned: bool
    episodes: int
    graded: int
    passes: int
    success: float
    success_low: float
    success_high: float
    cost: float
    cost_low: float
    cost_high: float
    input_tokens: float
    output_tokens: float
    cached_tokens: float
    seconds: float
    probability: float
    on_frontier: bool
    stopped: int | None


class CfReport(Value):
    markdown: str
    charts: dict[str, str]


def _mean(values: Sequence[float]) -> float:
    return statistics.fmean(values) if values else 0.0


def _cost_interval(costs: Sequence[float]) -> tuple[float, float]:
    if len(costs) < 2:
        mean = _mean(costs)
        return mean, mean
    mean = statistics.fmean(costs)
    half = t_quantile(0.975, len(costs) - 1) * statistics.stdev(costs) / math.sqrt(len(costs))
    return max(0.0, mean - half), mean + half


def config_stats(state: CfState, agent: RegisteredAgent, *, seed: int) -> tuple[ConfigStats, ...]:
    found = plays_of(state, agent.agent)
    stopped = {s.config: s.block for s in state.stopped if s.agent == agent.agent}
    keys = [k for k in configurations(agent) if found.get(k)]
    records = [ArmRecord(arm=k, outcomes=tuple(outcomes_of(found[k]))) for k in keys]
    records = [r for r in records if r.outcomes]
    assert state.registration is not None
    samples = state.registration.statistics.samples
    probability = frontier_probability(records, seed=seed, samples=samples) if records else {}
    rows: list[ConfigStats] = []
    for key in keys:
        plays = found[key]
        graded = [p for p in plays if p.passed is not None]
        passes = sum(1 for p in graded if p.passed)
        a, b = posterior(passes, len(graded))
        costs = [p.usd or 0.0 for p in graded]
        low, high = _cost_interval(costs)
        _, arm, tuned = parse_key(key)
        chosen = agent.arms[arm]
        rows.append(
            ConfigStats(
                key=key, model=chosen.model, reasoning=chosen.reasoning, tuned=tuned,
                episodes=len(plays), graded=len(graded), passes=passes, success=a / (a + b),
                success_low=beta_quantile(0.025, a, b), success_high=beta_quantile(0.975, a, b),
                cost=_mean(costs), cost_low=low, cost_high=high,
                input_tokens=_mean([p.input_tokens for p in plays]),
                output_tokens=_mean([p.output_tokens for p in plays]),
                cached_tokens=_mean([p.cached_input_tokens for p in plays]),
                seconds=_mean([p.seconds for p in plays]),
                probability=probability.get(key, 0.0), on_frontier=False,
                stopped=stopped.get(key),
            )
        )  # fmt: skip
    # A point is (success, cost): higher success and lower cost are better (note 106).
    flags = on_frontier([(r.success, r.cost) for r in rows])
    return tuple(r.model_copy(update={"on_frontier": f}) for r, f in zip(rows, flags, strict=True))


def _name(row: ConfigStats) -> str:
    return f"{row.model} @ {row.reasoning}, {'tuned' if row.tuned else 'plain'}"


def _substitutions(
    state: CfState, rows: Sequence[ConfigStats]
) -> list[tuple[ConfigStats, ConfigStats, CheaperClaim]]:
    assert state.registration is not None
    rule = state.registration.statistics
    pairs = [
        (a, b) if a.cost < b.cost else (b, a)
        for a, b in combinations(rows, 2)
        if a.cost != b.cost and min(a.graded, b.graded) >= 2
    ]
    agent = parse_key(rows[0].key)[0] if rows else ""
    found = plays_of(state, agent)
    return [
        (
            cheap, costly,
            substitution(
                outcomes_of(found[cheap.key]), outcomes_of(found[costly.key]), alpha=rule.alpha,
                margin=rule.margin, family=len(pairs),
            ),
        )
        for cheap, costly in pairs
    ]  # fmt: skip


def _chart(agent: RegisteredAgent, rows: Sequence[ConfigStats]) -> str:
    """Success against cost per episode: plain hollow, tuned filled, an arrow from each arm's
    plain to its tuned configuration, and the frontier line."""
    if not rows:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}"></svg>'
    top = max(r.cost for r in rows) or 1.0
    span = top * 1.15

    def x(cost: float) -> float:
        return PAD + (WIDTH - 2 * PAD) * cost / span

    def y(success: float) -> float:
        return HEIGHT - PAD - (HEIGHT - 2 * PAD) * success

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="sans-serif" font-size="11">',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>',
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" '
        f'markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{MUTED}"/></marker>'
        "</defs>",
    ]
    for tick in (0.0, 0.25, 0.5, 0.75, 1.0):
        parts.append(
            f'<line x1="{PAD}" x2="{WIDTH - PAD}" y1="{y(tick):.1f}" y2="{y(tick):.1f}" '
            f'stroke="{GRID}"/><text x="{PAD - 8}" y="{y(tick) + 4:.1f}" text-anchor="end" '
            f'fill="{MUTED}">{tick:.0%}</text>'
        )
    for step in range(5):
        cost = span * step / 4
        parts.append(
            f'<text x="{x(cost):.1f}" y="{HEIGHT - PAD + 18}" text-anchor="middle" '
            f'fill="{MUTED}">${cost:.4f}</text>'
        )
    parts.append(
        f'<text x="{WIDTH / 2}" y="{HEIGHT - 12}" text-anchor="middle" fill="{INK}">'
        "cost per episode (agent tokens priced as hosted, USD)</text>"
        f'<text x="16" y="{HEIGHT / 2}" text-anchor="middle" fill="{INK}" '
        f'transform="rotate(-90 16 {HEIGHT / 2})">success</text>'
        f'<text x="{PAD}" y="24" fill="{INK}" font-size="13">'
        f"{escape(agent.agent)} ({escape(agent.department)})</text>"
    )
    frontier = sorted((r for r in rows if r.on_frontier), key=lambda r: r.cost)
    if len(frontier) > 1:
        points = " ".join(f"{x(r.cost):.1f},{y(r.success):.1f}" for r in frontier)
        parts.append(
            f'<polyline points="{points}" fill="none" stroke="{INK}" stroke-dasharray="4 3"/>'
        )
    by_arm: dict[int, dict[bool, ConfigStats]] = {}
    for row in rows:
        by_arm.setdefault(parse_key(row.key)[1], {})[row.tuned] = row
    for arm, pair in sorted(by_arm.items()):
        colour = SERIES[arm % len(SERIES)]
        plain, tuned = pair.get(False), pair.get(True)
        if plain is not None and tuned is not None:
            parts.append(
                f'<line x1="{x(plain.cost):.1f}" y1="{y(plain.success):.1f}" '
                f'x2="{x(tuned.cost):.1f}" y2="{y(tuned.success):.1f}" stroke="{MUTED}" '
                'marker-end="url(#arrow)"/>'
            )
        for row in (plain, tuned):
            if row is None:
                continue
            fill = colour if row.tuned else "#ffffff"
            parts.append(
                f'<circle cx="{x(row.cost):.1f}" cy="{y(row.success):.1f}" r="6" '
                f'fill="{fill}" stroke="{colour}" stroke-width="2"><title>'
                f"{escape(_name(row))}: {row.success:.0%}, ${row.cost:.4f}</title></circle>"
            )
        label = agent.arms[arm]
        parts.append(
            f'<text x="{WIDTH - PAD + 4}" y="{40 + 16 * arm}" fill="{colour}" '
            f'text-anchor="end">{escape(arm_label(label))}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts)


def member_sensitivity(
    agent: RegisteredAgent, first: Sequence[CfPlay], second: Sequence[CfPlay]
) -> Sensitivity | None:
    """B122.18: the paired effect of `second` over `first` per simulator member, on the tasks
    both graded; none without a pool."""
    if not agent.members:
        return None
    other = {p.task_id: p.passed for p in second if p.passed is not None}
    pairs = [(p.task_id, p.passed, other[p.task_id]) for p in first if p.task_id in other]
    pool = sorted(set(agent.members))
    counts = [
        MemberCounts(
            member=m,
            wins=sum(1 for t, a, b in pairs if agent.member(t) == m and b and not a),
            losses=sum(1 for t, a, b in pairs if agent.member(t) == m and a and not b),
            pairs=sum(1 for t, _, _ in pairs if agent.member(t) == m),
        )
        for m in pool
    ]
    return simulator_sensitivity(counts)


def _sensitive_note(found: Sensitivity | None) -> str:
    if found is None or not found.sensitive:
        return ""
    effects = ", ".join(f"{m} {e:+.0%}" for m, e in sorted(found.effects.items()))
    return f"simulator-sensitive ({effects}; p {found.p:.3f})"


def _tokens(plays: Sequence[CfPlay]) -> int:
    return sum(p.input_tokens + p.output_tokens + p.other_tokens for p in plays)


def render_cfrontier(
    state: CfState, *, experiment: str, run: str, prices_date: str | None, seed: int = 0
) -> CfReport:
    registration = state.registration
    assert registration is not None
    rule = registration.statistics
    lines = [
        f"# Configuration frontier `{experiment}`, run `{run}`",
        "",
        f"Profile `{registration.profile}`. "
        + ("**Dev run: not a result.** " if registration.dev else "")
        + "Cost axis: agent tokens priced as hosted models"
        + (f" (price table retrieved {prices_date})" if prices_date else "")
        + ", call seconds beside them.",
        "",
        "## Experiment",
        "",
        f"- Registration: spec `{registration.spec[:19]}`, seed {registration.seed}.",
        f"- Statistics: alpha {rule.alpha} per agent (Bonferroni over its substitution claims), "
        f"margin {rule.margin:.0%}, futility below {rule.futility}, blocks of {rule.block}, "
        f"cap {rule.cap}.",
        (
            f"- Simulator: the {registration.customers.mode} pool "
            f"{', '.join(registration.customers.pool)} (draw `{(registration.draw or '')[:19]}`); "
            "each task meets its drawn member in every configuration, and every effect is also "
            "read per member (note 122)."
            if registration.customers.pooled
            else "- Simulator: the profile's own customer route, the same for every configuration."
        ),
    ]
    agent_tokens: dict[str, int] = {}
    for agent in registration.agents:
        tuning = sum(t.tokens for t in state.tuned if t.agent == agent.agent)
        plays = [p for ps in plays_of(state, agent.agent).values() for p in ps]
        agent_tokens[agent.agent] = tuning + _tokens(plays)
        cap = int(registration.budget_tokens * agent.budget_share)
        lines.append(
            f"- `{agent.agent}`: {agent_tokens[agent.agent]:,} tokens of its {cap:,} "
            f"(tuning {tuning:,}, evaluation {_tokens(plays):,}); call seconds "
            f"{sum(p.seconds for p in plays):,.0f}."
        )
    lines += [
        "",
        "## Overview",
        "",
        "One row per agent; nothing is pooled across agents.",
        "",
        "| Agent | Department | Configurations | On the frontier | Cheapest on the frontier "
        "| Claims made |",
        "|---|---|---|---|---|---|",
    ]
    sections: list[str] = []
    charts: dict[str, str] = {}
    for agent in registration.agents:
        rows = config_stats(state, agent, seed=seed)
        claims = _substitutions(state, rows)
        frontier = sorted((r for r in rows if r.on_frontier), key=lambda r: r.cost)
        cheapest = _name(frontier[0]) if frontier else "none"
        made = sum(1 for _, _, c in claims if c.claimed)
        lines.append(
            f"| {agent.agent} | {agent.department} | {len(rows)} | {len(frontier)} "
            f"| {cheapest} | {made} |"
        )
        charts[agent.agent] = _chart(agent, rows)
        sections += _agent_section(state, agent, rows, claims, seed=seed)
    lines += ["", *sections, "## Reproduce", "", f"`habitat experiment {experiment} --seed "
              f"{registration.seed} --report`", ""]  # fmt: skip
    return CfReport(markdown="\n".join(lines), charts=charts)


def _agent_section(
    state: CfState,
    agent: RegisteredAgent,
    rows: Sequence[ConfigStats],
    claims: Sequence[tuple[ConfigStats, ConfigStats, CheaperClaim]],
    *,
    seed: int,
) -> list[str]:
    found = plays_of(state, agent.agent)
    lines = [
        f"## Agent `{agent.agent}` ({agent.department})",
        "",
        "### Arms",
        "",
        "| Model | Reasoning | Plain or tuned | Success (95% interval) | Cost per episode "
        "(95% interval) | Tokens in, out, cached | Call seconds | P(frontier) | Stopped |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r.model} | {r.reasoning} | {'tuned' if r.tuned else 'plain'} "
            f"| {r.success:.0%} [{r.success_low:.0%}, {r.success_high:.0%}] ({r.passes}/"
            f"{r.graded}) | ${r.cost:.4f} [{r.cost_low:.4f}, {r.cost_high:.4f}] "
            f"| {r.input_tokens:,.0f}, {r.output_tokens:,.0f}, {r.cached_tokens:,.0f} "
            f"| {r.seconds:,.1f} | {r.probability:.2f} "
            f"| {'after block ' + str(r.stopped) if r.stopped else ''} |"
        )
    if agent.members:
        pool = sorted(set(agent.members))
        lines += [
            "",
            "### Per simulator",
            "",
            "Passes of graded episodes on each member's tasks (note 122); the members' tasks "
            "differ, so compare configurations within a column.",
            "",
            "| Model | Reasoning | Plain or tuned | " + " | ".join(pool) + " |",
            "|---|---|---|" + "---|" * len(pool),
        ]
        for r in rows:
            graded = [p for p in found.get(r.key, []) if p.passed is not None]
            cells = [
                f"{sum(1 for p in mine if p.passed)}/{len(mine)}"
                for m in pool
                for mine in ([p for p in graded if agent.member(p.task_id) == m],)
            ]
            lines.append(
                f"| {r.model} | {r.reasoning} | {'tuned' if r.tuned else 'plain'} | "
                + " | ".join(cells)
                + " |"
            )
    lines += [
        "",
        "### Frontier",
        "",
        f"![Configuration frontier of {agent.agent}](frontier-{agent.agent}.svg)",
        "",
        "Plain configurations hollow, tuned filled; an arrow from each model's plain to its "
        "tuned configuration; the dashed line joins the configurations on the frontier.",
        "",
        "### What tuning bought, per model",
        "",
        "| Model | Reasoning | Gain in success (95% interval) | Tasks won, lost, paired "
        "| Change in cost per episode | Tuning tokens | Note |",
        "|---|---|---|---|---|---|---|",
    ]
    plain_tuned: dict[int, tuple[list[object], list[object]]] = {}
    for index, arm in enumerate(agent.arms):
        plain = outcomes_of(found.get(f"{agent.agent}:{index}:plain", ()))
        tuned = outcomes_of(found.get(f"{agent.agent}:{index}:tuned", ()))
        plain_tuned[index] = (list(plain), list(tuned))
        effect = tuning_effect(plain, tuned)
        record = state.tuning_of(agent.agent, index)
        note = record.note if record is not None else "not tuned"
        if record is not None and record.tuned is None:
            note = note or "no round found anything better: tuned is plain"
        sensitive = _sensitive_note(
            member_sensitivity(
                agent,
                found.get(f"{agent.agent}:{index}:plain", []),
                found.get(f"{agent.agent}:{index}:tuned", []),
            )
        )
        note = "; ".join(n for n in (note, sensitive) if n)
        lines.append(
            f"| {arm.model} | {arm.reasoning} | {effect.estimate:+.0%} [{effect.low:+.0%}, "
            f"{effect.high:+.0%}] | {effect.wins}, {effect.losses}, {effect.tasks} "
            f"| ${effect.cost_change:+.4f} | {record.tokens if record else 0:,} | {note} |"
        )
    lines += ["", "### Model and tuning interaction", ""]
    pairs = list(combinations(range(len(agent.arms)), 2))
    if not pairs:
        lines.append("One model: no interaction to estimate.")
    else:
        lines += [
            "Each row: the first model's tuning gain minus the second's, on the tasks all four "
            "configurations played; a positive value means tuning helped the first model more.",
            "",
            "| First model | Second model | Interaction (95% bootstrap interval) | Tasks |",
            "|---|---|---|---|",
        ]
        for a, b in pairs:
            found_i: Interaction = interaction(
                *plain_tuned[a],
                *plain_tuned[b],
                seed=seed,  # type: ignore[arg-type]
            )
            lines.append(
                f"| {arm_label(agent.arms[a])} | {arm_label(agent.arms[b])} "
                f"| {found_i.estimate:+.2f} [{found_i.low:+.2f}, {found_i.high:+.2f}] "
                f"| {found_i.tasks} |"
            )
    lines += [
        "",
        "### Substitution claims",
        "",
        '"As good, cheaper": success no worse than the margin (Tango\'s lower bound) and cost '
        "lower (the paired log-cost bound), each at the agent's Bonferroni share of alpha.",
        "",
        "| Cheaper configuration | Compared with | Success difference, lower bound "
        "| Log-cost difference, upper bound | Verdict |",
        "|---|---|---|---|---|",
    ]
    for cheap, costly, claim in claims:
        verdict = (
            "claimed"
            if claim.claimed
            else "not claimed: " + ", ".join(claim.failing) + " part fails"
        )
        sensitive = _sensitive_note(
            member_sensitivity(agent, found.get(costly.key, []), found.get(cheap.key, []))
        )
        verdict = "; ".join(v for v in (verdict, sensitive) if v)
        upper = "n/a" if math.isinf(claim.cost_upper) else f"{claim.cost_upper:+.3f}"
        lines.append(
            f"| {_name(cheap)} | {_name(costly)} | {claim.success_lower:+.0%} | {upper} "
            f"| {verdict} |"
        )
    if not claims:
        lines.append("| none | | | | too few paired tasks |")
    lines += [
        "",
        "### Tuned artefacts",
        "",
        "| Model | Reasoning | Context | Harness |",
        "|---|---|---|---|",
    ]
    for index, arm in enumerate(agent.arms):
        config = configuration(state, f"{agent.agent}:{index}:tuned")
        lines.append(
            f"| {arm.model} | {arm.reasoning} | `{config.context[:12]}` "
            f"| `{(config.harness or 'none')[:12]}` |"
        )
    lines.append("")
    return lines


def chart_files(report: CfReport) -> Mapping[str, str]:
    """The report's charts by file name, beside report.md."""
    return {f"frontier-{agent}.svg": svg for agent, svg in report.charts.items()}
