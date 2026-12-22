// Design note 146 §6 (B146.1, B146.2, B146.3, B146.5, B146.19, B146.20): the replay in a
// browser. Binds web/features/146-replay.feature.
import { expect, type Page, test } from "@playwright/test";
import { NO_BETTER_PORT } from "../../playwright.config";
import { drawnTiles } from "./map";

const LAPTOP = { width: 1440, height: 900 };
const ROOM = { width: 1920, height: 1080 };
const NO_BETTER = `http://127.0.0.1:${NO_BETTER_PORT}`;

async function open(page: Page, path: string, size = LAPTOP): Promise<void> {
  await page.setViewportSize(size);
  await page.goto(path);
  await drawnTiles(page);
  await page.waitForTimeout(700);
}

async function moment(page: Page, name: string): Promise<void> {
  await page.getByTestId("moments").getByRole("button", { name, exact: true }).click();
  await page.waitForTimeout(700);
}

test("B146.19 a moment is a button: the sentence, the floor and the camera follow it", async ({
  page,
}) => {
  await open(page, "/map");
  const chips = page.getByTestId("moments").locator("li");
  await expect(chips).toHaveText([
    "The baseline",
    "A document fails",
    "A change is written",
    "Active lab",
    "The verdict",
    "The controller decides",
  ]);
  // At the end of the log the last moment is lit.
  await expect(chips.last()).toHaveClass(/on/);

  await moment(page, "Active lab");
  await expect(page.getByTestId("map")).toHaveAttribute("data-moment", "trial");
  await expect(page.getByTestId("sentence")).toHaveText(
    "Active lab: Mira's old and new way get the same fresh documents.",
  );
  await expect(page.locator('[data-sign="lab"]')).toContainText("Active");
  await expect(page.locator('[data-tag="mira:old"]')).toHaveText("Mira, the old way");
  await expect(page.locator('[data-tag="mira:new"]')).toHaveText("Mira, the new way");
  await expect(page.getByTestId("board")).toHaveAttribute("data-kind", "trial");
  expect(await drawnTiles(page)).toHaveProperty("mira:old");

  await moment(page, "The controller decides");
  await expect(page.getByTestId("sentence")).toHaveText("Mira waits for the controller.");
  await expect(page.locator('[data-sign="person:controller"]')).toBeVisible();
  await expect(page.locator('[data-figure="mira"]')).toHaveAttribute(
    "data-zone",
    "person:controller",
  );

  await moment(page, "The baseline");
  await expect(page.locator('[data-sign="department:ledger_office"]')).toBeVisible();
  await expect(page.getByTestId("board")).toHaveAttribute("data-kind", "cases");
});

test("B146.19 a replay holds on a moment, then moves on by itself", async ({ page }) => {
  await open(page, "/map?seconds=30");
  await moment(page, "The baseline");
  const play = page.getByRole("button", { name: "Play the replay" });
  await play.click();
  await expect(page.getByRole("button", { name: "Pause the replay" })).toBeVisible();
  // It holds at least 4 seconds on a moment: after 2 it is still there.
  await page.waitForTimeout(2000);
  await expect(page.getByTestId("map")).toHaveAttribute("data-moment", "baseline");
  // And it does move on.
  await expect(page.getByTestId("map")).not.toHaveAttribute("data-moment", "baseline", {
    timeout: 15_000,
  });
  await page.getByRole("button", { name: "Pause the replay" }).click();
  await expect(page.getByRole("button", { name: "Play the replay" })).toBeVisible();
});

test("B146.1 a replay only reads, whatever control is used", async ({ page }) => {
  const methods = new Set<string>();
  page.on("request", (request) => methods.add(request.method()));
  await open(page, "/map?view=close");
  for (const name of ["The baseline", "Active lab", "The verdict", "The controller decides"]) {
    await moment(page, name);
  }
  await page.getByRole("button", { name: "Play the replay" }).click();
  await page.getByRole("button", { name: "Pause the replay" }).click();
  await page.getByTestId("process").selectOption({ index: 1 });
  await page.getByTestId("strip").getByRole("button").first().click();
  // A name tag opens its agent in the workbench (design note 147 §1): a link, read with a GET.
  await page.locator("a.tag").first().click();
  await expect(page).toHaveURL(/\/agent\?agent=/);
  await open(page, "/map");
  await page.locator(".zone-hit").first().click();
  await page.waitForTimeout(700);
  await page.getByTestId("inset").click();
  await page.waitForTimeout(700);
  await expect(page.getByTestId("waiting").getByRole("button")).toHaveCount(0);
  expect([...methods]).toEqual(["GET"]);
});

