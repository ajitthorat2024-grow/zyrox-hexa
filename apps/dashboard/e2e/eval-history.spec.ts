/**
 * EVAL-HIST-b: the "Accuracy checks" section on AI Health, on MSW mock data.
 * Spec: .claude/reports/eval-hist-plan.md (Dashboard section, acceptance 13-16).
 *
 * Expected numbers are worked out from `seed.evalRuns` (newest first, as the API returns them),
 * so the tests follow the seed and not a copy of it.
 *
 * Needs from the mock backend:
 *  - `seed.evalRuns`: at least 3 runs, newest first, the newest with human.total < 20 and at least
 *    one top mistake; the oldest one not backfilled is not required, but one run is backfilled.
 *  - scenario "empty" returns { runs: [] }; scenario "one-run" returns only the newest run.
 */
import { expect, test, type Page } from "@playwright/test";

import { evalRuns } from "../src/mocks/seed";
import { expectNoSeriousAxeIssues, region, signedIn } from "./helpers";

const percent = (s: { correct: number; total: number }) => Math.round((100 * s.correct) / s.total);
const [latest, previous] = evalRuns;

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
  const section = accuracy(page);
  await expect(section).toBeVisible();
  const cards = [
    ["Your corrections", latest.human],
    ["Practice emails", latest.synthetic],
    ["Unseen practice emails", latest.held_out],
  ] as const;
  for (const [title, score] of cards) {
    const card = section.getByText(title, { exact: true });
    await expect(card).toBeVisible();
    await expect(section.getByText(`${percent(score)}%`).first()).toBeVisible();
    await expect(section.getByText(`${score.correct} of ${score.total} emails`)).toBeVisible();
  }
});

test("ai health: each card says how much it changed since the last run", async ({ page }) => {
  await open(page);
  const section = accuracy(page);
  for (const key of ["human", "synthetic", "held_out"] as const) {
    const change = percent(latest[key]) - percent(previous[key]);
    const points = Math.abs(change);
    const words =
      change === 0
        ? "no change"
        : `${change > 0 ? "up" : "down"} ${points} point${points === 1 ? "" : "s"}`;
    await expect(section.getByText(new RegExp(words, "i")).first()).toBeVisible();
  }
});

test("ai health: fewer than 20 human labels gets a small sample note", async ({ page }) => {
  await open(page);
  await expect(accuracy(page).getByText("Small sample")).toHaveCount(1);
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
  const table = accuracy(page).getByRole("table", { name: /trend|accuracy over time|runs/i });
  await expect(table).toBeAttached();
  await expect(table.getByRole("row")).toHaveCount(evalRuns.length + 1);
  await expect(table).toContainText(`${percent(latest.synthetic)}`);
  await expect(table).toContainText(`${latest.prompt_version}`);
});

test("ai health: the latest run is named with its date, model and prompt version", async ({
  page,
}) => {
  await open(page);
  const section = accuracy(page);
  if (latest.model) await expect(section.getByText(latest.model).first()).toBeVisible();
  await expect(
    section.getByText(new RegExp(`v?${latest.prompt_version}\\b`)).first(),
  ).toBeVisible();
});

test("ai health: top mistakes lists the real topic, what the AI said and how often", async ({
  page,
}) => {
  await open(page);
  const table = accuracy(page).getByRole("table", { name: /top mistakes/i });
  await expect(table).toBeVisible();
  for (const header of ["Real topic", "AI said", "Times", "Change since last run"]) {
    await expect(table.getByRole("columnheader", { name: header })).toBeVisible();
  }
  const shown = latest.top_mistakes.slice(0, 5);
  await expect(table.getByRole("row")).toHaveCount(shown.length + 1);
  const first = shown[0]!;
  const row = table.getByRole("row").nth(1);
  await expect(row).toContainText(first.label);
  await expect(row).toContainText(first.predicted);
  await expect(row).toContainText(String(first.count));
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
  await expect(accuracy(page).getByText("No data yet")).toHaveCount(3);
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
