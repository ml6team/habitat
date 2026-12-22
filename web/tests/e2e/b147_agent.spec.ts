// Design note 147 §5 (B147.17, B147.18, B147.25): Agent in a browser, on the replay of the
// fixture export; a scenario answers the agent itself only for what the fixture lacks (a live
// state, a declared control, a failure not located). Binds web/features/147-agent.feature.
import { expect, test } from "@playwright/test";
import { type AgentDetail, copy, type ExperimentView, opened, recorded, serve } from "./workbench";

const detail0 = recorded<AgentDetail>("agent");
const experiment0 = recorded<ExperimentView>("experiment");

// Amended by note 153 §3: with no agent named, /agent is the landing page, not an agent's.
test("the agent shown is the address's; with none, the landing page lists them all", async ({
  page,
}) => {
  const served = await serve(page);
  await opened(page, "/agent");
  await expect(page.getByTestId("agents")).toBeVisible();
  expect(served.asked().some((path) => /^\/api\/agents\/[^?]/.test(path))).toBe(false);
  void experiment0;
  await page.goto("/agent?agent=gus");
  await page.locator("[data-ready]").waitFor();
  expect(served.asked().some((path) => path.startsWith("/api/agents/gus?"))).toBe(true);
});

test("B147.17 the card's lines, what it is doing, and how it got here", async ({ page }) => {
  const detail = copy(detail0);
  detail.now = { state: "working", run: "r1", case: "c#1" };
  await serve(page, { agent: detail });
  await opened(page, `/agent?agent=${detail.agent}`);
  const card = page.getByTestId("card");
  await expect(card.locator(".wb-name")).toHaveText(detail.name);
  await expect(card.locator(".wb-tag")).toHaveText("Agent");
  await expect(card.locator(".wb-role")).toContainText("Airline");
  // Its figure is the map's sprite.
  expect(
    await card.locator(".wb-fig").evaluate((node) => getComputedStyle(node).backgroundImage),
  ).toContain("/art/atlas.png");
  // What it is doing is agentNow's state for it.
  await expect(page.getByTestId("now")).toHaveAttribute("data-state", "working");
  await expect(page.getByTestId("now")).toContainText("Working on a case.");
  await expect(card.getByRole("link", { name: "Open its trace" })).toHaveAttribute(
    "href",
    "/trace?run=r1&case=c%231",
  );
  // The lines: model, instructions, tools; whom it asks is absent, as the workspace declares
  // no control.
  await expect(card.locator("dt")).toHaveText(["Model", "Instructions", "Tools"]);
  await expect(card.locator('[data-line="Instructions"] dd')).toContainText(
    `${detail.instructions.length} lines`,
  );
  await expect(card.locator('[data-line="Tools"] summary')).toContainText(
    `${detail.tools.length} tools`,
  );
  await card.locator('[data-line="Tools"] summary').click();
  await expect(card.locator('[data-line="Tools"] li')).toHaveCount(detail.tools.length);
  await expect(card.getByRole("link", { name: "Show on the map" })).toHaveAttribute(
    "href",
    `/map?agent=${detail.agent}`,
  );

  // How it got here is its versions now (note 153 §4): newest first, the current one first,
  // version 1 the baseline condition's.
  const versions = page.getByTestId("versions").locator(".wb-version");
  await expect(versions).toHaveCount(detail.versions.length);
  const numbers = await versions.evaluateAll((nodes) =>
    nodes.map((n) => Number(n.getAttribute("data-version"))),
  );
  expect(numbers).toEqual([...numbers].sort((a, b) => b - a));
  await expect(versions.first()).toHaveAttribute("data-current", "true");
  await expect(versions.last().locator("h4")).toHaveText("Version 1 · the baseline condition");
});

test("B147.17 whom it asks is a line where the workspace declares a control", async ({ page }) => {
  const detail = copy(detail0);
  detail.asks = [{ role: "controller", actions: [], above: 100, unit: "EUR" }];
  await serve(page, { agent: detail });
  await opened(page, "/agent?agent=dev");
  await expect(page.getByTestId("card").locator("dt")).toHaveText([
    "Model",
    "Instructions",
    "Tools",
    "Asks a person",
  ]);
  await expect(page.locator('[data-line="Asks a person"] dd')).toHaveText(
    "the controller, above 100 EUR",
  );
  // With no run live, the card says so and links to no trace.
  await expect(page.getByTestId("now")).toHaveText("No run is live.");
});

test("B147.18 a line a change added is marked new with its learning loop, the others are not", async ({
  page,
}) => {
  await opened(page, "/agent?agent=dev");
  const lines = page.getByTestId("told").locator("li");
  await expect(lines).toHaveCount(detail0.instructions.length);
  for (const [index, line] of detail0.instructions.entries()) {
    const shown = lines.nth(index);
    await expect(shown).toContainText(line.text);
    if (line.new_in_loop == null) {
      await expect(shown.locator(".wb-chip")).toHaveCount(0);
      await expect(shown).toHaveAttribute("data-new", "false");
    } else {
      await expect(shown.locator(".wb-chip")).toHaveText(
        `New in learning loop ${line.new_in_loop}`,
      );
    }
  }
});

test("B147.25 where it still fails: a bar per located kind and tool, summing to its failed cases", async ({
  page,
}) => {
  const detail = copy(detail0);
  detail.not_located = 2;
  await serve(page, { agent: detail });
  await opened(page, "/agent?agent=dev");
  const section = page.getByTestId("failures");
  const total = detail.failures.reduce((sum, f) => sum + f.count, 0) + 2;
  await expect(section).toHaveAttribute("data-failed", String(total));
  const bars = section.locator("li");
  const counts = (await bars.locator("b").allInnerTexts()).map(Number);
  expect(counts.reduce((sum, n) => sum + n, 0)).toBe(total);
  await expect(bars.last()).toContainText("not located");
  await expect(bars.last().locator("b")).toHaveText("2");
  await expect(section).toContainText("made wrongly: Cancel the whole reservation");
  await expect(section).toContainText("never made: Book a reservation");
  await expect(section).toContainText("a tool error at Book a reservation");
  await expect(section).toContainText("handed to a person");
  // A longer bar for a larger count.
  const widths = await bars.locator("i").evaluateAll((nodes) => nodes.map((n) => n.clientWidth));
  expect(widths[0]).toBeGreaterThanOrEqual(widths[1] ?? 0);

  // The last cases: one mark each, linking to its case.
  const last = page.getByTestId("last-cases");
  await expect(last.locator("a.wb-marks-case")).toHaveCount(detail.last_cases.length);
  await expect(last.getByRole("link", { name: "See these cases" })).toHaveAttribute(
    "href",
    `/cases?agent=${detail.agent}`,
  );
});
