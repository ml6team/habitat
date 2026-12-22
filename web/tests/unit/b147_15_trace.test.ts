// Design note 147 §4 (B147.5, B147.15, B147.16, B147.27): the trace, pure, from the recorded
// responses of note 150 §6 and from responses built here for what they lack. Binds
// web/features/147-trace.feature.
import { describe, expect, it } from "vitest";
import {
  mergeTrace,
  NO_CALLS,
  NO_TRACE,
  payloadOf,
  roleWords,
  sessionOf,
  sessionsOf,
  shownSessions,
  tabsOf,
  totalsOf,
  traceHeadline,
  WHOLE_CASE,
} from "../../src/workbench/trace";
import { copy, recorded, type Schemas, setting } from "./workbench-fixture";

type CaseTrace = Schemas["CaseTrace"];
type SessionTrace = Schemas["SessionTrace"];
const caseTrace = recorded<CaseTrace>("case-trace");
const session = recorded<SessionTrace>("session-trace");
const { names } = setting();
const controller = setting("back-office").names;

const played = caseTrace.sessions.find((s) => s.episode === session.episode);
if (!played) throw new Error("the recorded session is not of the recorded case");

function withPerson(): CaseTrace {
  const changed = copy(caseTrace);
  changed.sessions.push({
    step: changed.sessions.length,
    department: "desk",
    agent: null,
    episode: null,
    person: true,
    model_calls: 0,
    tool_calls: 0,
    playing: false,
  });
  return changed;
}

describe("B147.15 the case's steps as tabs", () => {
  it("starts with the whole case, then a tab per step with its count of calls", () => {
    const tabs = tabsOf(caseTrace, null, names);
    expect(tabs[0]).toMatchObject({ step: null, name: WHOLE_CASE, picked: true, pickable: true });
    const steps = sessionsOf(caseTrace);
    expect(tabs.slice(1).map((tab) => tab.step)).toEqual(steps.map((s) => s.step));
    for (const [index, step] of steps.entries()) {
      const tab = tabs[index + 1];
      expect(tab?.calls).toBe(step.model_calls + step.tool_calls);
      expect(tab?.name).toBe(names.agent(step.agent));
      expect(tab?.sub).toBe(
        `${names.department(step.department)} · ${tab?.calls} call${tab?.calls === 1 ? "" : "s"}`,
      );
    }
    expect(tabs[0]?.calls).toBe(steps.reduce((sum, s) => sum + s.model_calls + s.tool_calls, 0));
  });

  it("marks the picked step, and names each tab's address", () => {
    const tabs = tabsOf(caseTrace, 1, names, "e");
    expect(tabs.filter((tab) => tab.picked).map((tab) => tab.step)).toEqual([1]);
    expect(new URL(tabs[2]?.href ?? "", "http://habitat.test").searchParams.get("step")).toBe("1");
    expect(new URL(tabs[0]?.href ?? "", "http://habitat.test").searchParams.get("step")).toBeNull();
  });

  it("makes a person's step a tab that cannot be picked: a person, no trace", () => {
    const tabs = tabsOf(withPerson(), null, controller);
    expect(tabs.at(-1)).toMatchObject({
      name: "The controller",
      sub: NO_TRACE,
      pickable: false,
      person: true,
      agent: null,
    });
    // And its step is no session of the whole case.
    expect(shownSessions(withPerson(), null).map((s) => s.step)).toEqual(
      caseTrace.sessions.map((s) => s.step),
    );
  });

  it("shows the picked step's session, or every session in the process's order", () => {
    const shuffled = copy(caseTrace);
    shuffled.sessions.reverse();
    expect(shownSessions(shuffled, null).map((s) => s.step)).toEqual(
      [...caseTrace.sessions].map((s) => s.step).sort((a, b) => a - b),
    );
    expect(shownSessions(shuffled, 1).map((s) => s.step)).toEqual([1]);
  });
});

