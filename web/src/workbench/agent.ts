// Design note 147 §5 (B147.17, B147.18, B147.25): Agent, from control's `AgentDetail` (note
// 150 §6; the note's `AgentView`). The card with what the agent is doing and its four lines;
// the headline over its last cases; how it got here; where it still fails; what it is told.
// Pure.
import type { components } from "../api/schema";
import { article } from "../floor/agent-now";
import { agentHref, caseHref, casesHref, mapHref, traceHref } from "./address";
import { capital, counted, loopName, type Marked, marked, type Names } from "./words";

type Schemas = components["schemas"];
export type AgentDetail = Schemas["AgentDetail"];
export type AgentsView = Schemas["AgentsView"];
type AgentVersion = Schemas["AgentVersion"];
type Tally = Schemas["Tally"];
type LoopRow = Schemas["LoopRow"];

export interface CardLine {
  readonly label: "Model" | "Instructions" | "Tools" | "Asks a person";
  readonly value: string;
  /** What the line counts, one by one: a tool's title, for Tools. */
  readonly detail: readonly string[];
}

export interface ChangeRow {
  /** "Now", "Tried" or "Start". */
  readonly mark: string;
  readonly kind: "now" | "tried" | "start";
  readonly sentence: string;
  /** The learning loop that decided it, and how: "Learning loop 1 · adopted". */
  readonly decided: string;
}

export interface FailureBar {
  /** Where the grader located the failure and at which tool, in words. */
  readonly label: string;
  readonly count: number;
  /** Its length against the longest bar, from 0 to 1. */
  readonly share: number;
}

export interface ToldLine {
  readonly n: number;
  readonly text: string;
  /** "New in learning loop 3" on a line a change added; none on the others. */
  readonly added: string | null;
}

export interface AgentPageView {
  readonly agent: string;
  readonly name: string;
  /** Its department and what it does there. */
  readonly role: string;
  /** What it is doing, from `agentNow`'s state; none when no run is live. */
  readonly now: {
    readonly state: string;
    readonly words: string;
    readonly traceHref: string | null;
  } | null;
  readonly lines: readonly CardLine[];
  readonly mapHref: string;
  readonly headline: string;
  readonly sub: string | null;
  readonly changes: readonly ChangeRow[];
  readonly failures: readonly FailureBar[];
  /** The agent's failed cases: the bars' counts sum to it. */
  readonly failed: number;
  readonly last: {
    readonly heading: string;
    readonly cells: readonly {
      readonly id: string;
      readonly href: string;
      readonly outcome: Marked;
    }[];
    readonly casesHref: string;
  };
  readonly told: readonly ToldLine[];
  /** Newest first (note 153 §4). */
  readonly versions: readonly VersionView[];
}

/** One version of an agent, in words (note 153 §4, B153.13). */
export interface VersionView {
  readonly n: number;
  readonly loop: number | null;
  readonly current: boolean;
  /** "Version 2 · now · learning loop 6"; "Version 1 · the baseline condition". */
  readonly title: string;
  readonly changes: readonly string[];
  readonly evidence: readonly string[];
  readonly added: readonly string[];
  readonly removed: readonly string[];
  /** "Dev's visits right: 2 of 3 after it, 1 of 3 before." */
  readonly visits: string | null;
  /** "Learning loop 4: New instructions for Dev." */
  readonly tried: readonly string[];
}

function visitsOf(name: string, before: Tally | null | undefined, after: Tally | null | undefined) {
  if (!before || !after || (before.of === 0 && after.of === 0)) return null;
  return `${name}'s visits right: ${after.right} of ${after.of} after it, ${before.right} of ${before.of} before.`;
}

export function versionViewOf(version: AgentVersion, name: string): VersionView {
  const where =
    version.loop == null ? "the baseline condition" : loopName(version.loop).toLowerCase();
  return {
    n: version.n,
    loop: version.loop ?? null,
    current: version.current,
    title: [`Version ${version.n}`, version.current ? "now" : null, where]
      .filter((part) => part !== null)
      .join(" · "),
    changes: version.loop == null ? ["As declared at the start."] : version.changes,
    evidence: version.evidence,
    added: version.added,
    removed: version.removed,
    visits: visitsOf(name, version.before, version.after),
    tried: version.tried.map((c) =>
      `${c.loop == null ? "The baseline condition" : loopName(c.loop)}: ${c.sentence}.`.replace(
        "..",
        ".",
      ),
    ),
  };
}

