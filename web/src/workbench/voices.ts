// Design note 151 §1 and §1a (B151.1 to B151.7, B151.10 to B151.13): a session's lines, each
// in one voice, as control serves them (`SessionTrace.lines`), put into words and grouped: the
// customer on the left, the agent's words on the right, and an agent's chain of thoughts and
// tool calls before it answers as one numbered block on the agent's side. The page parses no
// message: control read them once. Pure.
import type { components } from "../api/schema";
import { capital, counted, durationWords, grouped, type Names } from "./words";

export type TraceLine = components["schemas"]["TraceLine"];
export type Voice = TraceLine["voice"];

/** One hop of a chain: a thought, an unread answer, a failed call or a tool call. */
export interface HopView {
  readonly voice: "reasoning" | "tool";
  readonly kind: TraceLine["kind"];
  /** The tool's number in its chain; none for a thought. */
  readonly n: number | null;
  /** "Thought for 159 tokens"; a tool's title. */
  readonly what: string;
  /** The note beside a tool call, quoted; a tool's arguments in short. */
  readonly detail: string | null;
  /** A tool's result in a few words, or why it failed. */
  readonly result: string | null;
  readonly failed: boolean;
  readonly arguments: readonly (readonly [string, string])[];
  readonly full: string | null;
  readonly meta: string;
  readonly spans: readonly string[];
}

export type Block =
  | {
      readonly block: "customer";
      readonly label: string;
      readonly text: string;
      readonly note: boolean;
      readonly spans: readonly string[];
    }
  | {
      readonly block: "agent";
      readonly label: string;
      readonly agent: string | null;
      readonly text: string;
      /** "Thought for 412 tokens"; none without reasoning tokens (B151.1). */
      readonly reasoning: string | null;
      readonly spans: readonly string[];
    }
  | {
      readonly block: "sorted";
      readonly text: string;
      readonly meta: string;
      readonly spans: readonly string[];
    }
  | {
      readonly block: "chain";
      readonly agent: string | null;
      readonly head: string;
      readonly hops: readonly HopView[];
    }
  | { readonly block: "handover"; readonly text: string; readonly note: string | null }
  | { readonly block: "end"; readonly text: string };

export const NOT_SAID = "not said to the customer";
export const TEXT_NOT_RECORDED = "text not recorded";

/** "Thought for 412 tokens", or none when the call used no reasoning tokens (B151.1). */
export function thoughtWords(tokens: number | null | undefined): string | null {
  return tokens ? `Thought for ${grouped(tokens)} tokens` : null;
}

/** A tool's result in a few words. */
export function resultWords(result: string | null | undefined): string {
  const text = (result ?? "").trim();
  if (text === "" || text === "[]" || text === "{}") return "nothing found";
  if (text.startsWith("[")) {
    try {
      const found: unknown = JSON.parse(text);
      if (Array.isArray(found)) return `${found.length} found`;
    } catch {
      // Not a list: said as it is.
    }
  }
  const flat = text.replaceAll(/\s+/g, " ");
  return flat.length <= 70 ? flat : `${flat.slice(0, 70)}…`;
}

function valueWords(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value);
}

/** A tool's arguments in short: their values, in order. */
export function argumentsWords(args: Record<string, unknown> | null | undefined): string | null {
  const values = Object.values(args ?? {})
    .map(valueWords)
    .filter((value) => value !== "" && value !== '""');
  if (values.length === 0) return null;
  const said = values.join(", ");
  return said.length <= 80 ? said : `${said.slice(0, 80)}…`;
}

function timeOf(seconds: number | null | undefined): string | null {
  return seconds == null ? null : durationWords(seconds);
}

function joined(parts: readonly (string | null)[]): string {
  return parts.filter((part): part is string => part !== null && part !== "").join(" · ");
}

function quoted(text: string, length = 110): string {
  const flat = text.replaceAll(/\s+/g, " ").trim();
  return `“${flat.length <= length ? flat : `${flat.slice(0, length)}…`}”`;
}

