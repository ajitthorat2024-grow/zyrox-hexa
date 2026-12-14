/**
 * AI Health redesign, PR 1: "Model evaluation" box, "Should vN go live?" card, accuracy by prompt
 * version chart. On MSW mock data. Spec: .claude/reports/ai-health-plan.md (acceptance 1-9, 12-13).
 *
 * MOCK-DATA CONTRACT (src/mocks/seed.ts and handlers.ts; invented data only)
 *  - `evalRuns`: newest first, at least 4 runs with 4 different prompt versions (for example
 *    v5, v4, v3, v2). The newest is the tested version. The runs keep `backfilled` on at least one
 *    row, the newest keeps `human.total` below 20 (and below 50, so the corrections gate fails) and
 *    at least one top mistake (eval-history.spec.ts relies on all of this).
 *  - One overfitting case: for some version, unseen % is lower than the next lower version's while
 *    practice % is higher (the current seed has it at v5: unseen 94 -> 92, practice 91 -> 92).
 *  - `aiOps.recent_calls` has a `classify` call whose prompt_version is the live version (v4), so
 *    the page reads "v5 tested / v4 live". The newest classify call decides the live version.
 *  - New scenario "no-live" (localStorage zyrox_mock_scenario): /ai-ops returns the same data with
 *    no `classify` call in recent_calls; /ai-health/evals returns the normal runs.
 *  - Scenarios "empty" (no runs) and "one-run" (newest run only) already exist.
 *
 * SELECTORS AND WORDING (the coder must match)
 *  - Region: aria-label "Model evaluation", above "Accuracy checks". Inside it, three cards with
 *    data-testid "score-unseen", "score-practice", "score-corrections". Each shows its title
 *    ("Unseen", "Practice", "Corrections"), the percentage, and "n of m emails".
 *    Unseen and Practice also carry the chip text "Test data". Corrections does not.
 *    With no run, each card shows "No data yet" (and no other element in the region does).
 *  - Go-live card: data-testid "go-live", heading "Should vN go live?" (N = newest run's version),
 *    one list item per gate, each containing the gate words below, then the line
 *    "vN tested / vM live", then a verdict line: "Ready to go live" only when all three gates passed,
 *    otherwise "Not yet". Gate words: "Passed", "Failed", "Not measured yet" (words, not colour).
 *      unseen:      text matches /unseen.*90%/i
 *      no_drop:     text matches /(no drop|not dropped)/i
 *      corrections: text matches /50.*corrections|corrections.*50/i
 *    Live version unknown: the line reads "Live version not known yet" instead of "vM live".
 *    With no run at all the card is not shown (or shows no gate, verdict or version).
 *  - Chart (inside the "Accuracy checks" region, replacing "How accuracy changed over time"):
 *    role img with an aria-label starting "Accuracy by prompt version"; y-axis labels 50%, 75%,
 *    100% (nothing below 50%); a dashed line data-testid "target-line" and text "Target 90%";
 *    three lines with three different stroke-dasharray values and a marker on each point; x labels
 *    "v2".."v5"; a sr-only table with aria-label "Accuracy over time by prompt version" and one
 *    row per version (plus the header row). Overfitting warning text starts "Possible overfitting"
 *    and names the version, for example "Possible overfitting at v5: ..."; absent when none.
 *  - The chart must not print "No data yet" (the old spec counts exactly 3 of those in
 *    "Accuracy checks"); with fewer than 2 versions it shows
 *    "Run the accuracy check again to see a trend."
 *
 * EXISTING eval-history.spec.ts: the redesign must keep, inside region "Accuracy checks": the three
 * cards titled "Your corrections", "Practice emails", "Unseen practice emails" with "n of m emails"
 * and "up/down N points"; exactly one "Small sample"; the role img whose name matches
 * /accuracy|trend/ (only one such img), with at least two dash patterns and at least one marker per
 * run; the table named /trend|accuracy over time|runs/ with (runs + 1) rows, so every seed run needs
 * its own prompt version; the "Latest check" line with model and prompt version;
 * "Top mistakes" table; "Added from earlier results"; the one-run hint; exactly 3 "No data yet"
 * when empty; no horizontal overflow at 390px; axe clean; reviewers see only the admin message.
 */
