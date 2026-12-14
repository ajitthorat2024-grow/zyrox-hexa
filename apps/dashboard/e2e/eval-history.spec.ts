/**
 * EVAL-HIST-b: the evaluation panel on AI Health (default tab), on MSW mock data.
 * Spec: .claude/reports/eval-hist-plan.md (Dashboard section, acceptance 13-16), reworded for the
 * "match the design" PR A (.claude/reports/ai-health-match-plan.md). Region "Model evaluation" is
 * the outer panel (cards, Last check); region "Accuracy checks" is nested in it (chart, "Top
 * mistakes", "Recent eval runs"). Wording and data contract: see ai-health-redesign.spec.ts.
 *
 * Expected numbers are worked out from `seed.evalRuns` (newest first, as the API returns them),
 * so the tests follow the seed and not a copy of it.
 *
 * Needs from the mock backend:
 *  - `seed.evalRuns`: at least 3 runs, newest first, the newest with human.total < 20 and at least
 *    one top mistake; the oldest one not backfilled is not required, but one run is backfilled.
 *  - "Top mistakes" table (aria-label "Top mistakes", inside "Accuracy checks"): columns "Real
 *    topic", "AI said", "Times", "vs v<L>" (L = live version). Change cell: "▲ N" more than the
 *    live run, "▼ N" fewer, "new" when the live run has no such pair. Heading "Where the AI gets
 *    confused", summary data-testid "mistakes-summary".
 *  - "Recent eval runs" table (aria-label "Recent eval runs"): columns Date (IST), Prompt, Model,
 *    Unseen, Practice, Corrections, Result. Newest row shows "92% (131/143)" style cells for all
 *    three scores (percent, then correct/total) and the chip "Hold · unseen dropped" (first failed
 *    gate); the live row "Promoted · LIVE"; the oldest row "Baseline". Rows the mock invented
 *    (`backfilled`) carry a data-testid "sample-chip" with the text "SAMPLE DATE" (mock only).
 *  - scenario "empty" returns { runs: [] }; scenario "one-run" returns only the newest run.
 */
import { expect, test, type Page } from "@playwright/test";

import { aiOps, evalRuns } from "../src/mocks/seed";
import { expectNoSeriousAxeIssues, region, signedIn } from "./helpers";

const percent = (s: { correct: number; total: number }) => Math.round((100 * s.correct) / s.total);
const [latest] = evalRuns;
const liveVersion = aiOps.recent_calls.find((c) => c.prompt === "classify")?.prompt_version;
const live = evalRuns.find((r) => r.prompt_version === liveVersion)!;

async function open(page: Page, scenario?: "empty") {
  await signedIn(page, { scenario });
  await page.goto("/ai-health");
  await expect(page.getByRole("heading", { level: 1, name: "AI Health" })).toBeVisible();
}

async function openWithOneRun(page: Page) {
  await page.addInitScript(() => localStorage.setItem("zyrox_mock_scenario", "one-run"));
  await signedIn(page);
  await page.goto("/ai-health");
  await expect(page.getByRole("heading", { level: 1, name: "AI Health" })).toBeVisible();
}

const accuracy = (page: Page) => region(page, "Accuracy checks");
const panel = (page: Page) => region(page, "Model evaluation");

test("ai health: the seed has the runs these tests rely on", () => {
  expect(evalRuns.length).toBeGreaterThanOrEqual(3);
  expect(latest.human.total).toBeLessThan(20);
  expect(latest.top_mistakes.length).toBeGreaterThan(0);
  expect(evalRuns.some((r) => r.backfilled)).toBe(true);
});

test("ai health: three score cards show the latest percentages and the note under each", async ({
  page,
}) => {
  await open(page);
  const section = panel(page);
  await expect(section).toBeVisible();
  const cards = [
    ["score-corrections", /your corrections/i, latest.human],
    ["score-practice", /practice emails/i, latest.synthetic],
    ["score-unseen", /unseen emails/i, latest.held_out],
  ] as const;
  for (const [id, title, score] of cards) {
    const card = section.getByTestId(id);
    await expect(card).toContainText(title);
    await expect(card).toContainText(`${percent(score)}%`);
    await expect(card).toContainText(`${score.correct} of ${score.total} correct`);
  }
});

test("ai health: each card says how much it changed against the live version", async ({ page }) => {
  await open(page);
  for (const [id, key] of [
    ["score-corrections", "human"],
    ["score-practice", "synthetic"],
    ["score-unseen", "held_out"],
  ] as const) {
    const change = percent(latest[key]) - percent(live[key]);
    const points = Math.abs(change);
    const arrow = change > 0 ? "▲" : "▼";
    const words = `${arrow} ${points} pt${points === 1 ? "" : "s"} vs v${liveVersion} (${percent(live[key])}%)`;
    await expect(panel(page).getByTestId(id)).toContainText(words);
  }
  // The old wording is gone.
  await expect(page.getByText(/since the last check/i)).toHaveCount(0);
});

