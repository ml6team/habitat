// Design note 147 §2 (B147.4, B147.6, B147.10, B147.11): Experiment in a browser, on the
// replay of the fixture export; a scenario answers the experiment itself only for what the
// fixture lacks. Binds web/features/147-experiment.feature.
import { expect, test } from "@playwright/test";
import { copy, type ExperimentView, type Marks, opened, recorded, serve } from "./workbench";

const view0 = recorded<ExperimentView>("experiment");

function rightOf(marks: Marks | null | undefined): number {
  return (marks?.cases ?? []).flatMap((c) => c.steps).filter((s) => s === "right").length;
}

test("B147.10 the loops are listed newest first, each with its marks, counts and verdict", async ({
  page,
}) => {
  await serve(page);
  await opened(page, "/");
  const loops = page.getByTestId("loop");
  await expect(loops).toHaveCount(view0.loops.length);
  const newestFirst = [...view0.loops].sort((a, b) => b.loop - a.loop);
  await expect(loops.locator(".wb-rn")).toHaveText(
    newestFirst.map((l) => `Learning loop ${l.loop}`),
  );

  for (const [index, row] of newestFirst.entries()) {
    const article = loops.nth(index);
    const lines = article.locator(".wb-marks");
    if (row.old_way && row.new_way) {
      // Two rows over the same cases, labelled as played again.
      await expect(lines.locator(".wb-marks-label")).toHaveText(["The old way", "The new way"]);
      await expect(article.getByTestId("rows-note")).toHaveText("the same cases, played again");
      await expect(lines.nth(0)).toHaveAttribute("data-right", String(rightOf(row.old_way)));
      await expect(lines.nth(1)).toHaveAttribute("data-right", String(rightOf(row.new_way)));
      await expect(lines.nth(1).locator(".wb-mark")).toHaveCount(
        row.new_way.cases.flatMap((c) => c.steps).length,
      );
      await expect(lines.nth(1).locator("a.wb-marks-case")).toHaveCount(row.new_way.cases.length);
    } else if (row.as_found) {
      await expect(lines).toHaveCount(1);
      await expect(lines.nth(0)).toHaveAttribute("data-right", String(rightOf(row.as_found)));
      await expect(article.getByTestId("rows-note")).toHaveText("the cases as the loop found them");
    }
    // No learning loop's row says "fresh".
    await expect(article).not.toContainText(/fresh/i);
    // The verdict in the map's words, with the measurement that decided it.
    const chip = article.getByTestId("verdict");
    await expect(chip).toHaveText(
      row.verdict === "adopted"
        ? "Adopted"
        : row.verdict === "no_better"
          ? "No better"
          : "Not settled",
    );
    if (row.reason)
      await expect(article.getByTestId("reason")).toContainText(
        `right at ${row.reason.right_after} of ${row.reason.asks} asks where it failed`,
      );
    await expect(article.getByRole("link", { name: "See the cases" })).toHaveAttribute(
      "href",
      `/cases?in=${row.run}`,
    );
    await expect(article.getByRole("link", { name: "Show on the map" })).toHaveAttribute(
      "href",
      `/map?agent=${row.agent}`,
    );
  }

  // The last row is the baseline condition.
  const rows = page.locator(".wb-round");
  await expect(rows.last()).toHaveAttribute("data-testid", "baseline");
  await expect(rows.last().locator(".wb-rn")).toHaveText("Baseline condition");
  await expect(rows.last().locator(".wb-marks")).toHaveAttribute(
    "data-right",
    String(rightOf(view0.baseline?.marks)),
  );

  // The chart's points equal the rows' counts: the baseline, then each loop, oldest first.
  const points = page.getByTestId("chart").locator("circle");
  const drawn = await points.evaluateAll((nodes) =>
    nodes.map((n) => [
      n.getAttribute("data-point"),
      n.getAttribute("data-right"),
      n.getAttribute("data-filled"),
    ]),
  );
  const oldestFirst = [...view0.loops].sort((a, b) => a.loop - b.loop);
  expect(drawn).toEqual([
    ["Baseline", String(rightOf(view0.baseline?.marks)), "true"],
    ...oldestFirst.map((l) => [
      String(l.loop),
      String(rightOf(l.new_way ?? l.as_found)),
      String(l.verdict === "adopted"),
    ]),
  ]);
});

