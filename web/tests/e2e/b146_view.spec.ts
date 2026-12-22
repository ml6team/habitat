// Design note 146 §2, §3, §5 (B146.10, B146.11, B146.12, B146.17, B146.21): the view in a
// browser, on the back office's replay. Binds web/features/146-view.feature.
import { expect, type Page, test } from "@playwright/test";
import { drawnTiles } from "./map";

const LAPTOP = { width: 1440, height: 900 };
const ROOM = { width: 1920, height: 1080 };

async function open(page: Page, path: string, size = LAPTOP): Promise<void> {
  await page.setViewportSize(size);
  await page.goto(path);
  await drawnTiles(page);
  // The view glides to its place; wait until it rests.
  await page.waitForTimeout(700);
}

async function rects(page: Page, selector: string) {
  return page.locator(selector).evaluateAll((nodes) =>
    nodes.map((node) => {
      const r = node.getBoundingClientRect();
      return {
        text: node.textContent ?? "",
        left: r.left,
        top: r.top,
        right: r.right,
        bottom: r.bottom,
      };
    }),
  );
}

test("B146.11 /map opens on the whole floor, every zone in view (amended 21 Nov 2026)", async ({
  page,
}) => {
  await open(page, "/map");
  const map = page.getByTestId("map");
  await expect(map).toHaveAttribute("data-mode", "whole");
  await expect(map).toHaveAttribute("data-scale", "2");
  expect(new URL(page.url()).searchParams.get("view")).toBeNull();
  // The whole floor fits the viewport: every zone's sign is on screen and no inset is drawn.
  const signs = await rects(page, "[data-sign]");
  expect(signs.length).toBeGreaterThanOrEqual(5);
  for (const sign of signs) {
    expect(sign.left).toBeGreaterThanOrEqual(0);
    expect(sign.right).toBeLessThanOrEqual(LAPTOP.width);
    expect(sign.bottom).toBeLessThanOrEqual(LAPTOP.height);
  }
  await expect(page.getByTestId("inset")).toHaveCount(0);
  const floor = await page.locator(".floor").boundingBox();
  expect(floor?.width).toBeLessThanOrEqual(LAPTOP.width);
});

test("B146.11 an address that names the close-up or a zone opens close on it", async ({ page }) => {
  await open(page, "/map?view=close");
  const map = page.getByTestId("map");
  await expect(map).toHaveAttribute("data-mode", "close");
  await expect(map).toHaveAttribute("data-scale", "4");
  // The case in focus waits at the person's desk: its sign and the waiting agent are in view.
  await expect(page.locator('[data-sign^="person:"]')).toBeVisible();
  await expect(page.getByTestId("bubble")).toBeVisible();
  const floor = await page.locator(".floor").boundingBox();
  expect(floor?.height).toBe(9 * 16 * 4);

  await open(page, "/map?zone=lab");
  await expect(map).toHaveAttribute("data-mode", "close");
  await expect(page.locator('[data-sign="lab"]')).toBeVisible();
});

test("B146.11 the room's map opens on the close-up", async ({ page }) => {
  await open(page, "/stage", ROOM);
  await expect(page.getByTestId("map")).toHaveAttribute("data-mode", "close");
  await expect(page.getByTestId("map")).toHaveAttribute("data-scale", "5");
  expect((await page.locator(".floor").boundingBox())?.height).toBe(9 * 16 * 5);
});

test("B146.12 the inset opens the whole floor, a zone brings the close-up back, the URL follows", async ({
  page,
}) => {
  await open(page, "/map");
  const map = page.getByTestId("map");
  const zone = page.locator('.zone-hit[data-zone^="department:"]').first();
  const id = await zone.getAttribute("data-zone");
  await zone.click();
  await page.waitForTimeout(700);
  await expect(map).toHaveAttribute("data-mode", "close");
  let url = new URL(page.url());
  expect(url.searchParams.get("view")).toBe("close");
  expect(url.searchParams.get("zone")).toBe(id);
  await expect(page.locator(`[data-sign="${id}"]`)).toBeVisible();

  await page.getByTestId("inset").click();
  await page.waitForTimeout(700);
  await expect(map).toHaveAttribute("data-mode", "whole");
  await expect(map).toHaveAttribute("data-scale", "2");
  url = new URL(page.url());
  expect(url.searchParams.get("view")).toBeNull();
  expect(url.searchParams.get("zone")).toBeNull();
  await expect(page.getByTestId("inset")).toHaveCount(0);

  // The address is enough to come back to the same view.
  await open(page, "/map?view=close");
  await expect(page.getByTestId("map")).toHaveAttribute("data-mode", "close");
});

