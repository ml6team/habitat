// Design note 153 (B153.1 to B153.17): Cases, Agent and Decisions per learning loop, the top
// bar's loop dropdown, Previous, Next and the arrow keys, in a browser, on the replay of the
// workbench's fixture export (a baseline condition and four learning loops). Binds
// web/features/153-loops.feature. A final checkpoint is answered here from the recorded
// response with its last loop marked as the chain's stop.
import { expect, type Page, test } from "@playwright/test";
import { drawnTiles } from "./map";
import { copy, type ExperimentView, opened, recorded, serve } from "./workbench";

const experiment = recorded<ExperimentView>("experiment");

const loopIn = (page: Page) => new URL(page.url()).searchParams.get("loop");

/** The address names the loop, and the page has drawn it: the dropdown shows it. */
async function at(page: Page, loop: string | null): Promise<void> {
  await expect.poll(() => loopIn(page)).toBe(loop);
  await expect(page.getByTestId("loop-select")).toHaveValue(loop ?? "");
}

test("B153.4, B153.5 the dropdown reads All loops with none, and names every loop", async ({
  page,
}) => {
  await opened(page, "/cases");
  const select = page.getByTestId("loop-select");
  await expect(select).toHaveValue("");
  expect(await select.locator("option").allTextContents()).toEqual([
    "All loops",
    "The baseline condition",
    "Learning loop 1: Dev, the Airline",
    "Learning loop 2: Fatima, the Bank",
    "Learning loop 3: Dev, the Airline",
    "Learning loop 4: Dev, the Airline",
  ]);
  await select.selectOption({ label: "Learning loop 2: Fatima, the Bank" });
  await expect(page.getByTestId("loop-home")).toBeVisible();
  expect(loopIn(page)).toBe("2");
});

test("B153.6, B153.2 Previous, Next and the arrows go round a ring; not from the dropdown", async ({
  page,
}) => {
  await opened(page, "/cases");
  await page.getByTestId("loop-next").click();
  await at(page, "baseline");
  await page.keyboard.press("ArrowRight");
  await at(page, "1");
  await page.keyboard.press("Shift+ArrowRight");
  expect(loopIn(page)).toBe("1");
  await page.getByTestId("loop-previous").click();
  await at(page, "baseline");
  await page.getByTestId("loop-previous").click();
  await at(page, null);
  await page.keyboard.press("ArrowLeft");
  await at(page, "4");
  await expect(page.getByTestId("loop-next")).toHaveText(/Next: all loops/);
  await page.getByTestId("loop-select").focus();
  await page.keyboard.press("ArrowRight");
  expect(loopIn(page)).toBe("4");
});

test("B153.7, B153.3 the selection is carried from view to view, and dropped with another experiment", async ({
  page,
}) => {
  await opened(page, "/cases?loop=2");
  await page
    .getByRole("navigation", { name: "Views" })
    .getByRole("link", { name: "Agent" })
    .click();
  await expect(page).toHaveURL(/\/agent\?loop=2$/);
  await expect(page.getByTestId("loop-select")).toHaveValue("2");
  const { pickedHref } = await import("../../src/workbench/address");
  expect(pickedHref("/agent", "?experiment=a&loop=2", "b")).toBe("/agent?experiment=b");
});

test("B153.9 Cases' overview has a row of marks per run of the processes", async ({ page }) => {
  await opened(page, "/cases");
  const rows = page.getByTestId("loop-overview").locator("tbody tr");
  const adopting = experiment.loops.filter((l) => l.verdict === "adopted").length;
  await expect(rows).toHaveCount(1 + adopting);
  await expect(rows.first()).toHaveAttribute("data-point", "The baseline condition");
});

test("B153.10 a loop's home: before and after, fixed and broke, and its own cases", async ({
  page,
}) => {
  const served = await serve(page);
  await opened(page, "/cases?loop=1");
  const home = page.getByTestId("loop-home");
  await expect(home.locator("[data-row]")).toHaveCount(2);
  await expect(home.getByTestId("fixed")).toContainText("Fixed: ");
  await expect(home.getByTestId("broke")).toContainText("Broke: ");
  const run = experiment.loops.find((l) => l.loop === 1)?.run ?? "";
  expect(served.asked().some((path) => path.includes(`run=${run}`))).toBe(true);
  await expect(page.getByTestId("scope")).toContainText("Learning loop 1");
});

