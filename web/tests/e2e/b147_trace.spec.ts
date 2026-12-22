// Design note 147 §4 (B147.4, B147.5, B147.15, B147.16, B147.27): the trace in a browser, on
// the replay of the fixture export, whose one session with recorded spans is the second step
// of the shopping trip after learning loop 3; a scenario answers a route itself only for what
// the fixture lacks. Binds web/features/147-trace.feature.
import { expect, test } from "@playwright/test";
import {
  type CaseTrace,
  caseAddress,
  copy,
  opened,
  recorded,
  type SessionTrace,
  serve,
} from "./workbench";

const caseTrace0 = recorded<CaseTrace>("case-trace");
const session0 = recorded<SessionTrace>("session-trace");
const calls0 = session0.turns.flatMap((turn) => turn.calls);
const recordedStep = caseTrace0.sessions.find((s) => s.episode === session0.episode)?.step ?? 0;

/** A session with no calls in the trace record: its conversation, and its lines read from the
 * archive (note 151). */
function bare(episode: string): SessionTrace {
  return {
    run: session0.run,
    episode,
    recorded: false,
    playing: false,
    complete: null,
    totals: [],
    turns: [],
    next_after: null,
    conversation: [
      { speaker: "customer", text: "I would like to return a jacket." },
      { speaker: "agent", text: "Which order is it in?" },
    ],
    lines: [
      {
        voice: "customer",
        kind: "said",
        text: "I would like to return a jacket.",
        count: 1,
        failed: false,
        spans: [],
      },
      { voice: "agent", text: "Which order is it in?", count: 1, failed: false, spans: [] },
    ],
  };
}

const ADDRESS = caseAddress("/trace", caseTrace0);

test("B147.15 the steps are tabs with their counts; a person's step cannot be picked", async ({
  page,
}) => {
  const withPerson = copy(caseTrace0);
  withPerson.sessions.push({
    step: withPerson.sessions.length,
    department: "desk",
    agent: null,
    episode: null,
    person: true,
    model_calls: 0,
    tool_calls: 0,
    playing: false,
  });
  // The fixture's processes have no person's step: the case's trace is answered with one added.
  await serve(page, { caseTrace: withPerson });
  await opened(page, ADDRESS);
  const tabs = page.getByTestId("tabs").locator("li");
  await expect(tabs).toHaveCount(withPerson.sessions.length + 1);
  await expect(tabs.nth(0)).toContainText("Whole case");
  await expect(tabs.nth(0)).toHaveClass(/on/);
  for (const [index, session] of caseTrace0.sessions.entries()) {
    const calls = session.model_calls + session.tool_calls;
    await expect(tabs.nth(index + 1)).toHaveAttribute("data-calls", String(calls));
    await expect(tabs.nth(index + 1)).toContainText(`${calls} call${calls === 1 ? "" : "s"}`);
  }
  await expect(tabs.nth(1)).toContainText("Gus");
  await expect(tabs.nth(2)).toContainText("Dev");
  await expect(tabs.nth(2)).toContainText("Airline");
  const person = tabs.last();
  await expect(person).toContainText("The person");
  await expect(person).toContainText("a person, no trace");
  await expect(person.locator("a")).toHaveCount(0);

  // The first tab lists every session of the case, in the process's order.
  const sessions = page.getByTestId("session");
  await expect(sessions).toHaveCount(caseTrace0.sessions.length);
  expect(
    await sessions.evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-step"))),
  ).toEqual([...caseTrace0.sessions].map((s) => String(s.step)).sort());

  // A step's tab shows that step's session alone, and the address follows.
  await tabs
    .nth(recordedStep + 1)
    .locator("a")
    .click();
  await expect(page).toHaveURL(new RegExp(`step=${recordedStep}$`));
  await expect(sessions).toHaveCount(1);
  await expect(sessions.first()).toHaveAttribute("data-step", String(recordedStep));
  await expect(page.getByTestId("headline")).toContainText("calls in 2 steps.");
  // The breadcrumb leads back to the case.
  await expect(page.locator(".wb-crumb p a").nth(1)).toHaveAttribute("href", /^\/cases\?run=/);
});

