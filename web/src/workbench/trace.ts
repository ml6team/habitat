// Design note 147 §4 (B147.5, B147.15, B147.16, B147.27): the trace of a case, from control's
// `CaseTrace` and `SessionTrace` (note 150 §6). The case's steps as tabs; a session turn by
// turn as note 150 §5 defines a turn: an answered model call, the failed attempts before it,
// and the tool calls it led to. It is the full form of "What <agent> did", not a general trace
// viewer. Pure.
import type { components } from "../api/schema";
import { type ActionWords, actionWords } from "./action";
import { type CaseKey, traceHref } from "./address";
import {
  capital,
  counted,
  durationWords,
  grouped,
  type Marked,
  marked,
  type Names,
  type Outcome,
} from "./words";

type Schemas = components["schemas"];
export type CaseTrace = Schemas["CaseTrace"];
export type TraceSession = Schemas["TraceSession"];
export type SessionTrace = Schemas["SessionTrace"];
export type Call = Schemas["Call"];
export type TraceTurn = Schemas["TraceTurn"];

// --- The tabs ----------------------------------------------------------------------------

export interface TraceTab {
  /** The step it shows; none is the whole case. */
  readonly step: number | null;
  /** The agent's id, for its figure; none for the whole case and for a person. */
  readonly agent: string | null;
  readonly person: boolean;
  readonly name: string;
  /** "Finance · 4 calls"; "a person, no trace". */
  readonly sub: string;
  readonly calls: number;
  /** A person's step has no session: its tab cannot be picked. */
  readonly pickable: boolean;
  readonly picked: boolean;
  readonly href: string;
}

export const WHOLE_CASE = "Whole case";
export const NO_TRACE = "a person, no trace";

function callsOf(session: TraceSession): number {
  return session.model_calls + session.tool_calls;
}

/** The sessions in the process's order. */
export function sessionsOf(trace: CaseTrace): readonly TraceSession[] {
  return [...trace.sessions].sort((a, b) => a.step - b.step);
}

export function tabsOf(
  trace: CaseTrace,
  picked: number | null,
  names: Names,
  experiment: string | null = null,
): readonly TraceTab[] {
  const key: CaseKey = { run: trace.run, case: trace.case };
  const sessions = sessionsOf(trace);
  const all = sessions.reduce((sum, session) => sum + callsOf(session), 0);
  const whole: TraceTab = {
    step: null,
    agent: null,
    person: false,
    name: WHOLE_CASE,
    sub: counted(all, "call", "calls"),
    calls: all,
    pickable: true,
    picked: picked === null,
    href: traceHref(key, null, experiment),
  };
  return [
    whole,
    ...sessions.map((session): TraceTab => {
      const person = session.person || session.episode == null;
      const calls = callsOf(session);
      const department = names.department(session.department);
      return {
        step: session.step,
        agent: person ? null : (session.agent ?? null),
        person,
        name: person ? capital(names.person) : names.agent(session.agent),
        sub: person
          ? NO_TRACE
          : [department, counted(calls, "call", "calls")].filter((part) => part !== "").join(" · "),
        calls,
        pickable: !person,
        picked: picked === session.step,
        href: traceHref(key, session.step, experiment),
      };
    }),
  ];
}

/** The sessions a pick shows: the picked step's, or every session of the case in the process's
 * order. A person's step has none. */
export function shownSessions(trace: CaseTrace, picked: number | null): readonly TraceSession[] {
  return sessionsOf(trace).filter(
    (session) =>
      !session.person && session.episode != null && (picked === null || session.step === picked),
  );
}

// --- What a call was sent and what it answered ---------------------------------------------

/** A payload as recorded: a list of messages where it is one, else its text. */
export type Payload =
  | {
      readonly kind: "messages";
      readonly messages: readonly { readonly role: string; readonly text: string }[];
    }
  | { readonly kind: "text"; readonly text: string };

