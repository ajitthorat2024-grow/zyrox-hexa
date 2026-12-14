import { expect, test } from "@playwright/test";

import { expectNoSeriousAxeIssues, signedIn } from "./helpers";

const SCREENS = [
  { path: "/", heading: /Good (morning|afternoon|evening), Neha/, ready: "Aisha Khan" },
  { path: "/inbox", heading: "Inbox", ready: "What the AI understood" },
  { path: "/digest", heading: "Daily digest", ready: "you today" },
  { path: "/ai-health", heading: "AI Health", ready: "Model evaluation" },
  { path: "/approvals", heading: "Needs your approval", ready: "AI draft reply" },
  { path: "/spam", heading: "Spam and auto-mail", ready: "Congratulations! You won an iPhone 17" },
  { path: "/chats", heading: "Chats", ready: "Customer record" },
  { path: "/audit", heading: "Every email and chat, on record", ready: "Reply sent, encrypted" },
  { path: "/knowledge", heading: "Knowledge documents", ready: "Winter offers 2026" },
  { path: "/connectors", heading: "Connectors", ready: "1,82,430 customers" },
  { path: "/settings", heading: "Settings", ready: "Priya Kulkarni" },
];

for (const screen of SCREENS) {
  test(`${screen.path} loads with no serious accessibility issues`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await signedIn(page);
    await page.goto(screen.path);
    await expect(page.getByRole("heading", { level: 1, name: screen.heading })).toBeVisible();
    await expect(page.getByText(screen.ready).first()).toBeVisible();
    await expectNoSeriousAxeIssues(page);
    expect(errors).toEqual([]);
  });

  test(`${screen.path} fits a 390px screen`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await signedIn(page);
    await page.goto(screen.path);
    await expect(page.getByText(screen.ready).first()).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
    await expect(page.getByRole("navigation", { name: "Main menu" })).toBeHidden();
    await page.getByRole("button", { name: "Menu", exact: true }).click();
    await expect(page.getByRole("navigation", { name: "Main menu" })).toBeVisible();
  });
}

for (const path of ["/inbox", "/approvals", "/spam", "/chats", "/audit", "/knowledge"]) {
  test(`${path} shows an error state with a retry`, async ({ page }) => {
    await signedIn(page, { scenario: "error" });
    await page.goto(path);
    await expect(page.getByText("We could not load this").first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Try again" }).first()).toBeVisible();
  });
}

const EMPTY = [
  ["/", "Connect a mailbox to get started"],
  ["/inbox", "No emails here"],
  ["/approvals", "All caught up"],
  ["/spam", "Nothing stopped here"],
  ["/chats", "No chats yet"],
  ["/knowledge", "No documents yet"],
] as const;

for (const [path, text] of EMPTY) {
  test(`${path} shows an empty state`, async ({ page }) => {
    await signedIn(page, { scenario: "empty" });
    await page.goto(path);
    await expect(page.getByText(text)).toBeVisible();
  });
}
