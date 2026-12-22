// Design note 147 §3 (B147.7, B147.8, B147.12 to B147.14, B147.24): Cases in a browser, on the
// replay of the fixture export; a scenario answers a route itself only for what the fixture
// lacks. Binds web/features/147-cases.feature.
import { expect, test } from "@playwright/test";
import {
  type CaseDetail,
  type CasesPage,
  caseAddress,
  casesAnswer,
  copy,
  opened,
  recorded,
  serve,
} from "./workbench";

const page0 = recorded<CasesPage>("cases");
// The case recorded in detail: the shopping trip after learning loop 3's adoption.
const detail0 = recorded<CaseDetail>("case");
const PICKED = caseAddress("/cases", detail0.row);

test("B147.12 the list holds every case, newest first, and a filter shows only its outcome", async ({
  page,
}) => {
  const served = await serve(page);
  await opened(page, "/cases");
  const items = page.getByTestId("cases").locator("li a");
  await expect(items).toHaveCount(page0.cases.length);
  expect(await items.evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-case")))).toEqual(
    page0.cases.map((c) => c.case),
  );
  const chips = page.locator(".wb-filters a");
  await expect(chips).toHaveText([
    `All ${page0.counts.all}`,
    `Wrong ${page0.counts.wrong}`,
    `Not verified ${page0.counts.not_verified}`,
    `To a person ${page0.counts.to_person}`,
  ]);

  for (const filter of ["wrong", "to_person", "not_verified"] as const) {
    await page.locator(`.wb-filters a[data-filter="${filter}"]`).click();
    await expect(page).toHaveURL(new RegExp(`filter=${filter}`));
    const want = page0.cases.filter((c) => c.outcome === filter);
    await expect(items).toHaveCount(want.length);
    expect(
      new Set(await items.evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-outcome")))),
    ).toEqual(new Set(want.map((c) => c.outcome)));
    await expect(page.locator('.wb-filters a[aria-current="true"]')).toHaveAttribute(
      "data-filter",
      filter,
    );
  }
  // Control is asked for the filter; the page does not guess it from what it holds.
  expect(served.asked().some((path) => /\/api\/cases\?.*filter=to_person/.test(path))).toBe(true);
  // An empty filter says so.
  if (page0.counts.not_verified === 0)
    await expect(page.getByTestId("cases")).toContainText("No case here ended not verified.");
});

test("B147.12 with no case picked the newest wrong case is shown; a click picks another", async ({
  page,
}) => {
  await opened(page, "/cases");
  const wrong = page0.cases.find((c) => c.outcome === "wrong");
  await expect(page.getByTestId("case")).toHaveAttribute("data-case", wrong?.case ?? "");
  await expect(page.locator('[data-testid=cases] li a[aria-current="true"]')).toHaveAttribute(
    "data-case",
    wrong?.case ?? "",
  );
  const right = page0.cases.find((c) => c.outcome === "right");
  await page.locator(`[data-testid=cases] li a[data-case="${right?.case}"]`).click();
  await expect(page.getByTestId("case")).toHaveAttribute("data-case", right?.case ?? "");
  const url = new URL(page.url());
  expect(url.searchParams.get("case")).toBe(right?.case);
  expect(url.searchParams.get("run")).toBe(right?.run);
  await expect(page.getByTestId("headline")).toHaveText(`Case ${right?.number} ended right.`);
});

test("B147.13 the picked case shows its path, the step that failed marked", async ({ page }) => {
  await opened(page, PICKED);
  const steps = page.getByTestId("path").locator("li");
  await expect(steps).toHaveCount(detail0.steps.length);
  expect(await steps.evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-step")))).toEqual(
    detail0.steps.map((s) => String(s.step)),
  );
  // Who did each step and where, in the environment's names; each step's outcome as a mark.
  await expect(steps.nth(0).locator("b")).toHaveText("Gus");
  await expect(steps.nth(0).locator("div span")).toHaveText("Shop");
  await expect(steps.nth(1).locator("b")).toHaveText("Dev");
  await expect(steps.nth(1).locator("div span")).toHaveText("Airline");
  expect(
    await steps.evaluateAll((nodes) =>
      nodes.map((n) => n.querySelector("[data-outcome]")?.getAttribute("data-outcome")),
    ),
  ).toEqual(detail0.steps.map((s) => s.outcome));
  await expect(page.locator('[data-testid=path] li[data-decided="true"]')).toHaveCount(1);
  await expect(page.locator("[data-testid=path] li.bad")).toHaveAttribute("data-step", "1");
  await expect(page.getByTestId("headline")).toHaveText(
    `Case ${detail0.row.number} went wrong at Dev's step.`,
  );
  await expect(page.getByTestId("played")).toContainText(
    `Learning loop ${detail0.row.loop}, the new way`,
  );
  await expect(page.getByRole("heading", { name: /^What Dev did/ })).toBeVisible();
  await expect(page.getByTestId("why")).toContainText("Why it is wrong");
  // The figure is the map's sprite, from the same atlas.
  expect(
    await steps
      .nth(1)
      .locator(".wb-fig")
      .evaluate((node) => getComputedStyle(node).backgroundImage),
  ).toContain("/art/atlas.png");
  // The links out: the trace of the case, the agent's part of it, and the map.
  await expect(page.getByRole("link", { name: "Open the trace" })).toHaveAttribute(
    "href",
    /^\/trace\?run=.*&case=/,
  );
  await expect(page.getByRole("link", { name: "Dev's part of the trace" })).toHaveAttribute(
    "href",
    /step=1$/,
  );
  await expect(page.getByRole("link", { name: "Show on the map" })).toHaveAttribute(
    "href",
    /^\/map\?case=/,
  );
});

test("B147.14 a case played both ways shows the other way; any other case shows none", async ({
  page,
}) => {
  // The picked case is the new way of learning loop 3; the loop's start played it the old way.
  await opened(page, PICKED);
  const other = page.getByTestId("other-way");
  await expect(other.getByRole("heading")).toContainText("The old way, same case");
  await expect(other.locator(".wb-said li")).toHaveCount(detail0.other_way?.lines.length ?? -1);
  await expect(other.locator(".wb-other-out [data-outcome]")).toHaveAttribute(
    "data-outcome",
    detail0.other_way?.outcome ?? "",
  );

  // A case of a loop that adopted nothing was played one way only (its row says no way).
  const once = page0.cases.find((c) => c.loop !== null && c.played_as === null);
  if (!once) throw new Error("the fixture has no case played one way only");
  await opened(page, caseAddress("/cases", once));
  await expect(page.getByTestId("case")).toHaveAttribute("data-case", once.case);
  await expect(page.getByTestId("other-way")).toHaveCount(0);
});

test("B147.7 a case not verified shows the ring and the words, in the list and the path", async ({
  page,
}) => {
  const all = copy(page0);
  const first = all.cases[0];
  if (!first) throw new Error("no recorded case");
  first.outcome = "not_verified";
  first.why = "";
  const detail = copy(detail0);
  detail.row = first;
  detail.decided = null;
  detail.other_way = null;
  for (const step of detail.steps) {
    step.outcome = "not_verified";
    step.decided = false;
  }
  await serve(page, { cases: casesAnswer(all), caseDetail: detail });
  await opened(page, caseAddress("/cases", first));
  const item = page.locator('[data-testid=cases] li a[aria-current="true"]');
  await expect(item.locator("[data-outcome]")).toHaveAttribute("data-outcome", "not_verified");
  await expect(item.locator(".wb-mark")).toHaveClass(/m-hollow_circle/);
  await expect(item).toContainText("not verified");
  await expect(page.getByTestId("headline")).toHaveText(`Case ${first.number} was not verified.`);
  const marks = page.locator("[data-testid=path] .wb-mark");
  await expect(marks).toHaveCount(detail.steps.length);
  for (const mark of await marks.all()) {
    await expect(mark).toHaveClass(/m-hollow_circle/);
    await expect(mark).toContainText("not verified");
  }
  await expect(page.getByTestId("case")).not.toContainText("ended right");
});

test("B147.8 and B147.24 an action reads as its title, or as the tool's own name with no claim", async ({
  page,
}) => {
  const detail = copy(detail0);
  if (!detail.decided) throw new Error("the recorded case has no decided step");
  detail.decided.lines = [
    {
      kind: "action",
      text: "",
      tool: "cancel_reservation",
      title: "Cancel the whole reservation",
      arguments: { reservation_id: "5BGGWZ" },
      undoable: false,
      failed: false,
    },
    {
      kind: "action",
      text: "",
      tool: "get_user_details",
      title: "Get the details of a user",
      arguments: { user_id: "u-1" },
      undoable: true,
      failed: false,
    },
    // A tool the workspace's policy does not name.
    {
      kind: "action",
      text: "",
      tool: "issue_refund",
      title: null,
      arguments: { order: "4417" },
      undoable: null,
      failed: false,
    },
  ];
  detail.other_way = null;
  await serve(page, { caseDetail: detail });
  await opened(page, PICKED);
  const lines = page.locator(".wb-said li[data-line=action]");
  await expect(lines).toHaveText([
    "Cancel the whole reservation: 5BGGWZcannot be undone",
    "Get the details of a user: u-1",
    "issue_refund: 4417",
  ]);
  await expect(lines.nth(0).locator("em")).toHaveText("cannot be undone");
  await expect(lines.nth(1).locator("em")).toHaveCount(0);
  await expect(lines.nth(2).locator("em")).toHaveCount(0);
  await expect(lines.nth(2)).toHaveAttribute("data-named", "false");
});