import { expect, test, type Page } from "@playwright/test";

import { aiOps, evalRuns } from "../src/mocks/seed";
import { expectNoSeriousAxeIssues, region, signedIn } from "./helpers";

type Scenario = "empty" | "one-run" | "no-live";
type Score = { correct: number; total: number };

const pct = (s: Score) => (100 * s.correct) / s.total;
const whole = (s: Score) => Math.round(pct(s));
const tested = evalRuns[0];
const liveCall = aiOps.recent_calls.find((c) => c.prompt === "classify");
const liveVersion = liveCall?.prompt_version;
const liveRun = evalRuns.find((r) => r.prompt_version === liveVersion);

async function open(page: Page, scenario?: Scenario) {
  await signedIn(page);
  if (scenario) {
    await page.addInitScript((name) => localStorage.setItem("zyrox_mock_scenario", name), scenario);
  }
  await page.goto("/ai-health");
  await expect(page.getByRole("heading", { level: 1, name: "AI Health" })).toBeVisible();
}

const hero = (page: Page) => region(page, "Model evaluation");
const accuracy = (page: Page) => region(page, "Accuracy checks");
const goLive = (page: Page) => hero(page).getByTestId("go-live");

test("redesign: the seed meets the mock-data contract", () => {
  const versions = evalRuns.map((r) => r.prompt_version);
  expect(new Set(versions).size).toBeGreaterThanOrEqual(4);
  expect(versions.every((v) => v !== null)).toBe(true);
  expect(tested.human.total).toBeLessThan(20);
  expect(liveCall, "a classify call in ai-ops recent_calls").toBeDefined();
  expect(liveRun, "a run for the live version").toBeDefined();
  const byVersion = [...evalRuns].sort((a, b) => a.prompt_version! - b.prompt_version!);
  const overfit = byVersion.some(
    (r, i) =>
      i > 0 &&
      pct(r.held_out) < pct(byVersion[i - 1]!.held_out) &&
      pct(r.synthetic) > pct(byVersion[i - 1]!.synthetic),
  );
  expect(overfit, "one overfitting case in the seed").toBe(true);
});

test.describe("Model evaluation box", () => {
  test("Unseen is the main score, with Practice and Corrections beside it", async ({ page }) => {
    await open(page);
    const box = hero(page);
    await expect(box).toBeVisible();
    for (const [id, title, score] of [
      ["score-unseen", "Unseen", tested.held_out],
      ["score-practice", "Practice", tested.synthetic],
      ["score-corrections", "Corrections", tested.human],
    ] as const) {
      const card = box.getByTestId(id);
      await expect(card).toBeVisible();
      await expect(card).toContainText(title);
      await expect(card).toContainText(`${whole(score)}%`);
      await expect(card).toContainText(`${score.correct} of ${score.total} emails`);
    }
  });

  test("the Unseen card is the biggest", async ({ page }) => {
    await open(page);
    const box = hero(page);
    const size = async (id: string) => {
      const b = await box.getByTestId(id).boundingBox();
      return b!.width * b!.height;
    };
    expect(await size("score-unseen")).toBeGreaterThan(await size("score-practice"));
    expect(await size("score-unseen")).toBeGreaterThan(await size("score-corrections"));
  });

  test("Practice and Unseen say Test data, Corrections does not", async ({ page }) => {
    await open(page);
    const box = hero(page);
    await expect(box.getByTestId("score-unseen").getByText("Test data")).toBeVisible();
    await expect(box.getByTestId("score-practice").getByText("Test data")).toBeVisible();
    await expect(box.getByTestId("score-corrections").getByText("Test data")).toHaveCount(0);
    await expect(box.getByText("Test data")).toHaveCount(2);
  });

  test("a small number of corrections is called a small sample", async ({ page }) => {
    await open(page);
    await expect(hero(page).getByTestId("score-corrections")).toContainText("Small sample");
  });
});