test("B153.11, B153.17 the agents landing page, and a row opens its agent", async ({ page }) => {
  const stopped = copy(experiment);
  const last = stopped.loops.find((l) => l.loop === 4);
  if (!last) throw new Error("no loop 4");
  last.final = true;
  last.agent = "";
  await serve(page, { experiment: stopped });
  await opened(page, "/agent");
  const landing = page.getByTestId("agents");
  await expect(landing.getByTestId("headline")).toHaveText(/^\d+ agents in \d+ departments\./);
  const dev = landing.locator('[data-agent="dev"]');
  await expect(dev.getByTestId("version")).toHaveText("version 3");
  await expect(dev).toContainText("learning loop 3");
  await expect(landing.locator('[data-agent="human"]')).toHaveCount(0);
  await dev.getByRole("link").click();
  await expect(page).toHaveURL(/\/agent\?agent=dev$/);
  await expect(page.getByTestId("versions")).toBeVisible();
});

test("B153.12 an agent's loop home names its versions and each step", async ({ page }) => {
  await opened(page, "/agent?loop=3");
  await expect(page.getByTestId("headline")).toHaveText(
    "Dev: version 2 at the start of learning loop 3, version 3 at its end.",
  );
  const steps = page.getByTestId("steps").locator("li");
  expect(await steps.count()).toBeGreaterThan(0);
  for (const text of await steps.allTextContents()) expect(text).toMatch(/^The \w+ step: /);
});

test("B153.13 an agent's versions, newest first, the one its loop made marked", async ({
  page,
}) => {
  await opened(page, "/agent?agent=dev&loop=1");
  const versions = page.getByTestId("versions").locator(".wb-version");
  await expect(versions).toHaveCount(3);
  await expect(versions.first().locator("h4")).toHaveText("Version 3 · now · learning loop 3");
  await expect(page.locator('.wb-version[data-loop="1"]')).toHaveClass(/picked/);
});

test("B153.15, B153.16 Decisions: each loop's decision, and a loop's gates and requests", async ({
  page,
}) => {
  await opened(page, "/decisions");
  const decided = page.getByTestId("loop-decisions").locator("> ol > li");
  expect(
    await decided.evaluateAll((n) => n.map((li) => Number(li.getAttribute("data-loop")))),
  ).toEqual([4, 3, 2, 1]);
  await opened(page, "/decisions?loop=1");
  await expect(page.getByTestId("headline")).toHaveText(
    /^Learning loop 1: Dev, the Airline adopted \d+ changes? and refused \d+\.$/,
  );
  await expect(page.getByTestId("gates").locator("li").first()).toBeVisible();
  await expect(page.getByTestId("loop-requests")).toBeVisible();
});

test("B153.8 on the map the dropdown moves the playhead to that loop's start", async ({ page }) => {
  await page.goto("/map");
  await drawnTiles(page);
  await page.getByTestId("timeline").locator(".seg").first().waitFor();
  const select = page.getByTestId("loop-select");
  await select.selectOption({ label: "Learning loop 2: Fatima, the Bank" });
  await expect(page.getByTestId("map")).toHaveAttribute("data-segment", "2");
  await expect(page.getByTestId("map")).toHaveAttribute("data-applied", "1");
  await expect(select).toHaveValue("2");
});

test("B153.1 choosing loops only reads", async ({ page }) => {
  const methods = new Set<string>();
  page.on("request", (request) => methods.add(request.method()));
  for (const path of ["/cases", "/agent", "/decisions"]) {
    await opened(page, path);
    await page.getByTestId("loop-next").click();
    await page.keyboard.press("ArrowRight");
    await page.getByTestId("loop-select").selectOption({ index: 3 });
    await page.locator("[data-ready]").first().waitFor();
  }
  expect([...methods]).toEqual(["GET"]);
});
