/**
 * PR-B of .claude/reports/realmode-bugs-plan.md, on MSW mock data.
 *
 * Mock contract the coder must add: GET /messages/topic-counts honours `q` (the same filter the
 * mock GET /messages applies), and the Inbox passes the debounced search text as `q` and puts it
 * in the topic-counts query key.
 */
import { expect, test } from "@playwright/test";

import { signedIn } from "./helpers";

const chipTotal = async (page: import("@playwright/test").Page) => {
  const chip = page.getByRole("button", { name: /^All [\d,]+$/ }).first();
  const text = (await chip.innerText()).replace(/[^0-9]/g, "");
  return Number(text);
};

test("inbox: typing in the search updates the topic chips", async ({ page }) => {
  await signedIn(page);
  const countCalls: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/messages/topic-counts")) countCalls.push(r.url());
  });
  await page.goto("/inbox");
  const search = page.getByLabel("Search", { exact: true });
  await expect(search).toBeVisible();
  await expect.poll(() => chipTotal(page)).toBeGreaterThan(0);
  const before = await chipTotal(page);

  await search.fill("refund");
  await expect.poll(() => chipTotal(page)).toBeLessThan(before);
  const after = await chipTotal(page);
  expect(after).toBeGreaterThan(0);

  await search.fill("");
  await expect.poll(() => chipTotal(page)).toBe(before);
});

test("inbox: the topic-counts call carries q, and is debounced", async ({ page }) => {
  await signedIn(page);
  const urls: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/messages/topic-counts")) urls.push(r.url());
  });
  await page.goto("/inbox");
  await expect(page.getByLabel("Search", { exact: true })).toBeVisible();
  await expect.poll(() => urls.length).toBeGreaterThan(0);
  const baseline = urls.length;

  await page.getByLabel("Search", { exact: true }).pressSequentially("refund", { delay: 30 });
  await expect.poll(() => urls.some((u) => /[?&]q=refund(&|$)/.test(u))).toBe(true);
  // One call per settled search text, not one per key press (6 letters typed).
  await page.waitForTimeout(800);
  expect(urls.length - baseline).toBeLessThanOrEqual(2);
  expect(urls.filter((u) => /[?&]q=(r|re|ref|refu|refun)(&|$)/.test(u))).toEqual([]);
});