test.describe("Should vN go live?", () => {
  test("the card is headed with the tested version and lists three gates in words", async ({
    page,
  }) => {
    await open(page);
    const card = goLive(page);
    await expect(
      card.getByRole("heading", { name: `Should v${tested.prompt_version} go live?` }),
    ).toBeVisible();
    const items = card.getByRole("listitem");
    await expect(items).toHaveCount(3);
    await expect(items.nth(0)).toHaveText(/unseen.*90%/i);
    await expect(items.nth(1)).toHaveText(/no drop|not dropped/i);
    await expect(items.nth(2)).toHaveText(/50.*corrections|corrections.*50/i);
    for (const i of [0, 1, 2]) {
      await expect(items.nth(i)).toHaveText(/Passed|Failed|Not measured yet/);
    }
  });

  test("with the seed: unseen passes, no drop fails, corrections fail, and the verdict is Not yet", async ({
    page,
  }) => {
    // Worked out from the seed so the test follows it: tested unseen vs the live version's.
    const unseen = pct(tested.held_out) >= 90 ? "Passed" : "Failed";
    const noDrop = pct(tested.held_out) >= pct(liveRun!.held_out) ? "Passed" : "Failed";
    const corrections = tested.human.total >= 50 ? "Passed" : "Failed";
    await open(page);
    const items = goLive(page).getByRole("listitem");
    await expect(items.nth(0)).toContainText(unseen);
    await expect(items.nth(1)).toContainText(noDrop);
    await expect(items.nth(2)).toContainText(corrections);
    expect(corrections).toBe("Failed");
    await expect(goLive(page)).toContainText("Not yet");
    await expect(goLive(page)).not.toContainText("Ready to go live");
  });

  test("each gate shows its words, so colour is never the only signal", async ({ page }) => {
    await open(page);
    const items = goLive(page).getByRole("listitem");
    for (let i = 0; i < 3; i++) {
      const text = (await items.nth(i).innerText()).trim();
      expect(text).toMatch(/Passed|Failed|Not measured yet/);
    }
  });

  test("it says which version was tested and which is live", async ({ page }) => {
    await open(page);
    await expect(goLive(page)).toContainText(
      `v${tested.prompt_version} tested / v${liveVersion} live`,
    );
  });

  test("with no live version the page says so and the no-drop gate is not measured", async ({
    page,
  }) => {
    await open(page, "no-live");
    const card = goLive(page);
    await expect(card).toContainText(`v${tested.prompt_version} tested`);
    await expect(card).toContainText(/live version not known yet/i);
    await expect(card.getByRole("listitem").nth(1)).toContainText("Not measured yet");
    await expect(card).not.toContainText("Ready to go live");
    await expect(card).not.toContainText(/v\d+ live/);
  });

  test("with one run the live run is missing, so the no-drop gate is not measured", async ({
    page,
  }) => {
    await open(page, "one-run");
    const card = goLive(page);
    await expect(card.getByRole("listitem").nth(1)).toContainText("Not measured yet");
    await expect(card).toContainText("Not yet");
  });
});

