// Design note 146 §2 (B146.18): a change to a process's steps, read from the log, shows as the
// process changing. Binds the last scenario of web/features/146-trial.feature.
import { expect, type Page, test } from "@playwright/test";
import { PROCESS_CHANGE_PORT } from "../../playwright.config";
import { drawnTiles } from "./map";

const CHANGED = `http://127.0.0.1:${PROCESS_CHANGE_PORT}`;

async function stripStates(page: Page, url: string): Promise<(string | null)[]> {
  await page.goto(url);
  await drawnTiles(page);
  return page
    .getByTestId("strip")
    .locator("li")
    .evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-state")));
}

test("B146.18 a replay shows the process changing: a station and a mark appear", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  // The same run without the change: the payment release has three steps.
  expect(await stripStates(page, "/map?view=close")).toEqual(["done", "now", "to_come"]);
  // With the change adopted: a second check at the ledger office, marked new; the case that
  // waits for the controller is still at the controller's step.
  expect(await stripStates(page, `${CHANGED}/map?view=close`)).toEqual([
    "done",
    "new",
    "now",
    "to_come",
  ]);
  const names = await page.getByTestId("strip").locator("li").allInnerTexts();
  expect(names[1]).toMatch(/Ledger, Mira/);
  expect(names[1]).toMatch(/New/i);
  // On the whole floor the zone's sign carries the same mark.
  await page.goto(`${CHANGED}/map?view=whole`);
  await drawnTiles(page);
  await expect(page.locator('[data-sign="department:ledger_office"]')).toHaveAttribute(
    "data-state",
    "new",
  );
  expect(errors).toEqual([]);
});
