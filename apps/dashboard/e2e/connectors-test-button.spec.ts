/**
 * M4.5d: "Test connection" for a customer data source that is already saved.
 *
 * Mock contract the dashboard mocks (src/mocks/seed.ts and handlers.ts) must follow:
 * - Seed has two customer sources: cs1 (PostgreSQL, connected, 182430 customers) and an
 *   invented cs2 (type "rest", display "REST API", status "pending", detail "Not tested yet",
 *   customer_count null).
 * - POST /customer-sources/:id/test, always HTTP 200 on success, body
 *   { ok, checks: [connect, read_only, sample_lookup], customer_count, status }.
 *   - cs1 always passes (all three checks true, count 182430, status "active").
 *   - cs2 fails on its first call (connect true, read_only false, sample_lookup false,
 *     ok false, status "failed"; the source becomes "failing"), and passes on the second
 *     (all true, count 1200; the source becomes "connected"). State is kept in the mock db.
 *   - An unknown id returns the existing 404 problem.
 *   - The "error" scenario returns 500 with a generic message (the shared route helper).
 * - Screen: a pending card shows a "Waiting for a test" chip; a failing card shows "Not working".
 *   The Manage dialog of any saved customer source has a "Test connection" button for admins
 *   only. The result lists each check as "Passed" or "Failed" in words, then a summary
 *   ("All checks passed" plus the count, or "Some checks failed"). No config, host, password,
 *   token or error text is shown. Buttons are at least 44px high; no horizontal scroll at 390px.
 */
import { expect, test, type Page } from "@playwright/test";

import { expectNoSeriousAxeIssues, signedIn } from "./helpers";

const card = (page: Page, name: string) =>
  page.locator("li", { has: page.locator("h3", { hasText: name }) });

async function openRest(page: Page) {
  await page.goto("/connectors");
  await expect(card(page, "REST API")).toBeVisible();
  await page.getByRole("button", { name: "Manage REST API" }).click();
  return page.getByRole("dialog");
}

const check = (dialog: ReturnType<Page["getByRole"]>, word: RegExp) =>
  dialog.getByRole("listitem").filter({ hasText: word });

test("a pending source card says it is waiting for a test, not connected", async ({ page }) => {
  await signedIn(page);
  await page.goto("/connectors");
  const rest = card(page, "REST API");
  await expect(rest).toContainText("Waiting for a test");
  await expect(rest).not.toContainText("Connected");
  await expect(rest).not.toContainText("Not working");
  // the existing connected source is unchanged
  await expect(card(page, "PostgreSQL")).toContainText("Connected");
});

test("Manage on a saved source has a Test connection button, 44px, keyboard reachable", async ({
  page,
}) => {
  await signedIn(page);
  const dialog = await openRest(page);
  const button = dialog.getByRole("button", { name: "Test connection" });
  await expect(button).toBeVisible();
  const box = await button.boundingBox();
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);

  let reached = false;
  for (let i = 0; i < 10 && !reached; i++) {
    await page.keyboard.press("Tab");
    reached = await button.evaluate((el) => el === document.activeElement);
  }
  expect(reached).toBe(true);
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("status")).toContainText(/checks/i);
});

test("a failed test says Failed in words, and the card becomes Not working", async ({ page }) => {
  await signedIn(page);
  const dialog = await openRest(page);
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await expect(check(dialog, /read-only/i)).toContainText("Failed");
  await expect(check(dialog, /sample|look up/i)).toContainText("Failed");
  await expect(check(dialog, /reach/i)).toContainText("Passed");
  await expect(dialog.getByRole("listitem")).toHaveCount(3);
  await expect(dialog).toContainText("Some checks failed");
  await expect(dialog).not.toContainText("All checks passed");
  await expect(card(page, "REST API")).toContainText("Not working");
  await expect(card(page, "REST API")).not.toContainText("Waiting for a test");
});