test("B147.15 the picked step lists every recorded call in the order they started, and opens each", async ({
  page,
}) => {
  await opened(page, `${ADDRESS}&step=${recordedStep}`);
  // Note 151: the calls as recorded are folded under the session's lines.
  await page.getByTestId("recorded").locator("summary").first().click();
  const calls = page.locator("[data-call]");
  await expect(calls).toHaveCount(calls0.length);
  const started = await calls.evaluateAll((nodes) =>
    nodes.map((n) => n.getAttribute("data-started") ?? ""),
  );
  expect(started).toEqual([...started].sort());
  expect(
    new Set(await calls.evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-call")))),
  ).toEqual(new Set(calls0.map((call) => call.span)));

  // A model call opens to what it was sent and what it answered.
  const model = calls0.find(
    (call) => call.kind === "model" && !call.failed && call.role?.startsWith("agent."),
  );
  const modelRow = page.locator(`[data-call="${model?.span}"]`);
  await expect(modelRow.locator(".wb-opened")).toHaveCount(0);
  await modelRow.locator("summary").click();
  await expect(modelRow.locator(".wb-payload h5")).toHaveText([
    "What it was sent",
    "What it answered",
  ]);
  const answered = (JSON.parse(model?.answered ?? "[]") as string[])[0] ?? "";
  await expect(modelRow.locator(".wb-payload").nth(1)).toContainText(answered.trim().slice(0, 40));
  await expect(modelRow.locator(".wb-payload").nth(0).locator("li b").first()).toHaveText("system");

  // A tool call reads as its title and main arguments, and opens to its arguments, its result
  // and whether it failed.
  const tool = calls0.find((call) => call.kind === "tool");
  const toolRow = page.locator(`[data-call="${tool?.span}"]`);
  const given = Object.values(JSON.parse(tool?.sent ?? "{}") as Record<string, string>).join(", ");
  await expect(toolRow.locator("summary b")).toHaveText(tool?.title ?? "");
  await expect(toolRow.locator('[data-part="arguments"]')).toHaveText(given);
  await toolRow.locator("summary").click();
  await expect(toolRow.locator(".wb-payload h5")).toHaveText(["Arguments", "Result"]);
  await expect(toolRow.locator(".wb-payload").nth(0)).toContainText(given);
  await expect(toolRow.locator('[data-part="ended"]')).toHaveText("It did not fail (200).");

  // A failed attempt is folded under the turn of the call that answered.
  const failed = calls0.filter((call) => call.failed);
  await expect(page.getByTestId("attempts")).toHaveCount(failed.length);
  await expect(page.getByTestId("attempts").first()).not.toHaveAttribute("open", "");
});

test("B147.16 each model call has its role, tokens and time; the totals are the calls' sums; the customer's are folded", async ({
  page,
}) => {
  await opened(page, `${ADDRESS}&step=${recordedStep}`);
  // Note 151: the calls as recorded are folded under the session's lines.
  await page.getByTestId("recorded").locator("summary").first().click();
  for (const row of await page.locator('[data-call][data-kind="model"]').all()) {
    await expect(row.locator('[data-part="role"]')).not.toBeEmpty();
    await expect(row.locator('[data-part="tokens"]')).not.toBeEmpty();
    await expect(row.locator('[data-part="time"]')).not.toBeEmpty();
  }
  // The header's totals per role equal the sums over the recorded calls of that role.
  const sum = (
    role: string,
    field: "input_tokens" | "output_tokens" | "cached_input_tokens" | "reasoning_tokens",
  ) => calls0.filter((c) => c.role === role).reduce((total, c) => total + (c[field] ?? 0), 0);
  const expected: Record<string, string> = {
    "Dev, resolve": "agent.dev.resolve",
    "Dev, triage": "agent.dev.triage",
    "Dev's tools": "agent.dev",
    "The customer": "customer.airline",
  };
  const rows = page.getByTestId("totals").locator("tbody tr");
  const roles = new Set(calls0.map((c) => c.role));
  await expect(rows).toHaveCount(roles.size);
  for (const row of await rows.all()) {
    const role = expected[(await row.getAttribute("data-role")) ?? ""] ?? "";
    expect(roles.has(role)).toBe(true);
    await expect(row).toHaveAttribute(
      "data-calls",
      String(calls0.filter((c) => c.role === role).length),
    );
    await expect(row).toHaveAttribute("data-input", String(sum(role, "input_tokens")));
    await expect(row).toHaveAttribute("data-cached", String(sum(role, "cached_input_tokens")));
    await expect(row).toHaveAttribute("data-output", String(sum(role, "output_tokens")));
    await expect(row).toHaveAttribute("data-reasoning", String(sum(role, "reasoning_tokens")));
  }
  // The simulated customer's model calls: marked as the customer's, and folded.
  const customer = page.locator('[data-speaker="customer"] details.wb-turn');
  await expect(customer).toHaveCount(session0.turns.filter((t) => t.speaker === "customer").length);
  for (const turn of await customer.all()) {
    await expect(turn).not.toHaveAttribute("open", "");
    await expect(turn.locator("> summary")).toContainText("The customer");
    await expect(turn.locator("[data-call]").first()).toBeHidden();
  }
  await customer.first().locator("> summary").click();
  await expect(customer.first().locator("[data-call]").first()).toBeVisible();
  await expect(customer.first().locator("[data-call]").first()).toHaveAttribute(
    "data-customer",
    "true",
  );
});

test("B147.5 with no trace record the page says so and shows each session's conversation", async ({
  page,
}) => {
  const none = copy(caseTrace0);
  none.recorded = false;
  for (const session of none.sessions) {
    session.model_calls = 0;
    session.tool_calls = 0;
    session.complete = null;
  }
  const served = await serve(page, { caseTrace: none, sessionTrace: (url) => bare(url.pathname) });
  await opened(page, ADDRESS);
  await expect(page.getByTestId("headline")).toHaveText(/^No calls were recorded for case \d+\.$/);
  const sessions = page.getByTestId("session");
  await expect(sessions).toHaveCount(none.sessions.length);
  for (const session of await sessions.all()) {
    await expect(session.getByTestId("no-calls")).toContainText("No calls were recorded");
    await expect(session.getByTestId("lines").locator(":scope > li")).toHaveText([
      "The customerI would like to return a jacket.",
      /Which order is it in\?$/,
    ]);
    await expect(session.locator("[data-call]")).toHaveCount(0);
    await expect(session.getByTestId("totals")).toHaveCount(0);
  }
  // It needs no other service: every request went to the page's own origin.
  const origin = new URL(page.url()).origin;
  expect(new Set(served.requests.map((request) => new URL(request.url()).origin))).toEqual(
    new Set([origin]),
  );
});

test("B147.4 control holds nothing of a sealed case: the page says there is no trace", async ({
  page,
}) => {
  // An episode on the sealed split is unknown to every endpoint (note 150 §6): the replay
  // itself answers 404 for a case it does not hold.
  const served = await serve(page);
  await opened(page, `/trace?run=${encodeURIComponent(caseTrace0.run)}&case=sealed-case`);
  expect(served.asked().some((path) => path.startsWith("/api/cases/sealed-case/trace"))).toBe(true);
  await expect(page.getByTestId("headline")).toHaveText("There is no trace of this case.");
  await expect(page.getByTestId("session")).toHaveCount(0);
  await expect(page.locator(".wb-msg, .wb-act, [data-call]")).toHaveCount(0);
});

test("B147.27 a session still playing gains its calls in order, without a reload", async ({
  page,
}) => {
  const [first, second, third, ...rest] = session0.turns;
  if (!first || !second || !third) throw new Error("the recorded session has under three turns");
  const playing = copy(caseTrace0);
  for (const session of playing.sessions) session.playing = session.episode === session0.episode;
  let asked = 0;
  await serve(page, {
    caseTrace: playing,
    sessionTrace: (url) => {
      const after = url.searchParams.get("after");
      const base = { ...session0, complete: null };
      if (after === null) return { ...base, playing: true, turns: [first], next_after: "t1" };
      asked += 1;
      if (after === "t1")
        return { ...base, playing: true, turns: [second, third], next_after: "t2" };
      return { ...base, playing: false, complete: true, turns: rest, next_after: "t3" };
    },
  });
  await opened(page, `${ADDRESS}&step=${recordedStep}`);
  await page.evaluate(() => {
    (window as unknown as { __kept: boolean }).__kept = true;
  });
  const session = page.getByTestId("session");
  await expect(session).toHaveAttribute("data-playing", "true");
  await expect(session).toContainText("still playing");
  // What arrives is added, in order, until control says the session has ended.
  await expect(page.locator("[data-turn]")).toHaveCount(session0.turns.length, { timeout: 15_000 });
  await expect(session).toHaveAttribute("data-playing", "false");
  const turns = await page
    .locator("[data-turn]")
    .evaluateAll((nodes) => nodes.map((n) => Number(n.getAttribute("data-turn"))));
  expect(turns).toEqual(session0.turns.map((turn) => turn.turn));
  await expect(page.locator("[data-call]")).toHaveCount(calls0.length);
  expect(asked).toBe(2);
  // The page was not loaded again.
  expect(await page.evaluate(() => (window as unknown as { __kept?: boolean }).__kept)).toBe(true);
});
