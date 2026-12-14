import { expect, test, type Page } from "@playwright/test";

import { expectNoSeriousAxeIssues, region, signedIn } from "./helpers";

/**
 * M5.2d: the draft panel in the Inbox detail (mock data only, invented people, *.example.test).
 *
 * Mock contract the dashboard code must satisfy (src/mocks/seed.ts and handlers.ts, route
 * `GET /messages/:id/draft` from `seed.drafts`, keyed by message id):
 * - e1 (Rahul Mehta, trace tr_8f21c4): state "draft", review_status "pending", reason code
 *   within_policy, confidence 0.93, facts "Customer name" Rahul Mehta, "Refund number" RF-4471,
 *   "Refund amount" ₹2,499.00 (source "refunds RF-4471 · amount"), checks G6a, G7, lint and
 *   G6b ("grounding (checked again now)") all passed, body "Hello Rahul Mehta, ... RF-4471 ...".
 * - e2 (Priya Iyer): state "draft", a delivery draft whose body says the order "is shipped".
 * - e4: state "person", reason_code refund_overdue, reason_text "The refund date has passed, so
 *   a person checks it.", confidence 0.9, body null, facts [] and checks [].
 * - e6: state "none".
 * - localStorage "zyrox_mock_scenario" = "customer-down": every draft answers unavailable: true,
 *   body null, every fact value null.
 * - The panel is a labelled region named "Draft reply".
 */

const panel = (page: Page) => region(page, "Draft reply");
const NOTE = "Draft only. Nothing is sent.";
const UNAVAILABLE = "The customer system could not be reached, so the draft cannot be shown now.";

async function open(page: Page, id: string, scenario?: string) {
  await signedIn(page);
  if (scenario) {
    await page.addInitScript(
      (value) => localStorage.setItem("zyrox_mock_scenario", value),
      scenario,
    );
  }
  await page.goto(`/inbox?msg=${id}`);
}

async function openDraft(page: Page, id = "e1", scenario?: string) {
  await open(page, id, scenario);
  await expect(panel(page)).toBeVisible();
}

test("draft panel: shows the note, the chip, the reason, the confidence, facts, checks and body", async ({
  page,
}) => {
  await openDraft(page);
  const p = panel(page);
  await expect(p).toContainText(NOTE);
  await expect(p.getByText("Needs approval")).toBeVisible();
  await expect(p).toContainText("Within the rules, so a draft was written");
  await expect(p).toContainText("Confidence 93%");
  await expect(p).toContainText("Refund amount");
  await expect(p).toContainText("₹2,499.00");
  await expect(p).toContainText("refunds RF-4471 · amount");
  await expect(p).toContainText("RF-4471");
  await expect(p).toContainText("grounding (checked again now)");
  await expect(p.getByText("Passed").first()).toBeVisible();
  await expect(p.getByText("Failed")).toHaveCount(0);
  await expect(p).toContainText("Hello Rahul Mehta");
});

test("draft panel: every check says Passed in words, not colour alone", async ({ page }) => {
  await openDraft(page);
  await expect(panel(page).getByText("Passed")).toHaveCount(4);
});

test("draft panel: a delivery draft shows the status word", async ({ page }) => {
  await openDraft(page, "e2");
  await expect(panel(page)).toContainText(NOTE);
  await expect(panel(page)).toContainText("is shipped");
});

test("draft panel: there is no approve, edit, send or reject control inside it", async ({
  page,
}) => {
  await openDraft(page);
  const p = panel(page);
  for (const name of [/approve/i, /edit/i, /send/i, /reject/i]) {
    await expect(p.getByRole("button", { name })).toHaveCount(0);
    await expect(p.getByRole("link", { name })).toHaveCount(0);
  }
});

test("draft panel: a person item shows the reason and no draft text", async ({ page }) => {
  await openDraft(page, "e4");
  const p = panel(page);
  await expect(p).toContainText("A person will answer this");
  await expect(p).toContainText("The refund date has passed, so a person checks it.");
  await expect(p).toContainText("Confidence 90%");
  await expect(p).not.toContainText("Hello ");
  await expect(p).not.toContainText("Refund amount");
  await expect(p).toContainText(NOTE);
});

test("draft panel: a mail with no draft shows no panel", async ({ page }) => {
  await open(page, "e6");
  await expect(page.getByRole("link", { name: "See full trace" })).toBeVisible();
  await expect(panel(page)).toHaveCount(0);
});

test("draft panel: when the customer system is down it says so and shows no body or values", async ({
  page,
}) => {
  await openDraft(page, "e1", "customer-down");
  const p = panel(page);
  await expect(p).toContainText(UNAVAILABLE);
  await expect(p).not.toContainText("Hello Rahul");
  await expect(p).not.toContainText("RF-4471");
  await expect(p).not.toContainText("2,499");
  await expect(p).toContainText(NOTE);
  await expect(page.getByRole("link", { name: "See full trace" })).toBeVisible();
});

test("draft panel: no serious accessibility problems in each state", async ({ page }) => {
  test.setTimeout(120_000); // several axe scans in one test; slow when the machine is busy
  await openDraft(page, "e1");
  await expectNoSeriousAxeIssues(page);
  await page.goto("/inbox?msg=e4");
  await expect(panel(page)).toContainText("A person will answer this");
  await expectNoSeriousAxeIssues(page);
  await page.goto("/inbox?msg=e6");
  await expect(page.getByRole("link", { name: "See full trace" })).toBeVisible();
  await expectNoSeriousAxeIssues(page);
});

test("draft panel: no serious accessibility problems when the customer system is down", async ({
  page,
}) => {
  await openDraft(page, "e1", "customer-down");
  await expect(panel(page)).toContainText(UNAVAILABLE);
  await expectNoSeriousAxeIssues(page);
});

test("draft panel: fits a 390px phone, stays inside the screen and has 44px targets", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openDraft(page);
  await expect(panel(page)).toContainText("RF-4471");
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  const box = await panel(page).boundingBox();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(390);
  const controls = panel(page).locator("a, button");
  for (let i = 0; i < (await controls.count()); i++) {
    const b = await controls.nth(i).boundingBox();
    expect(b!.height).toBeGreaterThanOrEqual(44);
  }
  const trace = await page.getByRole("link", { name: "See full trace" }).boundingBox();
  expect(trace!.height).toBeGreaterThanOrEqual(44);
});

test("draft panel: the mock data uses only reserved example domains", async ({ page }) => {
  await openDraft(page);
  const text = await page.locator("body").innerText();
  const addresses = text.match(/[\w.+-]+@[\w.-]+\.[a-z]{2,}/gi) ?? [];
  for (const address of addresses) {
    expect(address).toMatch(/@([\w-]+\.)*(example|test)(\.\w+)?$|@example\.com$/i);
  }
});