function hopOf(line: TraceLine, n: number | null): HopView {
  const time = timeOf(line.seconds);
  const spans = line.spans ?? [];
  if (line.voice === "tool") {
    const args = Object.entries(line.arguments ?? {}).map(
      ([key, value]) => [key.replaceAll("_", " "), valueWords(value)] as const,
    );
    return {
      voice: "tool",
      kind: null,
      n,
      what: line.title ?? line.tool ?? "A tool",
      detail: argumentsWords(line.arguments),
      result: line.failed ? `failed: ${resultWords(line.result)}` : `→ ${resultWords(line.result)}`,
      failed: line.failed ?? false,
      arguments: args,
      full: line.result ?? null,
      meta: joined([time]),
      spans,
    };
  }
  const tokens = thoughtWords(line.reasoning_tokens);
  const out = line.output_tokens != null ? `${grouped(line.output_tokens)} tokens out` : null;
  if (line.kind === "unread") {
    const count = line.count ?? 1;
    return {
      voice: "reasoning",
      kind: "unread",
      n: null,
      what:
        count === 1
          ? "An answer with no readable reply"
          : `${count} answers in a row with no readable reply`,
      detail: null,
      result: null,
      failed: false,
      arguments: [],
      full: null,
      meta: joined([out, "nothing said", time]),
      spans,
    };
  }
  if (line.kind === "failed") {
    return {
      voice: "reasoning",
      kind: "failed",
      n: null,
      what: "A model call that failed",
      detail: null,
      result: null,
      failed: true,
      arguments: [],
      full: null,
      meta: joined([time]),
      spans,
    };
  }
  return {
    voice: "reasoning",
    kind: "thought",
    n: null,
    what: line.text ? `${tokens ?? "Wrote"}:` : (tokens ?? "Wrote"),
    detail: line.text ? quoted(line.text) : null,
    result: null,
    failed: false,
    arguments: [],
    full: null,
    meta: joined([time, line.text ? NOT_SAID : null]),
    spans,
  };
}

/** The session's lines as blocks, in order. `fallback` is the session's agent, for lines read
 * from an archive, which name none. */
export function blocksOf(
  lines: readonly TraceLine[],
  names: Names,
  fallback: string | null,
): readonly Block[] {
  const source = names.vocabulary.source;
  const agentName = (agent: string | null | undefined) =>
    names.agent(agent ?? fallback ?? null) || capital("the agent");
  const blocks: Block[] = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index] as TraceLine;
    if (line.chain != null) {
      const chain = line.chain;
      const held: TraceLine[] = [];
      while (index < lines.length && (lines[index] as TraceLine).chain === chain) {
        held.push(lines[index] as TraceLine);
        index += 1;
      }
      let tools = 0;
      const hops = held.map((hop) => {
        if (hop.voice === "tool") tools += 1;
        return hopOf(hop, hop.voice === "tool" ? tools : null);
      });
      const next = lines[index];
      const answered = next !== undefined && next.voice === "agent";
      const models =
        held.reduce((sum, hop) => sum + (hop.voice === "reasoning" ? (hop.count ?? 1) : 0), 0) +
        (answered ? 1 : 0);
      const seconds =
        held.reduce((sum, hop) => sum + (hop.seconds ?? 0), 0) +
        (answered ? (next.seconds ?? 0) : 0);
      const who = agentName(held[0]?.agent);
      blocks.push({
        block: "chain",
        agent: held[0]?.agent ?? fallback,
        head: `${who} ${answered ? "worked before answering" : "worked"}: ${joined([
          tools > 0 ? counted(tools, "tool call", "tool calls") : null,
          models > 0 ? counted(models, "model call", "model calls") : null,
          seconds > 0 ? durationWords(seconds) : null,
        ]).replaceAll(" · ", ", ")}`,
        hops,
      });
      continue;
    }
    index += 1;
    const spans = line.spans ?? [];
    switch (line.voice) {
      case "customer":
        blocks.push({
          block: "customer",
          label: line.kind === "note" ? `The ${source} noted, for its next visit` : `The ${source}`,
          text: line.text ?? "",
          note: line.kind === "note",
          spans,
        });
        break;
      case "agent":
        blocks.push({
          block: "agent",
          label: agentName(line.agent),
          agent: line.agent ?? fallback,
          text: line.text ?? "",
          reasoning: thoughtWords(line.reasoning_tokens),
          spans,
        });
        break;
      case "reasoning":
        blocks.push({
          block: "sorted",
          text: `${agentName(line.agent)} sorted the request: ${
            line.text ? `chose ${line.text}` : "chose no process"
          }`,
          meta: joined([
            thoughtWords(line.reasoning_tokens)?.toLowerCase() ?? null,
            line.text || line.output_tokens == null
              ? null
              : `its answer was cut off at ${grouped(line.output_tokens)} tokens`,
            timeOf(line.seconds),
          ]),
          spans,
        });
        break;
      case "tool":
        // A tool line outside a chain does not occur; drawn as a chain of one.
        blocks.push({
          block: "chain",
          agent: line.agent ?? fallback,
          head: `${agentName(line.agent)} worked`,
          hops: [hopOf(line, 1)],
        });
        break;
      case "handover":
        blocks.push({
          block: "handover",
          text: `${agentName(line.agent)} handed the conversation to ${
            line.to ? names.agent(line.to) || line.to : "a colleague"
          }`,
          note: line.text ? quoted(line.text, 400) : null,
        });
        break;
      case "end":
        blocks.push({ block: "end", text: `The ${source} ended the conversation` });
        break;
    }
  }
  return blocks;
}
