/**
 * RED-AUDIT-d: the "PII redacted" tile on AI Health and the reworded tile on Settings, on MSW data.
 * Spec: .claude/reports/red-audit-plan.md (PR d) and ADR-0024; wording confirmed by Ajit (Q5, Q6).
 *
 * Needs from the mock backend (coder):
 *  - `seed.aiOps.pii_redacted_24h` (> 0) and `seed.aiOps.pii_by_class_24h` with at least 4 classes,
 *    one of them "name", all counts > 0 and summing to `pii_redacted_24h`.
 *  - scenario "empty": GET /ai-ops answers `pii_redacted_24h: 0` and `pii_by_class_24h: {}`
 *    (the rest of the answer may stay as is).
 *  - AI Health, tab "4 · Privacy (PII)" (URL ?tab=privacy), "match the design" PR C: a region
 *    (aria-label) named "PII redacted" (name kept) whose visible title is "Privacy: what was hidden",
 *    with the small text "last 24 h" (exact), the 24h total (formatNumber, kept from before, shown
 *    small, e.g. "135 items hidden from the AI"), the exact wording "Numbers and ids masked, names
 *    best-effort" (ADR-0024; the image's "are masked; ... are best-effort" wording does NOT win),
 *    and a list whose items each show a plain-English class name and its count, largest first
 *    (Phones 62, Emails 41, Names 17, UPI ids 12, PAN numbers 3 in the seed). Same in real mode.
 *  - The Ops tab (?tab=ops) may show a "PII redacted" tile, but it must not be a second region
 *    named "PII redacted"; only the Privacy tab has that region.
 *  - Empty state text in that region: "Nothing hidden yet" (and no class list items).
 *  - Settings: the security tile says "Numbers and ids masked, names best-effort", no longer says
 *    "Personal data masked", and its element shows the same 24h total as AI Health.
 */
import { expect, test, type Page } from "@playwright/test";

import { formatNumber } from "../src/lib/format";
import { aiOps } from "../src/mocks/seed";
import { expectNoSeriousAxeIssues, region, signedIn } from "./helpers";

const WORDING = "Numbers and ids masked, names best-effort";
const NAMES: Record<string, string> = {
  email: "Emails",
  phone: "Phones",
  card: "Cards",
  aadhaar: "Aadhaar numbers",
  pan: "PAN numbers",
  upi: "UPI ids",
  account: "Bank accounts",
  ifsc: "IFSC codes",
  name: "Names",
  address: "Addresses",
};
const byClass = Object.entries(aiOps.pii_by_class_24h);
const total = aiOps.pii_redacted_24h;

const tile = (page: Page) => region(page, "PII redacted");

async function open(page: Page, scenario?: "empty") {
  await signedIn(page, { scenario });
  await page.goto("/ai-health?tab=privacy");
  await expect(page.getByRole("heading", { level: 1, name: "AI Health" })).toBeVisible();
}

test("pii tile: the seed has counts to show", () => {
  expect(total).toBeGreaterThan(0);
  expect(byClass.length).toBeGreaterThanOrEqual(4);
  expect(Object.keys(aiOps.pii_by_class_24h)).toContain("name");
  expect(byClass.reduce((sum, [, n]) => sum + n, 0)).toBe(total);
  for (const [cls, n] of byClass) {
    expect(NAMES[cls]).toBeTruthy();
    expect(n).toBeGreaterThan(0);
  }
});

test("pii tile: shows the 24 hour total and the agreed wording", async ({ page }) => {
  await open(page);
  const section = tile(page);
  await expect(section).toBeVisible();
  await expect(section.getByText("Privacy: what was hidden", { exact: true })).toBeVisible();
  await expect(section.getByText("last 24 h", { exact: true })).toBeVisible();
  await expect(section).toContainText(formatNumber(total));
  await expect(section.getByText(WORDING)).toBeVisible();
  await expect(page.getByText("Personal data masked")).toHaveCount(0);
  await expect(section.getByText("Nothing hidden yet")).toHaveCount(0);
});