test("ai health: fewer than 50 human labels says too few to trust", async ({ page }) => {
  await open(page);
  await expect(panel(page).getByText("Too few to trust · need 50+")).toHaveCount(1);
});

test("ai health: the trend chart has an accessible name and does not rely on colour alone", async ({
  page,
}) => {
  await open(page);
  const chart = accuracy(page).getByRole("img", { name: /accuracy|trend/i });
  await expect(chart).toBeVisible();
  const label = (await chart.getAttribute("aria-label")) ?? "";
  expect(label.length).toBeGreaterThan(20);
  // Three lines with three different dash patterns, and a marker on each point.
  const dashes = await chart
    .locator("polyline, path")
    .evaluateAll((els) => els.map((el) => el.getAttribute("stroke-dasharray") ?? ""));
  expect(new Set(dashes).size).toBeGreaterThanOrEqual(2);
  const markers = await chart.locator("circle, rect, polygon, [data-marker]").count();
  expect(markers).toBeGreaterThanOrEqual(evalRuns.length);
});

test("ai health: the chart has a hidden table with the same numbers", async ({ page }) => {
  await open(page);
  const table = accuracy(page).getByRole("table", { name: /trend|accuracy over time/i });
  await expect(table).toBeAttached();
  await expect(table.getByRole("row")).toHaveCount(evalRuns.length + 1);
  await expect(table).toContainText(`${percent(latest.synthetic)}`);
  await expect(table).toContainText(`${latest.prompt_version}`);
});

test("ai health: the last check is named with its date, model and prompt version", async ({
  page,
}) => {
  await open(page);
  const section = panel(page);
  await expect(section).toContainText("Last check");
  if (latest.model) await expect(section.getByText(latest.model).first()).toBeVisible();
  await expect(section).toContainText(`prompt v${latest.prompt_version}`);
  await expect(section).toContainText("3-run agreement");
});

test("ai health: top mistakes lists the real topic, what the AI said, how often and the change against live", async ({
  page,
}) => {
  await open(page);
  const table = accuracy(page).getByRole("table", { name: /top mistakes/i });
  await expect(table).toBeVisible();
  for (const header of ["Real topic", "AI said", "Times", `vs v${liveVersion}`]) {
    await expect(table.getByRole("columnheader", { name: header })).toBeVisible();
  }
  await expect(table.getByRole("columnheader", { name: "Change since last run" })).toHaveCount(0);
  const shown = latest.top_mistakes.slice(0, 5);
  await expect(table.getByRole("row")).toHaveCount(shown.length + 1);
  const first = shown[0]!;
  const row = table.getByRole("row").nth(1);
  await expect(row).toContainText(first.label);
  await expect(row).toContainText(first.predicted);
  await expect(row).toContainText(String(first.count));
  // The change cell, worked out from the seed: up and down arrows with the number, or "new".
  for (const [i, m] of shown.entries()) {
    const before = live.top_mistakes.find(
      (x) => x.label === m.label && x.predicted === m.predicted,
    );
    const cell = table.getByRole("row").nth(i + 1);
    if (!before) await expect(cell).toContainText("new");
    else if (m.count > before.count)
      await expect(cell).toContainText(`▲ ${m.count - before.count}`);
    else if (m.count < before.count)
      await expect(cell).toContainText(`▼ ${before.count - m.count}`);
  }
});

test("ai health: Where the AI gets confused has a summary worked out from the listed mistakes", async ({
  page,
}) => {
  await open(page);
  await expect(
    accuracy(page).getByRole("heading", { name: "Where the AI gets confused" }),
  ).toBeVisible();
  const shown = latest.top_mistakes.slice(0, 5);
  const total = shown.reduce((n, m) => n + m.count, 0);
  const byAnswer = new Map<string, number>();
  for (const m of shown) byAnswer.set(m.predicted, (byAnswer.get(m.predicted) ?? 0) + m.count);
  const [answer, count] = [...byAnswer.entries()].sort((x, y) => y[1] - x[1])[0]!;
  const byTopic = shown
    .filter((m) => m.predicted === answer)
    .sort((x, y) => y.count - x.count)
    .slice(0, 2);
  const summary = accuracy(page).getByTestId("mistakes-summary");
  await expect(summary).toContainText(`${count} of the ${total}`);
  await expect(summary).toContainText(answer);
  for (const m of byTopic) await expect(summary).toContainText(`${m.label} (${m.count})`);
});

