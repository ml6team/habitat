// Design note 152 (B152.1 to B152.12): the experiment's transport and timeline on the map, in a
// browser, against `habitat replay` of the workbench's fixture export: a baseline condition and
// four learning loops of the commerce demo. Binds web/features/152-replay.feature. A running
// experiment is answered here from the recorded response with its last loop running.
import { expect, type Page, test } from "@playwright/test";
import { BACK_OFFICE_PORT } from "../../playwright.config";
import { drawnTiles } from "./map";
import { copy, type ExperimentView, recorded, serve } from "./workbench";

const experiment = recorded<ExperimentView>("experiment");
const RUNS = [experiment.baseline?.run ?? "", ...experiment.loops.map((l) => l.run)];

async function mapOpened(page: Page, path = "/map"): Promise<void> {
  await page.goto(path);
  await drawnTiles(page);
  await page.getByTestId("timeline").locator(".seg").first().waitFor();
}

const map = (page: Page) => page.getByTestId("map");

async function t(page: Page): Promise<number> {
  return Number(await map(page).getAttribute("data-t"));
}

test("B152.11, B152.4 a finished experiment opens at its end, paused, a segment per run", async ({
  page,
}) => {
  await mapOpened(page);
  await expect(map(page)).toHaveAttribute("data-mode", "whole");
  await expect(map(page)).toHaveAttribute("data-segment", "4");
  await expect(map(page)).toHaveAttribute("data-playing", "false");
  await expect(page.getByRole("button", { name: "Next mark" })).toBeDisabled();
  const segments = page.getByTestId("timeline").locator(".seg");
  expect(await segments.evaluateAll((n) => n.map((s) => s.getAttribute("data-segment")))).toEqual([
    "Baseline",
    "Loop 1",
    "Loop 2",
    "Loop 3",
    "Loop 4",
  ]);
  expect(
    await page
      .getByTestId("timeline")
      .locator("[data-verdict]")
      .evaluateAll((n) => n.map((s) => s.getAttribute("data-verdict"))),
  ).toEqual(["adopted", "adopted", "adopted", "no_better"]);
  const widths = await segments.evaluateAll((n) => n.map((s) => s.getBoundingClientRect().width));
  for (const width of widths) expect(width).toBeGreaterThanOrEqual(48 - 0.5);
  // The baseline condition took 31 minutes, loop 1 114: wall time sets the widths.
  expect(widths[0]).toBeLessThan(widths[1] ?? 0);
  await expect(page.getByTestId("where")).toHaveText(/^Learning loop 4: Dev, the Airline · /);
});

test("B152.9 restart goes to the start of the baseline condition, paused or playing as it was", async ({
  page,
}) => {
  await mapOpened(page);
  await page.getByRole("button", { name: "Restart" }).click();
  await expect(map(page)).toHaveAttribute("data-segment", "0");
  await expect(map(page)).toHaveAttribute("data-applied", "0");
  await expect(map(page)).toHaveAttribute("data-playing", "false");
  await expect(page.getByTestId("where")).toHaveText("The baseline condition · 0 of 31 minutes");

  await page.getByRole("button", { name: "Next mark" }).click();
  await page.getByTestId("play").click();
  await expect(map(page)).toHaveAttribute("data-playing", "true");
  await page.getByRole("button", { name: "Restart" }).click();
  await expect(map(page)).toHaveAttribute("data-playing", "true");
  expect(await t(page)).toBeLessThan(2);
});

test("B152.10 previous, next and the arrow keys step the marks; not with a modifier", async ({
  page,
}) => {
  await mapOpened(page);
  await page.getByRole("button", { name: "Restart" }).click();
  await page.getByRole("button", { name: "Next mark" }).click();
  const first = await t(page);
  expect(first).toBeGreaterThan(0);
  await expect(map(page)).toHaveAttribute("data-mark", "fails");
  await expect(page.getByTestId("sentence")).toHaveText(/ got a case wrong at the /);

  await page.keyboard.press("ArrowRight");
  const second = await t(page);
  expect(second).toBeGreaterThan(first);
  await page.keyboard.press("Shift+ArrowRight");
  expect(await t(page)).toBe(second);
  await page.keyboard.press("ArrowLeft");
  expect(await t(page)).toBe(first);
  await page.getByRole("button", { name: "Previous mark" }).click();
  expect(await t(page)).toBe(0);

  // With focus in the top bar's list, an arrow is the list's.
  await page.getByTestId("process").focus();
  await page.keyboard.press("ArrowRight");
  expect(await t(page)).toBe(0);
});