describe("B147.15 a session, turn by turn", () => {
  const view = sessionOf(session, played, "wrong", names);
  const flat = view.turns.flatMap((turn) => [...turn.attempts, ...turn.calls]);

  it("lists every recorded call, in the order they started", () => {
    const given = session.turns.flatMap((turn) => turn.calls);
    expect(flat).toHaveLength(given.length);
    expect(view.calls).toBe(given.length);
    expect(new Set(flat.map((call) => call.span))).toEqual(new Set(given.map((c) => c.span)));
    const started = flat.map((call) => call.startedAt);
    expect(started).toEqual([...started].sort());
    expect(view.turns.map((turn) => turn.turn)).toEqual(session.turns.map((turn) => turn.turn));
  });

  it("opens a model call to what it was sent and what it answered", () => {
    const first = flat.find((call) => call.kind === "model" && !call.failed);
    expect(first?.sent?.kind).toBe("messages");
    if (first?.sent?.kind === "messages") {
      expect(first.sent.messages.length).toBeGreaterThan(0);
      expect(first.sent.messages[0]?.role).toBe("system");
    }
    expect(first?.answered?.kind).toBe("text");
  });

  it("gives a tool call its plain line, its arguments, its result and whether it failed", () => {
    const tool = flat.find((call) => call.kind === "tool");
    const given = session.turns.flatMap((t) => t.calls).find((c) => c.kind === "tool");
    expect(tool?.words?.what).toBe(given?.title ?? given?.tool);
    expect(tool?.words?.line).toBe(
      `${given?.title}: ${Object.values(JSON.parse(given?.sent ?? "{}")).join(", ")}`,
    );
    expect(tool?.sent).toEqual({
      kind: "text",
      text: JSON.stringify(JSON.parse(given?.sent ?? ""), null, 2),
    });
    expect(tool?.answered?.kind).toBe("text");
    expect(tool?.ended).toBe("It did not fail (200).");
    expect(tool?.words?.cannotBeUndone).toBe(given?.undoable === false);
  });

  it("folds a failed attempt under the turn of the call that answered", () => {
    const failed = session.turns.flatMap((t) => t.calls).filter((c) => c.failed);
    expect(failed.length).toBeGreaterThan(0);
    const attempts = view.turns.flatMap((turn) => turn.attempts);
    expect(attempts.map((a) => a.span)).toEqual(failed.map((c) => c.span));
    for (const attempt of attempts) {
      expect(attempt.failed).toBe(true);
      expect(attempt.ended).toMatch(/^It failed \(\d+\)\.$/);
    }
    for (const turn of view.turns.filter((t) => t.attempts.length > 0)) {
      expect(turn.calls[0]).toMatchObject({ kind: "model", failed: false });
    }
  });

  it("keeps a turn nothing answered as its failed call, marked failed", () => {
    const lone: SessionTrace = {
      ...copy(session),
      turns: [
        {
          turn: 1,
          speaker: "agent",
          agent: "dev",
          part: "resolve",
          failed: true,
          calls: [
            {
              span: "s1",
              kind: "model",
              role: "agent.dev.resolve",
              started_at: "2026-10-26T09:00:00Z",
              seconds: 0.1,
              failed: true,
              http_status: 503,
            },
          ],
        },
      ],
    };
    const turn = sessionOf(lone, played, null, names).turns[0];
    expect(turn).toMatchObject({ failed: true, attempts: [] });
    expect(turn?.calls.map((c) => c.span)).toEqual(["s1"]);
    expect(turn?.calls[0]?.tokens).toBe("no tokens recorded");
  });

  it("says who played it, how it ended and how long it took", () => {
    expect(view.heading).toBe(
      `${names.agent(played.agent)}, ${names.department(played.department)}`,
    );
    expect(view.ended?.outcome).toBe("wrong");
    expect(view.time).not.toBeNull();
    expect(view.note).toBeNull();
    expect(view.recorded).toBe(true);
  });
});

describe("B147.16 roles, tokens and time", () => {
  const view = sessionOf(session, played, "wrong", names);
  const calls = session.turns.flatMap((turn) => turn.calls);

  it("gives each model call its role, tokens and time", () => {
    const shown = view.turns.flatMap((turn) => [...turn.attempts, ...turn.calls]);
    for (const call of shown.filter((c) => c.kind === "model")) {
      expect(call.role).not.toBe("");
      expect(call.tokens).not.toBeNull();
      expect(call.time).not.toBeNull();
    }
    const first = calls.find(
      (c) => c.kind === "model" && !c.failed && (c.cached_input_tokens ?? 0) > 0,
    );
    const made = shown.find((c) => c.span === first?.span);
    expect(made?.tokens).toContain(`${(first?.input_tokens ?? 0).toLocaleString("en-GB")} in`);
    expect(made?.tokens).toContain("cached");
    expect(made?.tokens).toContain(`${(first?.output_tokens ?? 0).toLocaleString("en-GB")} out`);
  });

  it("says a role in words: whose call and which part", () => {
    expect(roleWords("agent.dev.resolve", names)).toBe("Dev, resolve");
    expect(roleWords("agent.dev", names)).toBe("Dev's tools");
    expect(roleWords("customer.airline", names)).toBe("The customer");
    expect(roleWords(null, names)).toBe("No role recorded");
  });

  it("makes the header's totals per role the calls' sums", () => {
    const totals = totalsOf(session.turns, names);
    expect(totals.reduce((sum, t) => sum + t.calls, 0)).toBe(calls.length);
    for (const total of totals) {
      const own = calls.filter((c) => roleWords(c.role, names) === total.role);
      expect(total.calls).toBe(own.length);
      expect(total.input).toBe(own.reduce((sum, c) => sum + (c.input_tokens ?? 0), 0));
      expect(total.cached).toBe(own.reduce((sum, c) => sum + (c.cached_input_tokens ?? 0), 0));
      expect(total.output).toBe(own.reduce((sum, c) => sum + (c.output_tokens ?? 0), 0));
      expect(total.reasoning).toBe(own.reduce((sum, c) => sum + (c.reasoning_tokens ?? 0), 0));
      expect(total.seconds).toBeCloseTo(
        own.reduce((sum, c) => sum + c.seconds, 0),
        6,
      );
    }
    expect(view.totals).toEqual(totals);
  });

  it("marks the customer's model calls as the customer's, and folds them", () => {
    const customer = view.turns.filter((turn) => turn.speaker === "customer");
    expect(customer.length).toBeGreaterThan(0);
    for (const turn of customer) {
      expect(turn.folded).toBe(true);
      expect(turn.who).toBe("The customer");
      expect(turn.calls.every((call) => call.customer)).toBe(true);
    }
    for (const turn of view.turns.filter((t) => t.speaker === "agent")) {
      expect(turn.folded).toBe(false);
      expect(turn.calls.some((call) => call.customer)).toBe(false);
    }
  });
});

