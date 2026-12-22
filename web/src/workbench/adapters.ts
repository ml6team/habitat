// The desk's proposal card (note 163 §8): an adapter version a person approves or refuses for
// this environment, with its report read the way the person decides on it: the blocking checks,
// the fields it left unread, and the shape the load would have.
import type { AdaptersView, AdapterVersion } from "../replay/adapters";

export interface AdapterCheck {
  readonly name: string;
  readonly passed: boolean;
  readonly problems: readonly string[];
}

export interface AdapterCard {
  readonly digest: string;
  readonly title: string;
  readonly who: string;
  readonly passed: boolean;
  readonly checks: readonly AdapterCheck[];
  readonly unread: readonly string[];
  readonly shape: readonly string[];
}

export interface AdapterDecided {
  readonly digest: string;
  readonly what: string;
  readonly state: string;
  readonly who: string;
  readonly reason: string;
}

const STATE: Record<AdapterVersion["state"], string> = {
  tried: "Tried, not proposed",
  proposed: "Waiting",
  approved: "Approved",
  refused: "Refused",
  retired: "Retired",
};

function record(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function checksOf(report: Record<string, unknown>): AdapterCheck[] {
  return Object.entries(record(report.checks)).flatMap(([name, found]) => {
    if (found === null || typeof found !== "object") return [];
    const check = record(found);
    const problems = Array.isArray(check.problems)
      ? check.problems.map((p) => String(record(p).message ?? ""))
      : [];
    return [{ name, passed: check.passed === true, problems }];
  });
}

function unreadOf(report: Record<string, unknown>): string[] {
  if (!Array.isArray(report.unread)) return [];
  return report.unread.map((u) => {
    const field = record(u);
    const fill = typeof field.fill === "number" ? ` (in ${Math.round(field.fill * 100)}%)` : "";
    return `${String(field.stream ?? "")}: ${String(field.field ?? "")}${fill}`;
  });
}

function share(value: unknown): string {
  return typeof value === "number" ? `${Math.round(value * 100)}%` : "none";
}

function shapeOf(report: Record<string, unknown>): string[] {
  const shape = record(report.shape);
  if (Object.keys(shape).length === 0) return [];
  const kinds = Object.entries(record(shape.spans_by_kind))
    .map(([kind, n]) => `${String(n)} ${kind}`)
    .join(", ");
  const evaluations = Object.entries(record(shape.evaluations))
    .map(([name, n]) => `${String(n)} ${name}`)
    .join(", ");
  return [
    `${String(shape.cases ?? 0)} cases`,
    kinds ? `Spans: ${kinds}` : "No spans",
    `Model spans with tokens: ${share(shape.model_spans_with_tokens)}; with messages: ${share(shape.model_spans_with_messages)}`,
    `Tool spans with arguments: ${share(shape.tool_spans_with_arguments)}`,
    evaluations ? `Evaluations: ${evaluations}` : "No evaluations",
  ];
}

/** The versions waiting for a person, newest first, and those decided before. */
export function adapterCardsOf(view: AdaptersView): {
  readonly cards: readonly AdapterCard[];
  readonly decided: readonly AdapterDecided[];
} {
  const cards = view.adapters
    .filter((v) => v.state === "proposed")
    .map((v) => {
      const report = record(v.report);
      return {
        digest: v.digest,
        title: `Approve the adapter ${v.adapter}@${v.version} for ${view.environment}?`,
        who: `Proposed by ${v.saved_by}${v.source ? `, played over ${v.source}` : ""}`,
        passed: report.passed === true,
        checks: checksOf(report),
        unread: unreadOf(report),
        shape: shapeOf(report),
      };
    });
  const decided = view.adapters
    .filter((v) => v.state === "approved" || v.state === "refused" || v.state === "retired")
    .map((v) => ({
      digest: v.digest,
      what: `${v.adapter}@${v.version}`,
      state: STATE[v.state],
      who: v.decided_by ?? "",
      reason: v.reason ?? "",
    }));
  return { cards, decided };
}
