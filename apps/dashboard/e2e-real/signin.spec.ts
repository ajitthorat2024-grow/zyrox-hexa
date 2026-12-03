import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { PASSWORD, codeFor, emailFor, secretFor } from "./authenticator";

async function password(page: Page, name: string, secret = PASSWORD) {
  await page.getByLabel("Work email").fill(emailFor(name));
  await page.getByLabel("Password", { exact: true }).fill(secret);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}

async function enterCode(page: Page, code: string, button: string) {
  await page.getByLabel("6-digit code").fill(code);
  await page.getByRole("button", { name: button }).click();
}

async function expectNoSeriousAxeIssues(page: Page) {
  const results = await new AxeBuilder({ page }).analyze();
  const serious = results.violations.filter((v) => ["serious", "critical"].includes(v.impact!));
  expect(serious.map((v) => v.id)).toEqual([]);
}

test("an admin signs in with a password and an authenticator code, then signs out", async ({
  page,
}) => {
  const secret = secretFor("asha");
  await page.goto("/inbox");
  await expect(page).toHaveURL(/\/login/); // nothing is reachable without a session
  await expectNoSeriousAxeIssues(page);

  await password(page, "asha");
  await expect(page.getByRole("heading", { name: "Two-step code" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign out" })).toHaveCount(0);

  await enterCode(page, "000000", "Verify");
  await expect(page.getByText("That code is not right")).toBeVisible();

  await enterCode(page, codeFor(secret), "Verify");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Asha");

  // The session is a real cookie, so it survives a reload and the API answers for it.
  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Asha");
  const me = await page.request.get("/api/v1/me");
  expect(await me.json()).toMatchObject({
    user: { email: emailFor("asha"), role: "admin" },
    tenant: { name: "E2E Co" },
  });

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
  expect((await page.request.get("/api/v1/me")).status()).toBe(401);
  await page.goto("/inbox");
  await expect(page).toHaveURL(/\/login/);
});

test("a wrong password is refused without saying which part was wrong", async ({ page }) => {
  await page.goto("/login");
  await password(page, "agent", "not-the-password");
  await expect(page.getByText("The email or password is not right.")).toBeVisible();
  await page.getByLabel("Work email").fill("nobody@e2e.test");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByText("The email or password is not right.")).toBeVisible();
});

test("five wrong passwords lock the account, even for the right password", async ({ page }) => {
  await page.goto("/login");
  for (let attempt = 0; attempt < 5; attempt += 1) {
    const reply = page.waitForResponse("**/api/v1/auth/login");
    await password(page, "lockme", "wrong-wrong-wrong");
    await reply;
  }
  await expect(page.getByText("locked for 15 minutes")).toBeVisible();
  await password(page, "lockme");
  await expect(page.getByText("locked for 15 minutes")).toBeVisible();
});

test("an admin without an authenticator must set one up before getting in", async ({ page }) => {
  await page.goto("/login");
  await password(page, "new-admin");
  await expect(page.getByRole("heading", { name: "Set up two-step sign in" })).toBeVisible();
  await expect(page.getByAltText("QR code for your authenticator app")).toBeVisible();
  await expectNoSeriousAxeIssues(page);
  await expect(page.getByRole("button", { name: "Sign out" })).toHaveCount(0);

  // The key shown on screen is the real one: a code made from it is accepted.
  const secret = (await page.locator("code").innerText()).trim();
  expect(secret).toMatch(/^[A-Z2-7]{32}$/);
  await enterCode(page, "000000", "Turn on and sign in");
  await expect(page.getByText("That code is not right")).toBeVisible();
  await enterCode(page, codeFor(secret), "Turn on and sign in");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("New");

  // From now on it is the ordinary code step. The first code's 30 seconds are used up.
  await page.getByRole("button", { name: "Sign out" }).click();
  await password(page, "new-admin");
  await expect(page.getByRole("heading", { name: "Two-step code" })).toBeVisible();
  await enterCode(page, codeFor(secret, 1), "Verify");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("New");
});

test("someone who is not an admin can sign in with the password alone", async ({ page }) => {
  await page.goto("/login");
  await password(page, "agent");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Agent");
});

test("a code cannot be used twice", async ({ page, browser }) => {
  const code = codeFor(secretFor("again"));
  await page.goto("/login");
  await password(page, "again");
  await enterCode(page, code, "Verify");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Again");

  const second = await (await browser.newContext()).newPage();
  await second.goto("/login");
  await password(second, "again");
  await enterCode(second, code, "Verify");
  await expect(second.getByText("That code is not right")).toBeVisible();
});

test("Google sign-in is hidden while it is switched off", async ({ page }) => {
  await page.goto("/login");
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /Continue with Google/ })).toHaveCount(0);
  await page.goto("/login?error=google_no_account");
  await expect(page.getByText("No account here uses that Google address")).toBeVisible();
});
