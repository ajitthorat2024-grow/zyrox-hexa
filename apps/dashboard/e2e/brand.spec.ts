import { expect, test } from "@playwright/test";

import { expectNoSeriousAxeIssues, signedIn } from "./helpers";

/** Collect the URL of every response that is a 404 while the page loads. */
function watchMissing(page: import("@playwright/test").Page) {
  const missing: string[] = [];
  page.on("response", (response) => {
    if (response.status() === 404) missing.push(response.url());
  });
  return missing;
}

test("the login page shows the plain text name and no logo", async ({ page }) => {
  const missing = watchMissing(page);
  await page.goto("/login");
  await page.waitForLoadState("networkidle");

  await expect(page).toHaveTitle(/MailDesk AI/);
  await expect(page.getByText("MailDesk AI", { exact: true }).first()).toBeVisible();
  await expect(page.locator("img")).toHaveCount(0);
  await expect(page.locator('svg[viewBox="0 0 120 120"]')).toHaveCount(0);
  await expect(page.locator('link[rel~="icon"][href*="logo"]')).toHaveCount(0);

  expect(missing.filter((url) => /logo\.svg|favicon/.test(url))).toEqual([]);
  expect((await page.request.get("/logo.svg")).status()).toBe(404);
  await expectNoSeriousAxeIssues(page);
});

test("the app shell shows the plain text name and no logo mark", async ({ page }) => {
  const missing = watchMissing(page);
  await signedIn(page);
  await page.goto("/");
  await page.waitForLoadState("networkidle");

  await expect(page).toHaveTitle(/MailDesk AI/);
  const brand = page.getByRole("link", { name: "MailDesk AI" }).first();
  await expect(brand).toBeVisible();
  await expect(brand.locator("svg, img")).toHaveCount(0);
  await expect(page.locator('svg[viewBox="0 0 120 120"]')).toHaveCount(0);

  expect(missing.filter((url) => /logo\.svg|favicon/.test(url))).toEqual([]);
  await expectNoSeriousAxeIssues(page);
});