test.describe("Accuracy by prompt version chart", () => {
  const chart = (page: Page) =>
    accuracy(page).getByRole("img", { name: /^Accuracy by prompt version/ });

  test("has an accessible name and the old trend card is gone", async ({ page }) => {
    await open(page);
    await expect(chart(page)).toBeVisible();
    const label = (await chart(page).getAttribute("aria-label")) ?? "";
    expect(label.length).toBeGreaterThan(30);
    await expect(accuracy(page).getByText("How accuracy changed over time")).toHaveCount(0);
  });

  test("the y-axis starts at 50% and the 90% target line is dashed and labelled", async ({
    page,
  }) => {
    await open(page);
    const svg = chart(page);
    await expect(svg.getByText("Target 90%")).toBeVisible();
    await expect(svg.locator("text").first()).toBeVisible();
    const labels = await svg.locator("text").allTextContents();
    const ticks = labels
      .map((t) => t.trim())
      .filter((t) => /^\d+%$/.test(t))
      .map((t) => parseInt(t, 10));
    expect(ticks).toContain(50);
    expect(ticks).toContain(100);
    expect(Math.min(...ticks.filter((n) => n !== 90))).toBe(50);
    await expect(svg.getByText("Target 90%")).toBeVisible();
    const dash = await svg.getByTestId("target-line").getAttribute("stroke-dasharray");
    expect(dash ?? "").not.toBe("");
  });

  test("the target line sits above 75% and below 100% on the axis", async ({ page }) => {
    await open(page);
    const svg = chart(page);
    const y = async (text: string) =>
      Number(await svg.getByText(text, { exact: true }).first().getAttribute("y"));
    const target = Number(await svg.getByTestId("target-line").first().getAttribute("y1"));
    // Higher on screen = smaller y. Tick label y is a few pixels below its line.
    expect(target).toBeLessThan((await y("75%")) - 4);
    expect(target).toBeGreaterThan((await y("100%")) - 4);
  });

  test("three lines use three different dash patterns, each with markers", async ({ page }) => {
    await open(page);
    const svg = chart(page);
    const lines = svg.locator("polyline");
    await expect(lines).toHaveCount(3);
    const dashes = await lines.evaluateAll((els) =>
      els.map((e) => e.getAttribute("stroke-dasharray") ?? ""),
    );
    expect(new Set(dashes).size).toBe(3);
    const markers = await svg.locator("circle, rect, polygon").count();
    expect(markers).toBeGreaterThanOrEqual(evalRuns.length * 3);
  });

  test("the x-axis is labelled by prompt version", async ({ page }) => {
    await open(page);
    for (const run of evalRuns) {
      await expect(chart(page).getByText(`v${run.prompt_version}`, { exact: true })).toHaveCount(1);
    }
  });

  test("a hidden table has one row per version with the same numbers", async ({ page }) => {
    await open(page);
    const table = accuracy(page).getByRole("table", {
      name: "Accuracy over time by prompt version",
    });
    await expect(table).toBeAttached();
    await expect(table.getByRole("row")).toHaveCount(evalRuns.length + 1);
    for (const run of evalRuns) {
      const row = table.getByRole("row").filter({
        has: page.getByRole("rowheader", { name: String(run.prompt_version), exact: true }),
      });
      await expect(row).toContainText(`${whole(run.held_out)}%`);
      await expect(row).toContainText(`${whole(run.synthetic)}%`);
      await expect(row).toContainText(`${whole(run.human)}%`);
    }
  });

  test("the overfitting warning appears when unseen falls while practice rises", async ({
    page,
  }) => {
    await open(page);
    const warning = accuracy(page).getByText(/Possible overfitting/);
    await expect(warning).toBeVisible();
    await expect(warning).toContainText(`v${tested.prompt_version}`);
  });

  test("with one run the chart asks for another check and there is no warning", async ({
    page,
  }) => {
    await open(page, "one-run");
    await expect(
      accuracy(page).getByText("Run the accuracy check again to see a trend."),
    ).toBeVisible();
    await expect(accuracy(page).getByText(/Possible overfitting/)).toHaveCount(0);
    await expect(accuracy(page).getByText("Target 90%")).toHaveCount(0);
  });
});

test.describe("Empty and one-run", () => {
  test("no runs: every card says No data yet and no verdict is claimed", async ({ page }) => {
    await open(page, "empty");
    const box = hero(page);
    await expect(box).toBeVisible();
    await expect(box.getByText("No data yet")).toHaveCount(3);
    await expect(box).not.toContainText(/Passed|Failed|Not yet|Ready to go live/);
    await expect(box).not.toContainText(/v\d+ tested/);
    await expect(box.getByText("Test data")).toHaveCount(0);
    await expect(page.getByText("We could not load this")).toHaveCount(0);
    await expect(accuracy(page).getByText("No data yet")).toHaveCount(3);
    await expect(accuracy(page).getByText(/Possible overfitting/)).toHaveCount(0);
  });

  test("one run: the cards show the newest run and no change is invented", async ({ page }) => {
    await open(page, "one-run");
    const box = hero(page);
    await expect(box.getByTestId("score-unseen")).toContainText(`${whole(tested.held_out)}%`);
    await expect(box.getByTestId("score-unseen")).toContainText(
      `${tested.held_out.correct} of ${tested.held_out.total} emails`,
    );
    await expect(box.getByText("No data yet")).toHaveCount(0);
  });
});