function pretty(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

function parsed(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

function record(value: unknown): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}

/** A recorded payload, laid out: chat messages by role, a tool's result by its text parts,
 * anything else as it was recorded. Nothing is left out. */
export function payloadOf(recorded: string | null | undefined): Payload | null {
  if (recorded == null) return null;
  const value = parsed(recorded);
  if (Array.isArray(value) && value.length > 0) {
    const messages = value.map((item) => {
      const message = record(item);
      return message && typeof message.role === "string"
        ? { role: message.role, text: pretty(message.content ?? "") }
        : null;
    });
    if (messages.every((m) => m !== null))
      return { kind: "messages", messages: messages as { role: string; text: string }[] };
    if (value.every((item) => typeof item === "string"))
      return { kind: "text", text: value.join("\n\n") };
  }
  const result = record(value);
  if (result && Array.isArray(result.content)) {
    const texts = result.content.map((part) => {
      const found = record(part);
      return found && typeof found.text === "string" ? found.text : null;
    });
    if (texts.length > 0 && texts.every((t) => t !== null)) {
      return {
        kind: "text",
        text: texts.map((t) => pretty(parsed(t as string) ?? t)).join("\n\n"),
      };
    }
  }
  return { kind: "text", text: value === undefined ? recorded : pretty(value) };
}

// --- A session, turn by turn ---------------------------------------------------------------

export interface CallView {
  readonly span: string;
  readonly kind: "model" | "tool";
  readonly startedAt: string;
  readonly failed: boolean;
  /** Whether it is a call of the simulated customer's model. */
  readonly customer: boolean;
  /** A model call: whose it is and its part ("Dev, resolve"); a tool call: whose tool. */
  readonly role: string;
  readonly model: string | null;
  /** A model call's tokens in words; none for a tool call. */
  readonly tokens: string | null;
  readonly time: string | null;
  /** A tool call's plain line (§3). */
  readonly words: ActionWords | null;
  /** In words: "It failed (503)." */
  readonly ended: string;
  readonly sent: Payload | null;
  readonly answered: Payload | null;
}

export interface TurnView {
  readonly turn: number;
  readonly speaker: "agent" | "customer";
  /** "Dev, resolve"; "The customer". */
  readonly who: string;
  /** No call of it was answered. */
  readonly failed: boolean;
  /** The customer's model calls are folded by default. */
  readonly folded: boolean;
  /** Failed attempts before the answered model call. */
  readonly attempts: readonly CallView[];
  /** The answered model call and the tool calls it led to, in the order they started. */
  readonly calls: readonly CallView[];
}

export interface RoleTotal {
  readonly role: string;
  readonly calls: number;
  readonly input: number;
  readonly cached: number;
  readonly output: number;
  readonly reasoning: number;
  readonly seconds: number;
  readonly time: string;
}

export interface SessionView {
  readonly episode: string;
  readonly step: number;
  readonly agent: string | null;
  /** Who played it and where. */
  readonly heading: string;
  /** How it ended; none while it plays or when the case does not say. */
  readonly ended: Marked | null;
  readonly time: string | null;
  readonly playing: boolean;
  /** Whether the trace record holds calls of it. */
  readonly recorded: boolean;
  /** Said when no calls were recorded: the conversation is shown instead (B147.5). */
  readonly note: string | null;
  readonly totals: readonly RoleTotal[];
  readonly turns: readonly TurnView[];
  readonly calls: number;
  /** The session's conversation from its turns, shown when no calls were recorded. */
  readonly conversation: readonly { readonly speaker: string; readonly text: string }[];
}

export const NO_CALLS = "No calls were recorded for this session. This is its conversation.";

/** A role as recorded (`agent.<name>.<part>`, `agent.<name>`, `customer.<department>`) in
 * words. */
export function roleWords(role: string | null | undefined, names: Names): string {
  const [side, name, part] = (role ?? "").split(".");
  if (side === "customer") return `The ${names.vocabulary.source}`;
  if (side === "agent" && name)
    return part
      ? `${names.agent(name)}, ${part.replaceAll("_", " ")}`
      : `${names.agent(name)}'s tools`;
  return role?.trim() ? role : "No role recorded";
}

function isCustomer(role: string | null | undefined): boolean {
  return (role ?? "").startsWith("customer.");
}

function tokenWords(call: Call): string | null {
  if (call.kind !== "model") return null;
  if (call.input_tokens == null && call.output_tokens == null) return "no tokens recorded";
  const cached = call.cached_input_tokens ?? 0;
  const reasoning = call.reasoning_tokens ?? 0;
  return [
    `${grouped(call.input_tokens ?? 0)} in${cached > 0 ? ` (${grouped(cached)} cached)` : ""}`,
    `${grouped(call.output_tokens ?? 0)} out${reasoning > 0 ? ` (${grouped(reasoning)} reasoning)` : ""}`,
  ].join(", ");
}

function callOf(call: Call, names: Names): CallView {
  const sent = payloadOf(call.sent);
  const given = call.kind === "tool" && call.sent != null ? record(parsed(call.sent)) : null;
  const status = call.http_status == null ? "" : ` (${call.http_status})`;
  return {
    span: call.span,
    kind: call.kind,
    startedAt: call.started_at,
    failed: call.failed,
    customer: isCustomer(call.role),
    role: roleWords(call.role, names),
    model: call.kind === "model" ? (call.model ?? null) : null,
    tokens: tokenWords(call),
    time: durationWords(call.seconds),
    words:
      call.kind === "tool"
        ? actionWords({
            tool: call.tool ?? null,
            title: call.title ?? null,
            arguments: given,
            undoable: call.undoable ?? null,
            failed: call.failed,
          })
        : null,
    ended: call.failed ? `It failed${status}.` : `It did not fail${status}.`,
    sent,
    answered: payloadOf(call.answered),
  };
}

function byStart(a: Call, b: Call): number {
  return a.started_at < b.started_at
    ? -1
    : a.started_at > b.started_at
      ? 1
      : a.span < b.span
        ? -1
        : 1;
}

/** The totals per role, summed over the calls shown: the header and the calls agree. */
export function totalsOf(turns: readonly TraceTurn[], names: Names): readonly RoleTotal[] {
  const totals = new Map<string, Omit<RoleTotal, "time">>();
  for (const call of turns.flatMap((turn) => turn.calls)) {
    const role = roleWords(call.role, names);
    const known = totals.get(role) ?? {
      role,
      calls: 0,
      input: 0,
      cached: 0,
      output: 0,
      reasoning: 0,
      seconds: 0,
    };
    totals.set(role, {
      role,
      calls: known.calls + 1,
      input: known.input + (call.input_tokens ?? 0),
      cached: known.cached + (call.cached_input_tokens ?? 0),
      output: known.output + (call.output_tokens ?? 0),
      reasoning: known.reasoning + (call.reasoning_tokens ?? 0),
      seconds: known.seconds + call.seconds,
    });
  }
  return [...totals.values()]
    .sort((a, b) => (a.role < b.role ? -1 : 1))
    .map((total) => ({ ...total, time: durationWords(total.seconds) ?? "" }));
}

const SPEAKER: Readonly<Record<Schemas["ConversationLine"]["speaker"], string>> = {
  agent: "",
  customer: "",
  tool: "A tool",
};

export function sessionOf(
  trace: SessionTrace,
  session: TraceSession,
  outcome: Outcome | null,
  names: Names,
): SessionView {
  const who = names.agent(session.agent);
  const turns = [...trace.turns]
    .sort((a, b) => a.turn - b.turn)
    .map((turn): TurnView => {
      const calls = [...turn.calls].sort(byStart);
      const answered = calls.findIndex((call) => call.kind === "model" && !call.failed);
      // Failed model calls before the answered one are its attempts; a turn nothing answered
      // shows its calls as they are.
      const attempts =
        answered === -1
          ? []
          : calls.slice(0, answered).filter((call) => call.kind === "model" && call.failed);
      const shown = calls.filter((call) => !attempts.includes(call));
      const first = calls[0];
      return {
        turn: turn.turn,
        speaker: turn.speaker,
        who:
          turn.speaker === "customer"
            ? `The ${names.vocabulary.source}`
            : turn.part
              ? `${names.agent(turn.agent ?? session.agent)}, ${turn.part.replaceAll("_", " ")}`
              : first
                ? roleWords(first.role, names)
                : names.agent(turn.agent ?? session.agent),
        failed: turn.failed,
        folded: turn.speaker === "customer",
        attempts: attempts.map((call) => callOf(call, names)),
        calls: shown.map((call) => callOf(call, names)),
      };
    });
  const count = turns.reduce((sum, turn) => sum + turn.attempts.length + turn.calls.length, 0);
  const recorded = trace.recorded && count > 0;
  return {
    episode: trace.episode,
    step: session.step,
    agent: session.agent ?? null,
    heading: [who, names.department(session.department)].filter((part) => part !== "").join(", "),
    ended: trace.playing || outcome === null ? null : marked(outcome),
    time: durationWords(session.seconds),
    playing: trace.playing,
    recorded,
    note: recorded || trace.playing ? null : NO_CALLS,
    totals: totalsOf(trace.turns, names),
    turns,
    calls: count,
    conversation: recorded
      ? []
      : trace.conversation.map((line) => ({
          speaker:
            line.speaker === "agent"
              ? who
              : line.speaker === "customer"
                ? `The ${names.vocabulary.source}`
                : SPEAKER.tool,
          text: line.text,
        })),
  };
}

/** A session still playing (B147.27): what arrived since is added in order. A call already
 * held is not added twice; a turn that went on gains its new calls. */
export function mergeTrace(known: SessionTrace, more: SessionTrace): SessionTrace {
  const turns = new Map(known.turns.map((turn) => [turn.turn, turn]));
  for (const turn of more.turns) {
    const held = turns.get(turn.turn);
    if (!held) {
      turns.set(turn.turn, turn);
      continue;
    }
    const spans = new Set(held.calls.map((call) => call.span));
    turns.set(turn.turn, {
      ...held,
      failed: turn.failed,
      calls: [...held.calls, ...turn.calls.filter((call) => !spans.has(call.span))].sort(byStart),
    });
  }
  return {
    ...known,
    recorded: known.recorded || more.recorded,
    playing: more.playing,
    complete: more.complete ?? null,
    next_after: more.next_after ?? known.next_after ?? null,
    conversation:
      more.conversation.length > known.conversation.length ? more.conversation : known.conversation,
    // The lines are always the whole session's (note 151): the newer answer replaces them.
    lines: (more.lines ?? []).length > 0 ? more.lines : known.lines,
    turns: [...turns.values()].sort((a, b) => a.turn - b.turn),
  };
}

/** The page's sentence: how many calls the record holds for the case, or that it holds none. */
export function traceHeadline(trace: CaseTrace, number: string): string {
  const sessions = shownSessions(trace, null);
  const calls = sessions.reduce((sum, session) => sum + callsOf(session), 0);
  if (!trace.recorded || calls === 0) return `No calls were recorded for ${number.toLowerCase()}.`;
  return `${number}: ${counted(calls, "call", "calls")} in ${counted(sessions.length, "step", "steps")}.`;
}