test("B147.10 no two of the chart's labels overlap, whatever the number of loops", async ({
  page,
}) => {
  // 21 Nov 2026: with eight loops "Baseline" ran into "1" under the chart.
  const view = copy(view0);
  const one = view0.loops[0];
  if (!one) throw new Error("the fixture has no loop");
  view.loops = Array.from({ length: 8 }, (_, i) => ({ ...copy(one), loop: i + 1 }));
  await serve(page, { experiment: view });
  await opened(page, "/");
  const labels = page.getByTestId("chart").locator(".axis text");
  await expect(labels).toHaveCount(2 + 1 + 8);
  const boxes = await labels.evaluateAll((nodes) =>
    nodes.map((n) => {
      const r = n.getBoundingClientRect();
      return { text: n.textContent, left: r.left, right: r.right, top: r.top, bottom: r.bottom };
    }),
  );
  for (const [i, a] of boxes.entries()) {
    for (const b of boxes.slice(i + 1)) {
      const apart =
        a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top;
      expect(apart, `"${a.text}" and "${b.text}" overlap`).toBe(true);
    }
  }
});

test("B147.10 a mark opens its case; only a proof run's rows are labelled fresh", async ({
  page,
}) => {
  const view = copy(view0);
  const fresh = (right: number): Marks => ({
    fresh: true,
    tally: { right, of: 2, cases_right: right, cases: 2 },
    cases: [
      {
        run: "cmp",
        case: "t1",
        outcome: right > 0 ? "right" : "wrong",
        steps: [right > 0 ? "right" : "wrong"],
      },
      {
        run: "cmp",
        case: "t2",
        outcome: right > 1 ? "right" : "wrong",
        steps: [right > 1 ? "right" : "wrong"],
      },
    ],
  });
  view.proofs = [
    {
      run: "cmp",
      agent: "dev",
      what: "instructions",
      verdict: "no_better",
      old_way: fresh(1),
      new_way: fresh(1),
    },
  ];
  await serve(page, { experiment: view });
  await opened(page, "/");
  const proof = page.getByTestId("proof");
  await expect(proof.locator(".wb-rn")).toHaveText("Proof run");
  await expect(proof.getByTestId("rows-note")).toHaveText("fresh cases");
  await expect(proof.getByTestId("verdict")).toHaveText("No better");
  await expect(page.getByTestId("loop").getByText(/fresh/i)).toHaveCount(0);

  const first = page.getByTestId("loop").first().locator("a.wb-marks-case").first();
  const key = await first.getAttribute("data-case");
  await first.click();
  await expect(page).toHaveURL(/\/cases\?run=/);
  expect(new URL(page.url()).searchParams.get("case")).toBe(key);
});

test("B147.6 with nothing adopted the headline says so; a loop that ended no better keeps its row", async ({
  page,
}) => {
  const view = copy(view0);
  view.headline = { ...view.headline, changes_adopted: 0, learned: false };
  for (const loop of view.loops) {
    loop.verdict = loop.loop % 2 === 0 ? "no_better" : "not_settled";
    loop.as_found = loop.as_found ?? loop.new_way ?? null;
    loop.old_way = null;
    loop.new_way = null;
    for (const change of loop.changes) change.outcome = "not_adopted";
  }
  await serve(page, { experiment: view });
  await opened(page, "/");
  await expect(page.getByTestId("headline")).toContainText("Nothing was adopted.");
  await expect(page.getByTestId("workbench")).not.toContainText(/it learned/i);
  const loops = page.getByTestId("loop");
  await expect(loops).toHaveCount(view.loops.length);
  for (const article of await loops.all()) {
    await expect(article.getByTestId("verdict")).toHaveText(/^(No better|Not settled)$/);
    await expect(article.locator(".wb-marks")).toHaveCount(1);
    await expect(article.getByTestId("reason")).toBeVisible();
  }
  // No dot of the chart is filled but the baseline's.
  await expect(page.locator('[data-testid=chart] circle[data-filled="true"]')).toHaveCount(1);
});

