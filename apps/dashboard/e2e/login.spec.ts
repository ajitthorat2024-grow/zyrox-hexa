import { expect, test, type Page } from "@playwright/test";

import { expectNoSeriousAxeIssues } from "./helpers";

async function submit(page: Page, email: string, password: string) {
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}

test("no screen is reachable without the two-step code", async ({ page }) => {
  await page.goto("/inbox");
  await expect(page).toHaveURL(/\/login/);
  await expectNoSeriousAxeIssues(page);

  await submit(page, "neha@acme-retail.example", "demo-password");
  await expect(page.getByLabel("6-digit code")).toBeVisible();
  await page.getByLabel("6-digit code").fill("000000");
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByText("That code is not right")).toBeVisible();

  await page.getByLabel("6-digit code").fill("123456");
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Neha");

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
});

test("a wrong tenant domain is refused with a clear message", async ({ page }) => {
  await page.goto("/login");
  await submit(page, "someone@other.example", "demo-password");
  await expect(page.getByText("does not belong to any MailDesk AI workspace")).toBeVisible();
});

test("the account locks after 5 wrong passwords", async ({ page }) => {
  await page.goto("/login");
  for (let attempt = 0; attempt < 5; attempt += 1) {
    const reply = page.waitForResponse("**/api/v1/auth/login");
    await submit(page, "neha@acme-retail.example", "wrong");
    await reply;
  }
  await submit(page, "neha@acme-retail.example", "wrong");
  await expect(page.getByText("locked for 15 minutes")).toBeVisible();
});