// --- The landing page and a loop's home (note 153 §3) -------------------------------------

export interface LandingRow {
  readonly agent: string;
  readonly name: string;
  /** "version 2". */
  readonly version: string;
  /** "New instructions for Dev · learning loop 6"; "As declared at the start". */
  readonly latest: string;
  /** "2 of 3 visits right, up from 1"; "No visits in the runs of the processes". */
  readonly visits: string;
  readonly href: string;
}

export interface LandingGroup {
  readonly department: string;
  readonly rows: readonly LandingRow[];
}

export interface Landing {
  readonly headline: string;
  readonly groups: readonly LandingGroup[];
}

function visitWords(now: Tally, start: Tally): string {
  if (now.of === 0 && start.of === 0) return "No visits in the runs of the processes";
  const against =
    now.right > start.right
      ? `up from ${start.right}`
      : now.right < start.right
        ? `down from ${start.right}`
        : "as at the start";
  return `${now.right} of ${counted(now.of, "visit", "visits")} right, ${against}`;
}

/** Every agent by department (B153.11). `asDeclared` draws them as the baseline condition had
 * them: each at version 1, its visits then. */
export function landingOf(
  view: AgentsView,
  names: Names,
  experiment: string | null,
  asDeclared = false,
  /** Where the environment declares an agent, for one no run of the processes placed. */
  declaredIn: (agent: string) => string | null = () => null,
): Landing {
  const order: string[] = [];
  const byDepartment = new Map<string, LandingRow[]>();
  for (const row of view.agents) {
    const department =
      names.department(row.department || declaredIn(row.agent) || "") || "Elsewhere";
    if (!byDepartment.has(department)) {
      byDepartment.set(department, []);
      order.push(department);
    }
    const latest = !asDeclared && row.latest ? row.latest : null;
    byDepartment.get(department)?.push({
      agent: row.agent,
      name: row.name,
      version: `version ${asDeclared ? 1 : row.version}`,
      latest: latest
        ? `${latest.sentence} · ${loopName(latest.loop).toLowerCase()}`
        : "As declared at the start",
      visits: asDeclared
        ? visitWords(row.baseline, row.baseline)
        : visitWords(row.now, row.baseline),
      href: agentHref(row.agent, experiment),
    });
  }
  const changed = view.agents.filter((row) => row.version > 1).length;
  const departments = order.length;
  return {
    headline: asDeclared
      ? `As declared at the start: ${counted(view.agents.length, "agent", "agents")}, each at version 1.`
      : `${counted(view.agents.length, "agent", "agents")} in ${counted(departments, "department", "departments")}. ${
          changed === 0
            ? "No learning loop has made a new version yet."
            : `${changed} ${changed === 1 ? "has a version" : "have a version"} made by a learning loop.`
        }`,
    groups: order.map((department) => ({
      department,
      rows: byDepartment.get(department) ?? [],
    })),
  };
}

const CLAUSE =
  /The (?:models|context|harness|environment) step: .*?(?=\s+The (?:models|context|harness|environment) step: |\s+In the run of the processes|$)/gs;

/** A loop's finding as one sentence per step, in order. */
export function stepsOf(finding: string | null | undefined): readonly string[] {
  return finding ? [...finding.matchAll(CLAUSE)].map((m) => m[0].trim()) : [];
}

export interface AgentLoopHome {
  readonly agent: string;
  readonly headline: string;
  readonly sub: string | null;
  readonly steps: readonly string[];
  readonly others: string;
}

/** Agent's home for a learning loop (B153.12): its agent's version at the start and at the
 * end, each step in words, and the other agents unchanged. */
