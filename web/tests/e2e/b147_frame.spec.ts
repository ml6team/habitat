// Design note 147 §1 (B147.9, B147.22): the frame in a browser. Binds
// web/features/147-frame.feature.
import { expect, test } from "@playwright/test";
import { BACK_OFFICE_PORT, COMMERCE_PORT } from "../../playwright.config";
import { drawnTiles } from "./map";
import { opened, PAGES, WORDS } from "./workbench";

const BACK_OFFICE = `http://127.0.0.1:${BACK_OFFICE_PORT}`;
// The commerce demo's recorded run of two journeys (the map's own fixture).
const COMMERCE = `http://127.0.0.1:${COMMERCE_PORT}`;

test("B147.9 the top bar is five words, each a link, the current one marked", async ({ page }) => {
  const current: Record<string, string> = {
    "/": "Experiment",
    "/cases": "Cases",
    "/agent": "Agent",
    "/decisions": "Decisions",
    // The trace is one level into Cases.
    "/trace": "Cases",
  };
  for (const path of PAGES) {
    await opened(page, path);
    const links = page.locator(".bar nav a");
    await expect(links).toHaveText([...WORDS]);
    expect(await links.evaluateAll((nodes) => nodes.map((n) => n.getAttribute("href")))).toEqual([
      "/",
      "/cases",
      "/agent",
      "/decisions",
      "/map",
    ]);
    await expect(page.locator('.bar nav a[aria-current="page"]')).toHaveText([current[path] ?? ""]);
    // "Workbench" is the name of the four together in the docs and is not on screen.
    await expect(page.locator(".bar")).not.toContainText("Workbench");
  }
});

test("B147.9 the root is Experiment, /map the map, /stage the map for a room", async ({ page }) => {
  await opened(page, "/");
  await expect(page.getByTestId("workbench")).toHaveAttribute("data-view", "experiment");

  await page.goto("/map");
  await drawnTiles(page);
  await expect(page.getByTestId("map")).toBeVisible();
  await expect(page.locator(".bar nav a")).toHaveText([...WORDS]);
  await expect(page.locator('.bar nav a[aria-current="page"]')).toHaveText(["Map"]);

  await page.goto("/stage?t=1");
  await drawnTiles(page);
  await expect(page.getByTestId("map")).toHaveClass(/room/);
  await expect(page.locator(".bar")).toHaveCount(0);
});

test("B147.9 a click on a word opens its view", async ({ page }) => {
  await opened(page, "/");
  await page.locator(".bar nav").getByRole("link", { name: "Cases" }).click();
  await expect(page).toHaveURL(/\/cases$/);
  await expect(page.getByTestId("workbench")).toHaveAttribute("data-view", "cases");
  await page.locator(".bar nav").getByRole("link", { name: "Map" }).click();
  await expect(page).toHaveURL(/\/map$/);
  await drawnTiles(page);
});

test("B147.22 on the map a case, an agent's name tag and what waits open the workbench", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${BACK_OFFICE}/map`);
  await drawnTiles(page);

  // What waits for a person opens Decisions.
  const waits = page.getByTestId("to-decisions");
  await expect(waits).toHaveAttribute("href", "/decisions");
  await waits.click();
  await expect(page).toHaveURL(/\/decisions$/);
  await expect(page.getByTestId("workbench")).toHaveAttribute("data-view", "decisions");

  // A case on the board opens that case, named by its run and its key in the address. (The
  // back office's replay ends in the lab, where the board's rows are a comparison's tasks.)
  await page.goto("/map");
  await drawnTiles(page);
  const cell = page.getByTestId("board").locator("a.c").first();
  const key = (await cell.getAttribute("data-case")) ?? "";
  expect(key).not.toBe("");
  await cell.click();
  await expect(page).toHaveURL(/\/cases\?/);
  expect(new URL(page.url()).searchParams.get("case")).toBe(key);
  expect(new URL(page.url()).searchParams.get("run")).not.toBeNull();

  // An agent's name tag opens that agent.
  await page.goto(`${BACK_OFFICE}/map?view=whole`);
  await drawnTiles(page);
  await page.waitForTimeout(700);
  const tag = page.locator("a.tag.agent").first();
  const agent = (await tag.getAttribute("data-tag")) ?? "";
  await tag.click();
  await expect(page).toHaveURL(/\/agent\?/);
  expect(new URL(page.url()).searchParams.get("agent")).toBe(agent);
});

test("B147.22 for a room the map links nowhere", async ({ page }) => {
  await page.goto(`${BACK_OFFICE}/stage?t=1`);
  await drawnTiles(page);
  await expect(page.getByTestId("map").locator("a")).toHaveCount(0);
});

test("B147.22 the map opens with the case or the agent its address names picked", async ({
  page,
}) => {
  // The commerce demo's replay: two journeys of one process; the second moved last.
  await page.goto(`${COMMERCE}/map`);
  await drawnTiles(page);
  const keys = await page
    .getByTestId("board")
    .locator("a.c")
    .evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-case") ?? ""));
  expect(keys).toHaveLength(2);
  const [older, newer] = keys as [string, string];
  await expect(page.getByTestId("map")).toHaveAttribute("data-focus-case", newer);

  await page.goto(`${COMMERCE}/map?case=${encodeURIComponent(older)}`);
  await drawnTiles(page);
  await expect(page.getByTestId("map")).toHaveAttribute("data-focus-case", older);

  await page.goto(`${COMMERCE}/map?agent=dev`);
  await drawnTiles(page);
  await expect(page.locator('a.tag[data-tag="dev"]')).toHaveAttribute("aria-current", "true");
  await expect(page.locator('a.tag[aria-current="true"]')).toHaveCount(1);
});