test("pii tile: each class has a plain English row with its count", async ({ page }) => {
  await open(page);
  const section = tile(page);
  const items = section.getByRole("listitem");
  await expect(items).toHaveCount(byClass.length);
  for (const [cls, n] of byClass) {
    const row = items.filter({ hasText: NAMES[cls] });
    await expect(row).toHaveCount(1);
    await expect(row).toContainText(formatNumber(n));
  }
});

test("pii tile: classes are listed largest first, as in the design", async ({ page }) => {
  await open(page);
  const items = tile(page).getByRole("listitem");
  const expected = [...byClass].sort((a, b) => b[1] - a[1]).map(([cls]) => NAMES[cls] ?? cls);
  for (const [i, name] of expected.entries()) await expect(items.nth(i)).toContainText(name);
});

test("pii tile: real mode shows the same measured counts and no SAMPLE label", async ({ page }) => {
  await signedIn(page);
  await page.addInitScript(() => localStorage.setItem("zyrox_mock_scenario", "real"));
  await page.goto("/ai-health?tab=privacy");
  const section = tile(page);
  await expect(section.getByText("Privacy: what was hidden", { exact: true })).toBeVisible();
  await expect(section.getByRole("listitem")).toHaveCount(byClass.length);
  await expect(section).toContainText(formatNumber(total));
  await expect(section.getByText(WORDING)).toBeVisible();
  await expect(page.getByTestId("sample-chip")).toHaveCount(0);
  await expect(page.getByText(/SAMPLE/)).toHaveCount(0);
});

test("pii tile: shows numbers and class names only, never a class code or mail text", async ({
  page,
}) => {
  await open(page);
  const text = (await tile(page).innerText()).toLowerCase();
  for (const code of ["pii_by_class", "pii_redacted", "hitl"]) expect(text).not.toContain(code);
  expect(text).not.toMatch(/@/);
});

test("pii tile: an empty tenant sees a friendly empty state", async ({ page }) => {
  await open(page, "empty");
  const section = tile(page);
  await expect(section).toBeVisible();
  await expect(section.getByText("Nothing hidden yet")).toBeVisible();
  await expect(section.getByRole("listitem")).toHaveCount(0);
  await expect(section.getByText(WORDING)).toBeVisible();
});

test("pii tile: fits a 390px screen with no sideways scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  await expect(tile(page)).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  const box = await tile(page).boundingBox();
  expect(box!.x + box!.width).toBeLessThanOrEqual(390);
});

test("pii tile: AI Health has no serious accessibility issues with the tile", async ({ page }) => {
  await open(page);
  await expect(tile(page)).toBeVisible();
  await expectNoSeriousAxeIssues(page);
});

test("pii tile: the empty state has no serious accessibility issues either", async ({ page }) => {
  await open(page, "empty");
  await expect(tile(page).getByText("Nothing hidden yet")).toBeVisible();
  await expectNoSeriousAxeIssues(page);
});

test("settings: the security tile uses the new wording and the live count", async ({ page }) => {
  await signedIn(page);
  await page.goto("/settings");
  await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
  const words = page.getByText(WORDING);
  await expect(words).toBeVisible();
  await expect(page.getByText("Personal data masked")).toHaveCount(0);
  await expect(page.getByText("before the AI reads it")).toHaveCount(0);
  await expect(words.locator("xpath=..")).toContainText(formatNumber(total));
});

test("pii tile: the Ops tab has no second region named PII redacted", async ({ page }) => {
  await signedIn(page);
  await page.goto("/ai-health?tab=ops");
  await expect(page.getByRole("heading", { level: 1, name: "AI Health" })).toBeVisible();
  await expect(page.getByText("Settled without a person")).toBeVisible();
  await expect(tile(page)).toHaveCount(0);
});
