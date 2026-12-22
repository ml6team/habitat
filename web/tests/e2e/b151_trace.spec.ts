// Design note 151 §1 and §1a (B151.2, B151.5): the trace's voices in a browser, on the replay of
// the fixture export, whose one recorded session is the second step of the shopping trip after
// learning loop 3. Binds web/features/151-trace-voices.feature.
import { expect, test } from "@playwright/test";
import { type CaseTrace, caseAddress, opened, recorded, type SessionTrace } from "./workbench";

const caseTrace0 = recorded<CaseTrace>("case-trace");
const session0 = recorded<SessionTrace>("session-trace");
const recordedStep = caseTrace0.sessions.find((s) => s.episode === session0.episode)?.step ?? 0;
const ADDRESS = caseAddress("/trace", caseTrace0);

test("B151.5 the voices differ in position, label and colour; a chain numbers its tool calls", async ({
  page,
}) => {
  await opened(page, `${ADDRESS}&step=${recordedStep}`);
  const lines = page.getByTestId("lines");
  const customer = lines.locator('[data-voice="customer"]').first();
  const agent = lines.locator('[data-voice="agent"]').first();
  await expect(customer.locator(".vl")).toHaveText(/^The /);
  await expect(agent.locator(".vl")).toHaveText("Dev");
  const sheet = await lines.boundingBox();
  const left = await customer.boundingBox();
  const right = await agent.boundingBox();
  expect(sheet && left && right).toBeTruthy();
  if (sheet && left && right) {
    // The customer starts at the left edge; the agent ends at the right edge.
    expect(Math.abs(left.x - sheet.x)).toBeLessThan(2);
    expect(Math.abs(right.x + right.width - (sheet.x + sheet.width))).toBeLessThan(2);
  }
  const colour = (el: typeof customer) =>
    el.evaluate((node) => getComputedStyle(node).backgroundColor);
  expect(await colour(customer)).not.toEqual(await colour(agent));
  // Every line the session holds is drawn in one of the voices' blocks.
  const voices = await lines
    .locator(":scope > li")
    .evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-voice")));
  expect(
    voices.every((v) =>
      ["customer", "agent", "reasoning", "chain", "handover", "end"].includes(v ?? ""),
    ),
  ).toBe(true);
  // A chain on the agent's side numbers its tool calls from 1.
  const tools = session0.lines.filter((line) => line.voice === "tool");
  if (tools.length > 0) {
    const numbers = await lines.locator('[data-voice="tool"] .hn').allInnerTexts();
    expect(numbers.length).toBe(tools.length);
    expect(numbers[0]).toBe("1");
  }
});

test("B151.2 the stop mark is nowhere on the page", async ({ page }) => {
  await opened(page, ADDRESS);
  await expect(page.getByTestId("lines").first()).toBeVisible();
  await expect(page.locator("body")).not.toContainText("###STOP###");
});