export function agentLoopHomeOf(
  row: LoopRow,
  loops: readonly LoopRow[],
  view: AgentsView | null,
  names: Names,
): AgentLoopHome {
  const name = row.agent_name || names.agent(row.agent);
  const before = loops.filter(
    (l) => l.agent === row.agent && l.verdict === "adopted" && l.loop < row.loop,
  ).length;
  const start = before + 1;
  const adopted = row.verdict === "adopted";
  const headline = row.running
    ? `${name}: version ${start} at the start of ${loopName(row.loop).toLowerCase()}, which is still running.`
    : adopted
      ? `${name}: version ${start} at the start of ${loopName(row.loop).toLowerCase()}, version ${start + 1} at its end.`
      : `${name}: nothing adopted in ${loopName(row.loop).toLowerCase()}; version ${start} stays.`;
  const others = (view?.agents ?? []).filter((a) => a.agent !== row.agent).map((a) => a.name);
  const steps = stepsOf(row.finding);
  const opening = row.finding?.split(/(?<=\.)\s+(?=The (?:models|context) step: )/)[0] ?? null;
  return {
    agent: row.agent,
    headline,
    sub:
      opening && opening !== row.finding
        ? opening.replace(/^Learning loop \d+: [^:]+: /, "")
        : null,
    steps,
    others: others.length === 0 ? "" : `Not changed in this loop: ${others.join(", ")}.`,
  };
}

/** What an agent is doing, in the workbench's words for `agentNow`'s seven states. "Trial"
 * is on no workbench page (note 147 §7): the map says "Active lab". */
export function nowWords(state: string, names: Names): string {
  switch (state) {
    case "at_your_door":
      return `Waiting for ${names.person}`;
    case "sealed":
      return "Being graded under seal";
    case "on_trial":
      return "In the active lab";
    case "studied":
      return "Being studied";
    case "working":
      return `Working on ${article(names.vocabulary.case)}`;
    case "set_aside":
      return "Set aside";
    case "free":
      return "At its desk";
    default:
      return capital(state.replaceAll("_", " "));
  }
}

export const NOT_LOCATED = "not located";

/** A kind of failure in words (note 147 §5): where the grader located it, at which tool. */
export function failureWords(
  kind: string,
  title: string | null | undefined,
  tool: string | null | undefined,
): string {
  const at = title?.trim() || tool?.trim() || "";
  const named = (words: string, joint: string) => (at === "" ? words : `${words}${joint}${at}`);
  switch (kind) {
    case "missing_write":
      return named("never made", ": ");
    case "wrong_write":
      return named("made wrongly", ": ");
    case "tool_error":
      return named("a tool error", " at ");
    case "transfer":
      return "handed to a person";
    case "communication":
      return "a wrong reply";
    case "misroute":
      return "sent to the wrong step";
    default:
      return named(kind.replaceAll("_", " "), ": ");
  }
}

function barsOf(detail: AgentDetail): { bars: readonly FailureBar[]; failed: number } {
  const counts = new Map<string, number>();
  for (const failure of detail.failures) {
    const label = failureWords(failure.kind, failure.title, failure.tool);
    counts.set(label, (counts.get(label) ?? 0) + failure.count);
  }
  // A failure the grader did not locate is counted, under its own bar.
  if (detail.not_located > 0)
    counts.set(NOT_LOCATED, (counts.get(NOT_LOCATED) ?? 0) + detail.not_located);
  const longest = Math.max(0, ...counts.values());
  const bars = [...counts.entries()]
    .filter(([, count]) => count > 0)
    .sort((a, b) => (a[0] === NOT_LOCATED ? 1 : b[0] === NOT_LOCATED ? -1 : b[1] - a[1]))
    .map(([label, count]) => ({ label, count, share: longest === 0 ? 0 : count / longest }));
  return { bars, failed: bars.reduce((sum, bar) => sum + bar.count, 0) };
}

function linesOf(detail: AgentDetail): readonly CardLine[] {
  const titles = detail.tools.map((tool) => tool.title?.trim() || tool.tool);
  const irreversible = detail.tools.filter((tool) => tool.kind === "irreversible_write").length;
  const added = detail.instructions.filter((line) => line.new_in_loop != null).length;
  const lines: CardLine[] = [
    { label: "Model", value: detail.model?.trim() || "not recorded", detail: [] },
    {
      label: "Instructions",
      value:
        counted(detail.instructions.length, "line", "lines") +
        (added > 0 ? `, ${added} added by a change` : ""),
      detail: [],
    },
    {
      label: "Tools",
      value:
        counted(detail.tools.length, "tool", "tools") +
        (irreversible > 0 ? `, ${irreversible} that cannot be undone` : ""),
      detail: titles,
    },
  ];
  // Whom it asks above which limit: only where the workspace declares a control for its role.
  if (detail.asks.length > 0) {
    lines.push({
      label: "Asks a person",
      value: detail.asks
        .map((ask) => {
          const above =
            ask.above == null ? "" : `, above ${ask.above}${ask.unit ? ` ${ask.unit}` : ""}`;
          const actions =
            ask.actions.length > 0
              ? ` (${ask.actions.map((a) => a.replaceAll("_", " ")).join(", ")})`
              : "";
          return `the ${ask.role.replaceAll("_", " ")}${above}${actions}`;
        })
        .join("; "),
      detail: [],
    });
  }
  return lines;
}

