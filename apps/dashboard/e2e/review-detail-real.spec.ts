import { expect, test, type Page } from "@playwright/test";

import { signedIn } from "./helpers";

/**
 * PR 5 (.claude/reports/plan-pr5-review-detail.md): the Needs approval detail on mock data only.
 *
 * Mock contract the dashboard code must satisfy (src/mocks/seed.ts and handlers.ts):
 * - One seeded pending item with id "r-unavailable" has `draft.unavailable: true`, `draft.body`
 *   null, every fact value null, no checks and `confidence` null. It is a normal row in the queue.
 * - Opening `/approvals?item=r-unavailable` selects it.
 * - For it the page shows "The draft cannot be shown right now" (the full text is in the plan),
 *   disables "Approve and send" and "Edit draft", and shows "AI confidence not measured".
 * - The existing item r1 still shows its draft, keeps Approve enabled and keyboard A works.
 */

const ID = "r-unavailable";
const UNAVAILABLE = /The draft cannot be shown right now/;

const open = async (page: Page, id: string) => {
  await signedIn(page);
  await page.goto(`/approvals?item=${id}`);
};

test("an unavailable draft says so and disables Approve and Edit", async ({ page }) => {
  await open(page, ID);
  await expect(page.getByText(UNAVAILABLE)).toBeVisible();
  await expect(page.getByText(/Open the message in the Inbox or try again/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve and send" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Edit draft" })).toBeDisabled();
});

test("keyboard A does nothing for an unavailable draft", async ({ page }) => {
  await open(page, ID);
  await expect(page.getByText(UNAVAILABLE)).toBeVisible();
  await page.keyboard.press("a");
  await expect(page.getByText("Approved and sent")).toHaveCount(0);
  await expect(page.getByText(UNAVAILABLE)).toBeVisible();
  await expect(page).toHaveURL(/item=r-unavailable/);
});

test("keyboard E does not open the editor for an unavailable draft", async ({ page }) => {
  await open(page, ID);
  await expect(page.getByText(UNAVAILABLE)).toBeVisible();
  await page.keyboard.press("e");
  await expect(page.getByRole("textbox", { name: "Edit draft reply" })).toHaveCount(0);
});

test("a confidence that was not measured is said so, never shown as 0", async ({ page }) => {
  await open(page, ID);
  await expect(page.getByText("AI confidence not measured")).toBeVisible();
  await expect(page.getByText(/AI confidence:?\s*0(%|\.0)?\b/)).toHaveCount(0);
});

test("an unavailable draft shows no empty fact values", async ({ page }) => {
  await open(page, ID);
  await expect(page.getByText(UNAVAILABLE)).toBeVisible();
  await expect(page.getByText(/\bnull\b|undefined/)).toHaveCount(0);
});

test("a normal item still shows its draft and Approve stays enabled", async ({ page }) => {
  await open(page, "r1");
  await expect(page.getByText(UNAVAILABLE)).toHaveCount(0);
  await expect(page.getByText(/We are sorry the TV arrived damaged/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve and send" })).toBeEnabled();
  await expect(page.getByRole("button", { name: "Edit draft" })).toBeEnabled();
});

test("keyboard A still approves a normal item", async ({ page }) => {
  await open(page, "r1");
  await expect(page.getByRole("button", { name: "Approve and send" })).toBeEnabled();
  await page.keyboard.press("a");
  await expect(page.getByText("Approved and sent")).toBeVisible();
});

test("at 390px the unavailable message does not overflow", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, ID);
  const message = page.getByText(UNAVAILABLE);
  await expect(message).toBeVisible();
  const box = await message.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(390);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await expect(page.getByRole("button", { name: "Approve and send" })).toBeDisabled();
});
