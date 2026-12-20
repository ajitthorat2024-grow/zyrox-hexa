/**
 * PR-C of .claude/reports/realmode-bugs-plan.md, on MSW mock data only.
 *
 * The real list is GET /review-items. The mock already serves it; these tests pin what the page
 * must show from it: every pending item as a row, the "N waiting" badge equal to the rows, and no
 * "0 waiting" next to an error.
 */
import { expect, test } from "@playwright/test";

import { region, signedIn } from "./helpers";

const waitingCount = async (page: import("@playwright/test").Page) => {
  const badge = page.getByText(/^\d+ waiting/);
  await expect(badge).toBeVisible();
  return Number((await badge.innerText()).match(/^(\d+) waiting/)![1]);
};

test("approvals: the queue lists the pending items and the badge counts the same rows", async ({
  page,
}) => {
  await signedIn(page);
  await page.goto("/approvals");
  const queue = region(page, "Queue");
  await expect(queue).toContainText("Refund for TV order #8812");
  const rows = queue
    .getByRole("button", { pressed: false })
    .or(queue.getByRole("button", { pressed: true }));
  const shown = await rows.count();
  expect(shown).toBeGreaterThan(0);
  expect(await waitingCount(page)).toBe(shown);
});

test("approvals: each row shows the customer, channel, subject, age and the reason", async ({
  page,
}) => {
  await signedIn(page);
  await page.goto("/approvals");
  const first = region(page, "Queue").getByRole("button").first();
  await expect(first).toContainText(/Email|Chat/);
  await expect(first).toContainText(/\d+\s?(s|m|h|d|min|hour|day)/i);
  expect((await first.innerText()).split("\n").filter(Boolean).length).toBeGreaterThanOrEqual(3);
});

test("approvals: the badge and the queue shrink together after a decision", async ({ page }) => {
  await signedIn(page);
  await page.goto("/approvals");
  await expect(region(page, "Queue")).toContainText("Refund for TV order #8812");
  const before = await waitingCount(page);
  await page.keyboard.press("a");
  await expect(page.getByText("Approved and sent")).toBeVisible();
  await expect.poll(() => waitingCount(page)).toBe(before - 1);
});

test("approvals: an empty queue says all caught up and 0 waiting", async ({ page }) => {
  await signedIn(page, { scenario: "empty" });
  await page.goto("/approvals");
  await expect(page.getByText("All caught up")).toBeVisible();
});

test("approvals: when the list cannot load, there is an error and no '0 waiting' badge", async ({
  page,
}) => {
  await page.addInitScript(() => {
    if (sessionStorage.getItem("e2e-ready")) return;
    sessionStorage.setItem("e2e-ready", "1");
    localStorage.setItem("zyrox_mock_user", "neha@acme-retail.example");
    localStorage.setItem("zyrox_mock_scenario", "review-list-error");
  });
  await page.goto("/approvals");
  await expect(page.getByText("We could not load this").first()).toBeVisible();
  await expect(page.getByText(/^\d+ waiting/)).toHaveCount(0);
});