test("B146.2 no run id, event count, profile, digest or layer id is on the map at any moment", async ({
  page,
}) => {
  await open(page, "/map?view=close");
  const run = (await (await page.request.get("/api/run")).json()) as {
    events: number;
    head: string;
    run: { run_id: string; profile: string; workspace: string };
  };
  const names = await page.getByTestId("moments").getByRole("button").allTextContents();
  for (const name of names.filter((n) => n !== "")) {
    await moment(page, name);
    for (const view of ["close", "whole"] as const) {
      if (view === "whole") {
        await page.getByTestId("inset").click();
        await page.waitForTimeout(600);
      }
      // The honesty label is the one place a run's kind is said, in words (B146.3).
      const text = await page.evaluate(() => {
        const copy = document.body.cloneNode(true) as HTMLElement;
        for (const node of copy.querySelectorAll('[data-testid="honesty"], script, style'))
          node.remove();
        return copy.innerText ?? copy.textContent ?? "";
      });
      expect(text, name).not.toContain(run.run.run_id);
      expect(text, name).not.toContain(run.head);
      expect(text.toLowerCase(), name).not.toContain(run.run.profile.toLowerCase());
      expect(text, name).not.toMatch(new RegExp(`\\b${run.events} events\\b`));
      expect(text, name).not.toMatch(
        /\bevents? applied\b|\bseq\b|\bprompt\b|exp-|sha256|#new|#old/i,
      );
      if (view === "whole") {
        await page.locator(".zone-hit").first().click();
        await page.waitForTimeout(600);
      }
    }
  }
});

test("B146.3 the honesty label is on screen for the whole replay, for a room too", async ({
  page,
}) => {
  for (const t of [0, 20, 45, 1000]) {
    await open(page, `/stage?t=${t}`, ROOM);
    await expect(page.getByTestId("honesty")).toBeVisible();
    await expect(page.getByTestId("honesty")).toHaveText(
      "Synthetic run. Its verdicts are made up.",
    );
    await expect(page.getByTestId("mode")).toContainText("Replay");
  }
  await open(page, "/map?view=whole");
  await expect(page.getByTestId("honesty")).toBeVisible();
});

test("B146.20 for a room: no control, no top bar, no small text, the same frame each time", async ({
  page,
}) => {
  await open(page, "/stage?t=40", ROOM);
  await expect(page.locator(".bar")).toHaveCount(0);
  const controls = await page
    .locator("button, a[href], select, input, textarea")
    .evaluateAll((nodes) => nodes.filter((n) => (n as HTMLElement).offsetParent !== null).length);
  expect(controls).toBe(0);
  // Every text on the page, but name tags, signs and station names, is at least 28 px.
  const small = await page.evaluate(() => {
    const found: string[] = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = (node.textContent ?? "").trim();
      const parent = node.parentElement;
      if (text === "" || !parent || parent.closest(".tag, .sign, .strip, .sr, script, style"))
        continue;
      if (parent.offsetParent === null) continue;
      const size = Number.parseFloat(getComputedStyle(parent).fontSize);
      if (size < 28) found.push(`${text} (${size}px)`);
    }
    return found;
  });
  expect(small).toEqual([]);
  // The same frame: the floor's pixels are the same, and so is every word on the page and its
  // box. (The browser's antialiasing of text can differ by a shade between two loads, so whole
  // screenshots are not compared.)
  const frame = async () => {
    await page.addStyleTag({ content: ".over { visibility: hidden !important; }" });
    const floor = await page.locator(".floor").screenshot();
    const words = await page.evaluate(() =>
      [...document.querySelectorAll(".page *")]
        .filter((node) => node.children.length === 0 && (node.textContent ?? "").trim() !== "")
        .map((node) => {
          const r = node.getBoundingClientRect();
          return [node.textContent, r.left, r.top, r.width, r.height].join("|");
        }),
    );
    return { floor, words };
  };
  const first = await frame();
  await open(page, "/stage?t=40", ROOM);
  const second = await frame();
  expect(first.words.length).toBeGreaterThan(10);
  expect(second.words).toEqual(first.words);
  expect(first.floor.equals(second.floor)).toBe(true);
  // Another second of the same replay is another frame.
  await open(page, "/stage?t=70", ROOM);
  expect((await frame()).words).not.toEqual(first.words);
});

test("B146.20 for a room the replay starts and runs by itself", async ({ page }) => {
  await page.setViewportSize(ROOM);
  await page.goto("/stage?seconds=30");
  await drawnTiles(page);
  const map = page.getByTestId("map");
  await expect(map).toHaveAttribute("data-moment", "baseline", { timeout: 10_000 });
  await expect(map).not.toHaveAttribute("data-moment", "baseline", { timeout: 15_000 });
});

test("B146.5 a run that ended no better plays to that verdict, both rows as they ended", async ({
  page,
}) => {
  // Served bare: no organisation, so the floor is the run's own department and agent.
  await open(page, `${NO_BETTER}/map`);
  expect(await page.locator("[data-figure]").count()).toBeGreaterThan(0);
  const chips = page.getByTestId("moments").locator("li");
  await expect(chips.last()).toHaveText("The verdict");
  await expect(chips.last()).toHaveClass(/on/);
  await moment(page, "The verdict");
  await expect(page.getByTestId("sentence")).toHaveText(
    "The verdict: no better. The old way stays.",
  );
  const board = page.getByTestId("board");
  await expect(board).toHaveAttribute("data-kind", "trial");
  const rows = await board
    .locator(".row")
    .evaluateAll((nodes) => nodes.map((n) => n.querySelectorAll(".c:not(.c-wait)").length));
  expect(rows[0]).toBeGreaterThan(0);
  expect(rows[0]).toBe(rows[1]);
});
