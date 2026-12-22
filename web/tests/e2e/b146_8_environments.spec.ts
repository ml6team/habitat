// Design note 146 §1 (B146.8): three environments render through the same code, each with its
// own names. Binds the B146.8 scenario of web/features/146-floor-plan.feature in a browser.
import { expect, type Page, test } from "@playwright/test";
import { COMMERCE_PORT, LIBRARY_PORT } from "../../playwright.config";
import { drawnTiles, mirroredTiles } from "./map";

const COMMERCE = `http://127.0.0.1:${COMMERCE_PORT}`;
const LIBRARY = `http://127.0.0.1:${LIBRARY_PORT}`;

async function signs(page: Page, url: string): Promise<Record<string, string>> {
  await page.goto(`${url}/map?view=whole`);
  await drawnTiles(page);
  return page.locator("[data-sign]").evaluateAll((nodes) =>
    Object.fromEntries(
      nodes.map((n) => [
        n.getAttribute("data-sign") ?? "",
        // The sign's own words, without its number and its mark.
        [...n.childNodes]
          .filter((c) => c.nodeType === Node.TEXT_NODE)
          .map((c) => c.textContent ?? "")
          .join("")
          .trim(),
      ]),
    ),
  );
}

async function sound(page: Page, url: string): Promise<void> {
  for (const size of [
    { width: 1440, height: 900 },
    { width: 1920, height: 1080 },
  ]) {
    await page.setViewportSize(size);
    await page.goto(`${url}/map?view=close`);
    expect(await drawnTiles(page)).toEqual(await mirroredTiles(page));
    await expect(page.getByTestId("map")).toHaveAttribute("data-mode", "close");
    const scrolls = await page.evaluate(
      () =>
        document.documentElement.scrollHeight > window.innerHeight ||
        document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(scrolls).toBe(false);
  }
}

test("B146.8 the back office, the commerce demo and the library desk each show their own floor", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));

  const office = await signs(page, "");
  expect(office).toMatchObject({
    "department:ledger_office": "Ledger",
    "department:yard_office": "Yard",
    "person:controller": "The controller's desk",
    lab: "Lab",
    lounge: "Lounge",
  });

  const commerce = await signs(page, COMMERCE);
  expect(Object.keys(commerce).filter((id) => id.startsWith("department:"))).toHaveLength(4);
  expect(commerce).toMatchObject({ "department:retail": "Shop", lab: "Lab", lounge: "Lounge" });
  expect(Object.keys(commerce).some((id) => id.startsWith("person:"))).toBe(true);

  const library = await signs(page, LIBRARY);
  expect(Object.keys(library).filter((id) => id.startsWith("department:"))).toEqual([
    "department:desk",
  ]);
  expect(library["department:desk"]).toBe("Library front desk");
  // No name of one environment is on another's floor.
  expect(Object.values(library).join(" ")).not.toMatch(/Ledger|Shop/);
  expect(Object.values(commerce).join(" ")).not.toMatch(/Ledger|Library/);

  for (const url of ["", COMMERCE, LIBRARY]) await sound(page, url);
  expect(errors).toEqual([]);
});

test("B146.8 a journey of the commerce demo is one case along its process", async ({ page }) => {
  await page.goto(`${COMMERCE}/map?view=close`);
  await drawnTiles(page);
  // The journey in focus: two visits, both done, on the strip of its process.
  const strip = page.getByTestId("strip").locator("li");
  await expect(strip).toHaveCount(2);
  expect(
    await strip.evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-state"))),
  ).toEqual(["done", "done"]);
  // Two journeys handled: one right, one wrong, and nothing else on the board.
  const board = page.getByTestId("board");
  await expect(board).toHaveAttribute("data-kind", "cases");
  await expect(board.locator(".c:not(.c-wait)")).toHaveCount(2);
});

test("B146.8 the library front desk shows its one department and its cases", async ({ page }) => {
  await page.goto(`${LIBRARY}/map?view=close`);
  await drawnTiles(page);
  await expect(page.locator("[data-figure]")).not.toHaveCount(0);
  await expect(page.locator('[data-figure="quill"]')).toHaveAttribute(
    "data-zone",
    "department:desk",
  );
  await expect(page.getByTestId("board").locator(".c:not(.c-wait)")).toHaveCount(2);
});