test.describe("Honest numbers", () => {
  test("every percentage in the box comes from a saved run, or is the 90% target", async ({
    page,
  }) => {
    await open(page);
    const allowed = new Set<string>(["90%"]);
    for (const run of evalRuns) {
      for (const s of [run.held_out, run.synthetic, run.human]) {
        allowed.add(`${whole(s)}%`);
        allowed.add(`${pct(s).toFixed(1)}%`);
      }
    }
    const text = await hero(page).innerText();
    const found = text.match(/\d+(?:\.\d+)?%/g) ?? [];
    expect(found.length).toBeGreaterThan(0);
    for (const value of found) expect(allowed, `unexpected number ${value}`).toContain(value);
  });

  test("the box shows no personal data and no email text", async ({ page }) => {
    await open(page);
    const text = await hero(page).innerText();
    expect(text).not.toMatch(/@/);
    expect(text).not.toMatch(/\b\d{10,}\b/);
  });

  test("with no live version no number is invented for the live score", async ({ page }) => {
    await open(page, "no-live");
    const text = await goLive(page).innerText();
    const live = liveRun
      ? [`${whole(liveRun.held_out)}%`, `${pct(liveRun.held_out).toFixed(1)}%`]
      : [];
    for (const value of live) {
      // The tested run may share a rounded value only by chance; the live-only number must not show.
      if (
        value !== `${whole(tested.held_out)}%` &&
        value !== `${pct(tested.held_out).toFixed(1)}%`
      ) {
        expect(text).not.toContain(value);
      }
    }
  });
});

test.describe("Small screens and access", () => {
  test("at 390px nothing overflows and the chart fits", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page);
    await expect(hero(page)).toBeVisible();
    await expect(goLive(page)).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
    for (const box of [await goLive(page).boundingBox(), await hero(page).boundingBox()]) {
      expect(box).not.toBeNull();
      expect(box!.x + box!.width).toBeLessThanOrEqual(390);
    }
    const chartBox = await accuracy(page)
      .getByRole("img", { name: /^Accuracy by prompt version/ })
      .boundingBox();
    expect(chartBox).not.toBeNull();
    expect(chartBox!.x + chartBox!.width).toBeLessThanOrEqual(390);
  });

  test("buttons and links in the new sections are at least 44px tall", async ({ page }) => {
    await open(page);
    for (const scope of [hero(page), accuracy(page)]) {
      const targets = scope.locator("a[href], button, [role='button'], input, select");
      const count = await targets.count();
      for (let i = 0; i < count; i++) {
        const box = await targets.nth(i).boundingBox();
        if (box) expect(box.height, `target ${i}`).toBeGreaterThanOrEqual(44);
      }
    }
  });

  test("no serious accessibility issues, including colour contrast", async ({ page }) => {
    await open(page);
    await expect(goLive(page)).toBeVisible();
    await expect(accuracy(page)).toBeVisible();
    await expectNoSeriousAxeIssues(page);
  });

  test("no serious accessibility issues in the empty state", async ({ page }) => {
    await open(page, "empty");
    await expect(hero(page)).toBeVisible();
    await expectNoSeriousAxeIssues(page);
  });

  test("a reviewer still sees only the admin message", async ({ page }) => {
    await signedIn(page, { as: "priya" });
    await page.goto("/ai-health");
    await expect(page.getByText("Only admins can see this page")).toBeVisible();
    await expect(hero(page)).toHaveCount(0);
  });
});