test("B146.10 the strip and the signs carry the marks of the case in focus", async ({ page }) => {
  await open(page, "/map?view=whole");
  // No strip on the whole floor: every zone is in view, and its sign carries the mark.
  await expect(page.getByTestId("strip")).toHaveCount(0);
  const states = await page
    .locator("[data-sign]")
    .evaluateAll((nodes) =>
      Object.fromEntries(
        nodes.map((n) => [n.getAttribute("data-sign"), n.getAttribute("data-state")]),
      ),
    );
  expect(states).toMatchObject({
    "department:ledger_office": "done",
    "person:controller": "now",
    "department:yard_office": "to_come",
    lab: "place",
    lounge: "place",
  });
  await open(page, "/map?view=close");
  const strip = await page
    .getByTestId("strip")
    .locator("li")
    .evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-state")));
  expect(strip).toEqual(["done", "now", "to_come"]);
  // A station is the way to its zone.
  await page.getByTestId("strip").locator("li").first().getByRole("button").click();
  await page.waitForTimeout(700);
  expect(new URL(page.url()).searchParams.get("zone")).toBe("department:ledger_office");
  await expect(page.locator('[data-sign="department:ledger_office"]')).toBeVisible();
});

test("B146.17 a replay says what is asked and offers no action, and sends only GET requests", async ({
  page,
}) => {
  const methods = new Set<string>();
  page.on("request", (request) => methods.add(request.method()));
  await open(page, "/map");
  const waiting = page.getByTestId("waiting");
  await expect(waiting).toContainText("Release the payment batch");
  await expect(waiting.getByRole("button")).toHaveCount(0);
  await expect(page.getByTestId("sentence")).toHaveText("Pell waits for the controller.");
  await expect(page.getByTestId("mode")).toContainText("Replay");
  await expect(page.getByTestId("honesty")).toContainText("Synthetic run");
  // The agent waits at the person's desk.
  await expect(page.locator('[data-figure="pell"]')).toHaveAttribute(
    "data-zone",
    "person:controller",
  );
  expect([...methods]).toEqual(["GET"]);
});

test("B146.17 a live map offers the request's actions and posts the answer", async ({ page }) => {
  // The live control is mocked: the run says it is live, and the requests API takes answers.
  await page.route("**/api/run", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({ json: { ...body, mode: "live", running: true } });
  });
  await page.route("**/api/requests", (route) =>
    route.fulfill({
      json: {
        enabled: true,
        run: "the-run",
        requests: [
          {
            seq: 53,
            reason: "handoff",
            state: "open",
            agent: "pell",
            note: "Release the payment batch",
          },
        ],
      },
    }),
  );
  const posted: { url: string; body: unknown; token: string | undefined }[] = [];
  await page.route("**/api/requests/*/answer", async (route) => {
    posted.push({
      url: new URL(route.request().url()).pathname,
      body: route.request().postDataJSON(),
      token: route.request().headers()["x-habitat-person"],
    });
    await route.fulfill({ json: { ok: true } });
  });
  await open(page, "/map");
  await expect(page.getByTestId("mode")).toContainText("Live");
  const waiting = page.getByTestId("waiting");
  const approve = waiting.getByRole("button", { name: "Approve" });
  await expect(approve).toBeDisabled();
  await expect(waiting.getByRole("button", { name: "Send back" })).toBeVisible();
  await waiting.getByLabel("Your decisions token").fill("a-token");
  await approve.click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]).toEqual({
    url: "/api/requests/53/answer",
    body: { run: "the-run", answer: { kind: "review", verdict: "ok", note: "" } },
    token: "a-token",
  });
});

test("B146.21 nothing overlaps a name tag's or a sign's text, and the page does not scroll", async ({
  page,
}) => {
  for (const [path, size] of [
    ["/map", LAPTOP],
    ["/map?view=whole", LAPTOP],
    ["/stage", ROOM],
    ["/stage?view=whole", ROOM],
  ] as const) {
    await open(page, path, size);
    const boxes = [...(await rects(page, ".over .tag")), ...(await rects(page, ".over .sign"))];
    expect(boxes.length, path).toBeGreaterThan(2);
    for (const [i, a] of boxes.entries()) {
      for (const b of boxes.slice(i + 1)) {
        const apart =
          a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top;
        expect(apart, `${path}: "${a.text}" and "${b.text}"`).toBe(true);
      }
    }
    const scrolls = await page.evaluate(
      () =>
        document.documentElement.scrollHeight > window.innerHeight ||
        document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(scrolls, path).toBe(false);
    // Nothing in the band is cut off.
    const band = await page.locator(".band").evaluate((node) => ({
      fits: node.scrollHeight <= node.clientHeight + 1,
    }));
    expect(band.fits, `${path}: the band holds its content`).toBe(true);
  }
});