test("B147.6 a change adopted with no more ending right: both counts, never 'it learned'", async ({
  page,
}) => {
  const view = copy(view0);
  view.headline = {
    changes_adopted: 3,
    more_right: 3,
    faster: 0,
    within_range: false,
    // Even a response that says it learned is not believed against its own counts.
    learned: true,
    now: { right: 1, of: 7, cases_right: 0, cases: 3 },
    baseline: { right: 4, of: 7, cases_right: 1, cases: 3 },
  };
  await serve(page, { experiment: view });
  await opened(page, "/");
  await expect(page.getByTestId("headline")).toHaveText(
    "It adopted 3 changes. 1 of 7 steps in 3 cases ends right, down from 4.",
  );
  await expect(page.getByTestId("workbench")).not.toContainText(/it learned/i);
  // A loop that adopted while its marks show no more right says that the screen decided.
  const disagreeing = view0.loops.filter((l) => l.verdict === "adopted" && l.disagrees);
  await expect(page.getByTestId("disagrees")).toHaveCount(disagreeing.length);
});

test("B147.6 it says it learned when a change was adopted and more end right", async ({ page }) => {
  const view = copy(view0);
  view.headline = {
    changes_adopted: 2,
    more_right: 2,
    faster: 0,
    within_range: false,
    learned: true,
    now: { right: 5, of: 7, cases_right: 2, cases: 3 },
    baseline: { right: 2, of: 7, cases_right: 0, cases: 3 },
  };
  await serve(page, { experiment: view });
  await opened(page, "/");
  await expect(page.getByTestId("headline")).toHaveText(
    "It learned. 5 of 7 steps in 3 cases now end right, up from 2.",
  );
});

test("B147.11 what changed for people is shown with two maps, and absent without", async ({
  page,
}) => {
  // The export holds no verification map, so the replay's experiment has none to compare.
  await opened(page, "/");
  await expect(page.getByTestId("people")).toHaveCount(0);

  // The recorded response is the projection's answer with the two maps made (the baseline
  // condition's and the latest learning loop's): both counts are named.
  const people = view0.people;
  if (!people) throw new Error("the recorded experiment has no change for people");
  await serve(page, { experiment: view0 });
  await opened(page, "/");
  const panel = page.getByTestId("people");
  await expect(panel.getByRole("heading")).toHaveText("What changed for people");
  await expect(panel).toContainText(
    `The person is asked at ${people.asked_now} kinds of step now, against ${people.asked_baseline} at the baseline condition.`,
  );

  // And the kinds of step that changed, when some did.
  const view = copy(view0);
  view.people = { asked_baseline: 5, asked_now: 3, changed: ["Cancel an order"] };
  await page.unrouteAll();
  await serve(page, { experiment: view });
  await opened(page, "/");
  await expect(panel).toContainText(
    "The person is asked at 3 kinds of step now, against 5 at the baseline condition. Changed: Cancel an order.",
  );
});

test("B147.4 a sealed measurement is counts only: no mark, no case, no link", async ({ page }) => {
  const view = copy(view0);
  // Control holds no sealed case (note 147, check 3): the measurement is a tally with no cases.
  const counts = (right: number): Marks => ({
    fresh: true,
    tally: { right, of: 20, cases_right: right, cases: 20 },
    cases: [],
  });
  view.proofs = [
    {
      run: "sealed",
      agent: "dev",
      what: "tools",
      verdict: "graduated",
      old_way: counts(9),
      new_way: counts(16),
    },
  ];
  const served = await serve(page, { experiment: view });
  await opened(page, "/");
  const proof = page.getByTestId("proof");
  await expect(proof.locator(".wb-marks-count")).toHaveText(["9 of 20 right", "16 of 20 right"]);
  await expect(proof.locator(".wb-mark")).toHaveCount(0);
  await expect(proof.locator("a.wb-marks-case")).toHaveCount(0);
  await expect(proof.locator('a[href*="/trace"]')).toHaveCount(0);
  // Nothing of a case was asked of control for it.
  expect(served.asked().filter((path) => path.startsWith("/api/cases"))).toEqual([]);
});