test("B152.5 the speed divides the time: 8x runs further than 1x in the same second", async ({
  page,
}) => {
  await mapOpened(page);
  const ran = async (speed: string): Promise<number> => {
    await page.getByRole("button", { name: "Restart" }).click();
    await page.getByRole("button", { name: speed, exact: true }).click();
    await expect(page.getByRole("button", { name: speed, exact: true })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await page.getByTestId("play").click();
    await page.waitForTimeout(1000);
    await page.getByTestId("play").click();
    return t(page);
  };
  const slow = await ran("1×");
  const fast = await ran("8×");
  expect(slow).toBeGreaterThan(0.5);
  expect(fast).toBeGreaterThan(3 * slow);
});

test("B152.6 a seek on the bar is a cut into that run, and the replay keeps playing", async ({
  page,
}) => {
  await mapOpened(page);
  await page.getByRole("button", { name: "Restart" }).click();
  await page.getByTestId("play").click();
  const loop2 = page.getByTestId("timeline").locator('[data-segment="Loop 2"]');
  const box = await loop2.boundingBox();
  if (!box) throw new Error("no loop 2 on the bar");
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(map(page)).toHaveAttribute("data-segment", "2");
  await expect(map(page)).toHaveAttribute("data-playing", "true");
  await expect(page.getByTestId("where")).toHaveText(/^Learning loop 2: Fatima, the Bank · /);
});

test("B152.8 play goes through the baseline condition into learning loop 1, said in words", async ({
  page,
}) => {
  await mapOpened(page);
  await page.getByRole("button", { name: "Restart" }).click();
  await page.getByRole("button", { name: "8×", exact: true }).click();
  await page.getByTestId("play").click();
  await expect(page.getByTestId("where")).toHaveText(/^The baseline condition · /);
  await expect(map(page)).toHaveAttribute("data-segment", "1", { timeout: 20_000 });
  await expect(page.getByTestId("where")).toHaveText(/^Learning loop 1: Dev, the Airline/);
});

test("B152.7 a running experiment opens following; scrubbed back it says how far, Go live returns", async ({
  page,
}) => {
  const running = copy(experiment);
  const last = running.loops.find((l) => l.loop === 4);
  if (!last) throw new Error("no loop 4 in the fixture");
  last.running = true;
  await serve(page, { experiment: running });
  await mapOpened(page);
  await expect(map(page)).toHaveAttribute("data-following", "true");
  await expect(page.getByTestId("following")).toHaveText("Live");
  await expect(page.getByTestId("where")).toHaveText(/ minutes in$/);

  const bar = await page.getByTestId("timeline").boundingBox();
  if (!bar) throw new Error("no bar");
  await page.mouse.click(bar.x + bar.width * 0.05, bar.y + bar.height / 2);
  await expect(map(page)).toHaveAttribute("data-following", "false");
  await expect(page.getByTestId("behind")).toHaveText(/^\d+ minutes behind$/);
  await page.getByRole("button", { name: "Go live" }).click();
  await expect(map(page)).toHaveAttribute("data-following", "true");
  await expect(map(page)).toHaveAttribute("data-segment", "4");
});

test("B152.1, B152.3 every control only reads, and no run id is on the transport or the bar", async ({
  page,
}) => {
  const methods = new Set<string>();
  page.on("request", (request) => methods.add(request.method()));
  await mapOpened(page);
  for (const name of ["Restart", "Next mark", "Next mark", "Previous mark"])
    await page.getByRole("button", { name }).click();
  for (const speed of ["2×", "4×", "8×", "1×"])
    await page.getByRole("button", { name: speed, exact: true }).click();
  await page.getByTestId("play").click();
  await page.getByTestId("play").click();
  const bar = await page.getByTestId("timeline").boundingBox();
  if (!bar) throw new Error("no bar");
  for (const share of [0.1, 0.5, 0.9]) {
    await page.mouse.click(bar.x + bar.width * share, bar.y + bar.height / 2);
    const text = await page.getByTestId("replay").evaluate((node) => {
      const titles = [...node.querySelectorAll("[title]")].map((n) => n.getAttribute("title"));
      return `${node.textContent ?? ""} ${titles.join(" ")}`;
    });
    for (const run of RUNS) expect(text).not.toContain(run);
    expect(text).not.toMatch(/sha256|\bexp-|\bprompt\b|\bevents?\b|\bseq\b/i);
  }
  expect([...methods]).toEqual(["GET"]);
});

test("B152.2 the room's map has no transport and no timeline", async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto("/stage");
  await drawnTiles(page);
  await expect(page.getByTestId("transport")).toHaveCount(0);
  await expect(page.getByTestId("timeline")).toHaveCount(0);
});

test("B152.12 a replay of one run keeps its row of moments and has no timeline", async ({
  page,
}) => {
  await page.goto(`http://127.0.0.1:${BACK_OFFICE_PORT}/map`);
  await drawnTiles(page);
  await expect(page.getByTestId("moments")).toBeVisible();
  await expect(page.getByTestId("timeline")).toHaveCount(0);
});