describe("B147.5 a run with no trace record", () => {
  const bare: SessionTrace = {
    run: session.run,
    episode: session.episode,
    recorded: false,
    playing: false,
    complete: null,
    totals: [],
    turns: [],
    next_after: null,
    conversation: [
      { speaker: "customer", text: "I need a flight." },
      { speaker: "agent", text: "Where to?" },
      { speaker: "tool", text: "search_flights" },
    ],
    lines: [],
  };

  it("says no calls were recorded and shows the session's conversation, with no model calls", () => {
    const view = sessionOf(bare, played, "right", names);
    expect(view.recorded).toBe(false);
    expect(view.note).toBe(NO_CALLS);
    expect(view.turns).toEqual([]);
    expect(view.totals).toEqual([]);
    expect(view.conversation).toEqual([
      { speaker: "The customer", text: "I need a flight." },
      { speaker: names.agent(played.agent), text: "Where to?" },
      { speaker: "A tool", text: "search_flights" },
    ]);
  });

  it("says so in the page's sentence", () => {
    const none = copy(caseTrace);
    none.recorded = false;
    for (const s of none.sessions) {
      s.model_calls = 0;
      s.tool_calls = 0;
    }
    expect(traceHeadline(none, "Case 11")).toBe("No calls were recorded for case 11.");
    const total = caseTrace.sessions.reduce((sum, s) => sum + s.model_calls + s.tool_calls, 0);
    expect(traceHeadline(caseTrace, "Case 11")).toBe(
      `Case 11: ${total} calls in ${caseTrace.sessions.length} steps.`,
    );
  });
});

describe("B147.27 a session still playing", () => {
  const [first, second, third] = session.turns;
  if (!first || !second || !third) throw new Error("the recorded session has under three turns");
  const start: SessionTrace = {
    ...copy(session),
    playing: true,
    complete: null,
    turns: [first],
    next_after: "1",
  };

  it("adds the calls that arrive, in order, and keeps what it held", () => {
    const more: SessionTrace = { ...start, turns: [second, third], next_after: "3" };
    const merged = mergeTrace(start, more);
    expect(merged.turns.map((turn) => turn.turn)).toEqual([first.turn, second.turn, third.turn]);
    expect(merged.next_after).toBe("3");
    expect(merged.playing).toBe(true);
    // Read twice, nothing doubles.
    expect(mergeTrace(merged, more).turns.flatMap((t) => t.calls)).toHaveLength(
      first.calls.length + second.calls.length + third.calls.length,
    );
  });

  it("adds a call to a turn that went on", () => {
    const tool = session.turns.flatMap((t) => t.calls).find((c) => c.kind === "tool");
    if (!tool) throw new Error("the recorded session has no tool call");
    const open: SessionTrace = { ...start, turns: [second] };
    const merged = mergeTrace(open, {
      ...open,
      turns: [{ ...second, calls: [{ ...tool, started_at: "2099-01-01T00:00:00Z" }] }],
    });
    expect(merged.turns).toHaveLength(1);
    expect(merged.turns[0]?.calls.map((c) => c.span)).toEqual([
      ...second.calls.map((c) => c.span),
      tool.span,
    ]);
  });

  it("ends when control says the session has", () => {
    const merged = mergeTrace(start, { ...start, turns: [], playing: false, complete: true });
    expect(merged.playing).toBe(false);
    expect(merged.complete).toBe(true);
    expect(merged.turns).toHaveLength(1);
    const view = sessionOf(start, played, "wrong", names);
    // While it plays it has no ending yet.
    expect(view.ended).toBeNull();
    expect(view.playing).toBe(true);
  });
});

describe("a payload is shown as recorded", () => {
  it("lays out chat messages by role, a tool's result by its text, anything else whole", () => {
    expect(
      payloadOf('[{"role":"user","content":"hi"},{"role":"assistant","content":[1]}]'),
    ).toEqual({
      kind: "messages",
      messages: [
        { role: "user", text: "hi" },
        { role: "assistant", text: "[\n  1\n]" },
      ],
    });
    expect(payloadOf('["a","b"]')).toEqual({ kind: "text", text: "a\n\nb" });
    expect(payloadOf('{"isError":false,"content":[{"type":"text","text":"{\\"a\\":1}"}]}')).toEqual(
      {
        kind: "text",
        text: '{\n  "a": 1\n}',
      },
    );
    expect(payloadOf("not json")).toEqual({ kind: "text", text: "not json" });
    expect(payloadOf(null)).toBeNull();
  });
});