const CHANGE_MARK = { now: "Now", tried: "Tried", start: "Start" } as const;

function headlineOf(detail: AgentDetail, names: Names): string {
  const { last, baseline } = detail.headline;
  const { vocabulary } = names;
  if (last.of === 0) return `${detail.name} has handled no ${vocabulary.case} yet.`;
  const count = `${last.right} of ${detail.name}'s last ${counted(last.of, vocabulary.case, vocabulary.cases)} ended right`;
  if (baseline.of === 0) return `${count}.`;
  if (baseline.of !== last.of)
    return `${count}, against ${baseline.right} of ${baseline.of} at the baseline condition.`;
  const against =
    last.right > baseline.right
      ? `up from ${baseline.right} at the baseline condition`
      : last.right < baseline.right
        ? `down from ${baseline.right} at the baseline condition`
        : "the same as at the baseline condition";
  return `${count}, ${against}.`;
}

export function agentPageOf(
  detail: AgentDetail,
  names: Names,
  experiment: string | null = null,
): AgentPageView {
  const { bars, failed } = barsOf(detail);
  const now = detail.now ?? null;
  const top = bars.find((bar) => bar.label !== NOT_LOCATED);
  // Newest first: by learning loop, the start last, the order served kept inside a loop.
  const changes = detail.changes
    .map((change, index) => ({ change, index }))
    .sort(
      (a, b) =>
        (b.change.loop ?? Number.NEGATIVE_INFINITY) - (a.change.loop ?? Number.NEGATIVE_INFINITY) ||
        a.index - b.index,
    )
    .map(
      ({ change }): ChangeRow => ({
        mark: CHANGE_MARK[change.mark],
        kind: change.mark,
        sentence: change.sentence,
        decided:
          change.loop == null
            ? "Baseline condition"
            : `${loopName(change.loop)} · ${change.mark === "tried" ? "not adopted" : "adopted"}`,
      }),
    );
  return {
    agent: detail.agent,
    name: detail.name,
    // Where it works, and what it does there when that says more than the department's name.
    role: [names.department(detail.department), detail.title]
      .filter((part, index, parts) => part !== "" && parts.indexOf(part) === index)
      .join(" · "),
    now: now
      ? {
          state: now.state,
          words: nowWords(now.state, names),
          // Nothing of a case under seal is linked (B147.4).
          traceHref:
            now.case && now.state !== "sealed"
              ? traceHref({ run: now.run ?? null, case: now.case }, null, experiment)
              : null,
        }
      : null,
    lines: linesOf(detail),
    mapHref: mapHref({ agent: detail.agent }),
    headline: headlineOf(detail, names),
    sub:
      top && failed > 0
        ? `Where ${detail.name}'s step is the one that fails, it is most often ${top.label} (${top.count} of ${failed}).`
        : null,
    changes,
    failures: bars,
    failed,
    last: {
      heading: `Last ${counted(detail.last_cases.length, names.vocabulary.case, names.vocabulary.cases)}`,
      cells: detail.last_cases.map((c) => ({
        id: `${c.run}/${c.case}`,
        href: caseHref({ run: c.run, case: c.case }, experiment),
        outcome: marked(c.outcome),
      })),
      casesHref: casesHref({ agent: detail.agent }, experiment),
    },
    versions: (detail.versions ?? []).map((v) => versionViewOf(v, detail.name)),
    told: [...detail.instructions]
      .sort((a, b) => a.n - b.n)
      .map((line) => ({
        n: line.n,
        text: line.text,
        added:
          line.new_in_loop == null ? null : `New in ${loopName(line.new_in_loop).toLowerCase()}`,
      })),
  };
}
