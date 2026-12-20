/**
 * PR D1 of .claude/reports/real-stubs-cheap-plan.md, on MSW mock data (invented values only).
 *
 * What the screens must do once the real endpoints exist (they answer like the mock does):
 *  - Connectors lists the groups from GET /connectors/catalog (Email, Chat, Customer data, Team
 *    alerts) and nothing calls a stubbed endpoint.
 *  - The Assign dialog lists people from GET /users for a supervisor; when the API says 403 (an
 *    agent) the dialog shows the friendly error state and the page keeps working.
 *  - The Overview "AI health" card reads GET /ai-ops (admin only) and never calls
 *    GET /aiops/health. Without `ai:read` (supervisor, agent, reviewer, ml_lead) the card is not
 *    shown and no failing request is made.
 * Existing mock-based specs (connectors-sections, mock-seed-contract) are not changed.
 */
import { expect, test, type Page } from "@playwright/test";

import { signedIn } from "./helpers";

test.describe.configure({ timeout: 60_000 });

function watchRequests(page: Page) {
  const paths: string[] = [];
  const failed: string[] = [];
  page.on("request", (r) => paths.push(new URL(r.url()).pathname));
  page.on("response", (r) => {
    if (r.status() >= 400) failed.push(`${r.status()} ${new URL(r.url()).pathname}`);
  });
  return { paths, failed };
}

const asked = (paths: string[], suffix: string) => paths.some((p) => p.endsWith(suffix));

async function forbidUsers(page: Page) {
  await page.addInitScript(() => {
    const real = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const request = new Request(input, init);
      const url = new URL(request.url);
      if (request.method === "GET" && /\/users$/.test(url.pathname)) {
        return new Response(
          JSON.stringify({
            type: "about:blank",
            title: "Forbidden",
            status: 403,
            code: "forbidden",
            detail: "Your role cannot do this.",
          }),
          { status: 403, headers: { "content-type": "application/problem+json" } },
        );
      }
      return real(input, init);
    };
  });
}

test.describe("Connectors page lists the catalog", () => {
  test("every group from the catalog is shown, each with at least one connector card", async ({
    page,
  }) => {
    await signedIn(page, { as: "neha" });
    const calls = watchRequests(page);
    await page.goto("/connectors");
    for (const title of ["Email", "Chat", "Customer data", "Team alerts"]) {
      const heading = page.getByRole("heading", { level: 2, name: title, exact: true });
      await expect(heading).toBeVisible();
      const section = page.locator("section", { has: heading });
      await expect(section.locator("li").first()).toBeVisible();
    }
    expect(asked(calls.paths, "/connectors/catalog")).toBe(true);
    expect(calls.failed.filter((f) => /catalog/.test(f))).toEqual([]);
    await expect(page.getByText("We could not load this")).toHaveCount(0);
  });

  test("a connector marked soon cannot be connected", async ({ page }) => {
    await signedIn(page, { as: "neha" });
    await page.goto("/connectors");
    const whatsapp = page.locator("li", { has: page.locator("h3", { hasText: "WhatsApp" }) });
    await expect(whatsapp).toBeVisible();
    await expect(whatsapp.getByRole("button", { name: "Connect WhatsApp" })).toHaveCount(0);
  });
});

test.describe("Assign dialog lists people from /users", () => {
  test("a supervisor opens Assign to team and picks from the list of people", async ({ page }) => {
    await signedIn(page, { as: "amit" });
    const calls = watchRequests(page);
    await page.goto("/approvals");
    await page.getByRole("button", { name: "Assign to team" }).first().click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    const options = dialog.getByRole("combobox").locator("option");
    await expect(options.first()).toHaveText("Choose a person");
    await expect.poll(() => options.count()).toBeGreaterThan(1);
    // only a name per option: no email addresses or role codes are shown in the list
    for (const text of await options.allInnerTexts()) expect(text).not.toContain("@");
    expect(asked(calls.paths, "/users")).toBe(true);
    await expect(dialog.getByRole("button", { name: "Assign", exact: true })).toBeDisabled();
  });

  test("an agent whose list is refused (403) sees the friendly error, not a crash", async ({
    page,
  }) => {
    await signedIn(page, { as: "rahul" });
    await forbidUsers(page);
    const crashes: string[] = [];
    page.on("pageerror", (e) => crashes.push(e.message));
    await page.goto("/approvals");
    await page.getByRole("button", { name: "Assign to team" }).first().click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("alert")).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Assign", exact: true })).toBeDisabled();
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByText(/waiting/).first()).toBeVisible();
    expect(crashes).toEqual([]);
  });
});

test.describe("Overview AI health card by role", () => {
  test("an admin sees the figures from /ai-ops and the page never calls /aiops/health", async ({
    page,
  }) => {
    await signedIn(page, { as: "neha" });
    const calls = watchRequests(page);
    await page.goto("/");
    const heading = page.getByRole("heading", { name: "AI health" });
    await expect(heading).toBeVisible();
    const card = heading.locator("xpath=../.."); // the card around the heading row
    await expect(card).toContainText("182"); // classified in 24h, from the /ai-ops sample
    await expect(card).toContainText("84%"); // share needing no person (auto_share 0.84)
    await expect(card).toContainText("80%"); // reply check accuracy (eval_accuracy 0.8)
    expect(asked(calls.paths, "/ai-ops")).toBe(true);
    expect(asked(calls.paths, "/aiops/health")).toBe(false);
    expect(calls.failed).toEqual([]);
  });

  for (const [who, role] of [
    ["amit", "supervisor"],
    ["rahul", "agent"],
    ["priya", "reviewer"],
  ] as const) {
    test(`a ${role} does not see the AI health card and nothing fails`, async ({ page }) => {
      await signedIn(page, { as: who });
      const calls = watchRequests(page);
      await page.goto("/");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
      await expect(page.getByRole("heading", { name: "AI health" })).toHaveCount(0);
      expect(asked(calls.paths, "/ai-ops")).toBe(false);
      expect(asked(calls.paths, "/aiops/health")).toBe(false);
      expect(calls.failed).toEqual([]);
    });
  }
});
