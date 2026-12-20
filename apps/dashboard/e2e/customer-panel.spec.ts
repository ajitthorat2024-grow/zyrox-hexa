import { expect, test, type Page } from "@playwright/test";

import { expectNoSeriousAxeIssues, region, signedIn } from "./helpers";

/**
 * M4.5c: the customer panel in the Inbox detail (mock data only, invented people).
 *
 * Mock contract the dashboard code must satisfy (src/mocks/seed.ts and handlers.ts):
 * - e1 (Rahul Mehta, trace tr_8f21c4): matched and verified by email, display "Rahul Mehta",
 *   refund RF-4471, amount 2499.00 INR, status issued.
 * - e3 (Vikram Rao): matched by order id only: display "Possible match, not verified", no refund,
 *   owner_verified false, summary empty.
 * - e6 (the new sender): no match, display "No match".
 * - localStorage "zyrox_mock_scenario" = "customer-down": every message detail that has a
 *   customer answers display "Customer system unavailable" with no refund.
 * - The detail panel shows the customer in a labelled region named "Customer".
 */

// Slow under load (about 26 s of a 30 s default): give each test 60 s.
test.describe.configure({ timeout: 60_000 });

const customer = (page: Page) => region(page, "Customer");

async function open(page: Page, id: string, scenario?: string) {
  await signedIn(page);
  if (scenario) {
    await page.addInitScript(
      (value) => localStorage.setItem("zyrox_mock_scenario", value),
      scenario,
    );
  }
  await page.goto(`/inbox?msg=${id}`);
  await expect(customer(page)).toBeVisible();
}

test("customer panel: a verified match shows the name, the method and the refund", async ({
  page,
}) => {
  await open(page, "e1");
  const panel = customer(page);
  await expect(panel).toContainText("Rahul Mehta");
  await expect(panel).toContainText("Matched by email");
  await expect(panel).toContainText("RF-4471");
  await expect(panel).toContainText("2,499");
  await expect(panel).not.toContainText("not verified");
});

test("customer panel: an unverified match shows no name and no refund", async ({ page }) => {
  await open(page, "e3");
  const panel = customer(page);
  await expect(panel).toContainText("Possible match, not verified");
  await expect(panel).not.toContainText("Vikram");
  await expect(panel).not.toContainText("RF-");
  await expect(panel).not.toContainText("Refund");
  await expect(panel).not.toContainText("₹");
});

test("customer panel: a new sender says No match", async ({ page }) => {
  await open(page, "e6");
  await expect(customer(page)).toContainText("No match");
  await expect(customer(page)).not.toContainText("RF-");
});

test("customer panel: when the customer system is down it says so and shows nothing old", async ({
  page,
}) => {
  await open(page, "e1", "customer-down");
  const panel = customer(page);
  await expect(panel).toContainText("Customer system unavailable");
  await expect(panel).not.toContainText("Rahul Mehta");
  await expect(panel).not.toContainText("RF-4471");
  // The rest of the detail still works.
  await expect(page.getByRole("link", { name: "See full trace" })).toBeVisible();
});

test("customer panel: the AI decision links to its trace", async ({ page }) => {
  await open(page, "e1");
  await expect(page.getByRole("link", { name: "See full trace" })).toHaveAttribute(
    "href",
    /\/audit\?trace=tr_8f21c4/,
  );
});

test("customer panel: no serious accessibility problems in any state", async ({ page }) => {
  await open(page, "e1");
  await expectNoSeriousAxeIssues(page);
  await page.goto("/inbox?msg=e3");
  await expect(customer(page)).toContainText("Possible match, not verified");
  await expectNoSeriousAxeIssues(page);
});

test("customer panel: fits a 390px phone without sideways scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, "e1");
  await expect(customer(page)).toContainText("RF-4471");
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  const box = await customer(page).boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(390);
  const link = await page.getByRole("link", { name: "See full trace" }).boundingBox();
  expect(link!.height).toBeGreaterThanOrEqual(44);
});