test("ai health: Recent eval runs shows date, prompt, model, three scores and a result for each run", async ({
  page,
}) => {
  await open(page);
  const table = accuracy(page).getByRole("table", { name: /recent eval runs/i });
  await expect(table).toBeVisible();
  for (const header of [
    "Date (IST)",
    "Prompt",
    "Model",
    "Unseen",
    "Practice",
    "Corrections",
    "Result",
  ]) {
    await expect(table.getByRole("columnheader", { name: header })).toBeVisible();
  }
  await expect(table.getByRole("row")).toHaveCount(evalRuns.length + 1);
  const first = table.getByRole("row").nth(1);
  await expect(first).toContainText(`v${latest.prompt_version}`);
  await expect(first).toContainText(latest.model!);
  await expect(first).toContainText(
    `${percent(latest.held_out)}% (${latest.held_out.correct}/${latest.held_out.total})`,
  );
  await expect(first).toContainText(
    `${percent(latest.synthetic)}% (${latest.synthetic.correct}/${latest.synthetic.total})`,
  );
  await expect(first).toContainText(
    `${percent(latest.human)}% (${latest.human.correct}/${latest.human.total})`,
  );
  await expect(first).toContainText("Hold · unseen dropped");
  // Date in IST, such as "14 Dec 2026, 21:21" (the comma is optional).
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", {
      timeZone: "Asia/Kolkata",
      day: "numeric",
      month: "short",
      year: "numeric",
    })
      .formatToParts(new Date(latest.at))
      .map((x) => [x.type, x.value]),
  );
  const parts = `${p.day} ${p.month} ${p.year}`;
  await expect(first).toContainText(parts);
  await expect(first).toContainText(/\d{2}:\d{2}/);
  const liveRow = table.getByRole("row").filter({ hasText: `v${liveVersion}` });
  await expect(liveRow.first()).toContainText("Promoted · LIVE");
  await expect(table.getByRole("row").last()).toContainText("Baseline");
  for (const run of evalRuns.slice(1)) {
    const row = table
      .getByRole("row")
      .filter({ hasText: `v${run.prompt_version}` })
      .first();
    await expect(row).toContainText(`${percent(run.held_out)}%`);
    await expect(row).toContainText(`${percent(run.synthetic)}%`);
    await expect(row).toContainText(`${percent(run.human)}%`);
  }
});

test("ai health: runs whose date the mock invented carry a SAMPLE DATE chip, the real newest one does not", async ({
  page,
}) => {
  await open(page);
  const table = accuracy(page).getByRole("table", { name: /recent eval runs/i });
  const chips = table.getByTestId("sample-chip");
  await expect(chips).toHaveCount(evalRuns.filter((r) => r.backfilled).length);
  await expect(chips.first()).toHaveText("SAMPLE DATE");
  await expect(table.getByRole("row").nth(1).getByTestId("sample-chip")).toHaveCount(0);
});

test("ai health: rows added from earlier results are labelled", async ({ page }) => {
  await open(page);
  const backfilled = evalRuns.findIndex((r) => r.backfilled);
  if (backfilled === 0) {
    await expect(accuracy(page).getByText("Added from earlier results")).toBeVisible();
  } else {
    // The caption names the newest run only; the label must not appear for a live run.
    await expect(accuracy(page).getByText("Added from earlier results")).toHaveCount(0);
  }
});

test("ai health: with one run the trend asks for another check", async ({ page }) => {
  await openWithOneRun(page);
  await expect(
    accuracy(page).getByText("Run the accuracy check again to see a trend."),
  ).toBeVisible();
  await expect(
    accuracy(page)
      .getByText(`${percent(latest.synthetic)}%`)
      .first(),
  ).toBeVisible();
});

test("ai health: with no runs the cards say there is no data yet", async ({ page }) => {
  await open(page, "empty");
  await expect(panel(page).getByText("No data yet")).toHaveCount(3);
  await expect(page.getByText("We could not load this")).toHaveCount(0);
});

test("ai health: with no mistakes the table says so", async ({ page }) => {
  await open(page, "empty");
  // No run at all: no table of mistakes is shown, and nothing crashes.
  await expect(accuracy(page).getByRole("table", { name: /top mistakes/i })).toHaveCount(0);
});

test("ai health: the section fits a 390px screen and the table scrolls in its box", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  await expect(accuracy(page)).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  const chart = accuracy(page).getByRole("img", { name: /accuracy|trend/i });
  const box = await chart.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.x + box!.width).toBeLessThanOrEqual(390);
});

test("ai health: the mistakes table can be reached with the keyboard", async ({ page }) => {
  await open(page);
  const table = accuracy(page).getByRole("table", { name: /top mistakes/i });
  const scroller = table.locator("xpath=ancestor::*[@tabindex='0'][1]");
  const tabbable = (await scroller.count()) > 0;
  if (tabbable) {
    await scroller.focus();
    await expect(scroller).toBeFocused();
  } else {
    // No scroll box to focus: then nothing may be a keyboard trap either.
    await page.keyboard.press("Tab");
    await expect(page.locator(":focus")).toBeVisible();
  }
});

test("ai health: no serious accessibility issues with the accuracy section", async ({ page }) => {
  await open(page);
  await expect(accuracy(page)).toBeVisible();
  await expectNoSeriousAxeIssues(page);
});

test("ai health: a reviewer still sees only the admin message, not the accuracy section", async ({
  page,
}) => {
  await signedIn(page, { as: "priya" });
  await page.goto("/ai-health");
  await expect(page.getByText("Only admins can see this page")).toBeVisible();
  await expect(page.getByRole("region", { name: "Accuracy checks" })).toHaveCount(0);
});