test("testing the same source again passes, shows the count and the card becomes Connected", async ({
  page,
}) => {
  await signedIn(page);
  const dialog = await openRest(page);
  const button = dialog.getByRole("button", { name: "Test connection" });
  await button.click();
  await expect(dialog).toContainText("Some checks failed");
  await button.click();
  await expect(dialog).toContainText("All checks passed");
  await expect(dialog).not.toContainText("Some checks failed");
  await expect(dialog).not.toContainText("Failed");
  await expect(dialog.getByRole("listitem")).toHaveCount(3);
  for (const item of await dialog.getByRole("listitem").all()) {
    await expect(item).toContainText("Passed");
  }
  await expect(dialog).toContainText(/1,200 customers/);
  await expect(card(page, "REST API")).toContainText("Connected");
  await expect(card(page, "REST API")).not.toContainText("Not working");
});

test("a connected source can be tested again and passes", async ({ page }) => {
  await signedIn(page);
  await page.goto("/connectors");
  await page.getByRole("button", { name: "Manage PostgreSQL" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await expect(dialog).toContainText("All checks passed");
  await expect(dialog).toContainText(/1,82,430 customers/);
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await expect(dialog).toContainText("All checks passed");
  await expect(card(page, "PostgreSQL")).toContainText("Connected");
});

test("the result shows no host, password, token, customer name or error text", async ({ page }) => {
  await signedIn(page);
  const dialog = await openRest(page);
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await expect(dialog).toContainText("Some checks failed");
  const text = (await dialog.innerText()).toLowerCase();
  for (const forbidden of [
    "password",
    "secret",
    "token",
    "traceback",
    "exception",
    "stack",
    "sql",
    "example.test",
    "http://",
    "https://",
    "aisha khan",
    "priya iyer",
  ]) {
    expect(text).not.toContain(forbidden);
  }
  expect(text).not.toMatch(/[\w.-]+@[\w.-]+/);
  expect(text).not.toMatch(/\b\d{1,3}(\.\d{1,3}){3}\b/);
});

test("a reviewer sees no Manage button, so no Test connection button", async ({ page }) => {
  await signedIn(page, { as: "priya" });
  await page.goto("/connectors");
  await expect(card(page, "REST API")).toBeVisible();
  await expect(page.getByRole("button", { name: /^Manage/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Test connection" })).toHaveCount(0);
});

test("a server error shows a plain message and the dialog stays usable", async ({ page }) => {
  await signedIn(page);
  const dialog = await openRest(page);
  // the list is already loaded; only the test call fails
  await page.evaluate(() => localStorage.setItem("zyrox_mock_scenario", "error"));
  const button = dialog.getByRole("button", { name: "Test connection" });
  await button.click();
  await expect(page.getByText(/Please try again/i).first()).toBeVisible();
  const everything = (await page.locator("body").innerText()).toLowerCase();
  expect(everything).not.toContain("server_error");
  expect(everything).not.toContain("traceback");
  await expect(dialog).toBeVisible();
  await expect(button).toBeEnabled();
  await expect(dialog.getByRole("button", { name: "Done" })).toBeEnabled();
  await expect(dialog.getByRole("listitem")).toHaveCount(0);
  await expect(card(page, "REST API")).toContainText("Waiting for a test");

  // and it recovers once the server does
  await page.evaluate(() => localStorage.removeItem("zyrox_mock_scenario"));
  await button.click();
  await expect(dialog).toContainText(/checks/i);
});

test("at 390px the dialog has no sideways scroll and the buttons are visible", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signedIn(page);
  const dialog = await openRest(page);
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await expect(dialog).toContainText("Some checks failed");
  for (const name of ["Test connection", "Disconnect", "Done"]) {
    const button = dialog.getByRole("button", { name });
    await expect(button).toBeVisible();
    const box = await button.boundingBox();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
    expect((box?.x ?? -1) >= 0).toBe(true);
    expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(390);
  }
  const overflow = await dialog.evaluate((el) => el.scrollWidth - el.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  const page_overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(page_overflow).toBeLessThanOrEqual(0);
});

test("the result view has no serious accessibility issues, failed and passed", async ({ page }) => {
  await signedIn(page);
  const dialog = await openRest(page);
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await expect(dialog).toContainText("Some checks failed");
  await expectNoSeriousAxeIssues(page);
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await expect(dialog).toContainText("All checks passed");
  await expectNoSeriousAxeIssues(page);
});
