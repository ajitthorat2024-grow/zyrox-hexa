/**
 * Connectors page: each section loads and fails on its own.
 *
 * In real mode GET /channel-accounts and GET /connectors/catalog can answer 501 "Not built yet".
 * The mock handlers cannot fail one endpoint, so this spec wraps window.fetch before the page
 * starts. Which endpoints fail is read from localStorage "e2e_fail" (comma separated), so a test
 * can let them recover and click "Try again". Mock data only, invented names.
 */
import { expect, test, type Page } from "@playwright/test";

import { expectNoSeriousAxeIssues, signedIn } from "./helpers";

type Endpoint = "channel-accounts" | "catalog" | "customer-sources";

async function failing(page: Page, endpoints: Endpoint[]) {
  await signedIn(page);
  await page.addInitScript((initial) => {
    if (!sessionStorage.getItem("e2e-fail-ready")) {
      sessionStorage.setItem("e2e-fail-ready", "1");
      localStorage.setItem("e2e_fail", initial.join(","));
    }
    const real = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const request = new Request(input, init);
      const url = new URL(request.url);
      const down = (localStorage.getItem("e2e_fail") ?? "").split(",");
      const hit = (
        [
          ["channel-accounts", /\/channel-accounts$/],
          ["catalog", /\/connectors\/catalog$/],
          ["customer-sources", /\/customer-sources$/],
        ] as const
      ).some(([name, path]) => down.includes(name) && path.test(url.pathname));
      if (request.method === "GET" && hit) {
        return new Response(
          JSON.stringify({
            type: "about:blank",
            title: "Not built yet",
            status: 501,
            code: "not_built",
            detail: "Not built yet",
          }),
          { status: 501, headers: { "content-type": "application/problem+json" } },
        );
      }
      return real(input, init);
    };
  }, endpoints);
}

const card = (page: Page, name: string) =>
  page.locator("li", { has: page.locator("h3", { hasText: name }) });
const errors = (page: Page) =>
  page.getByRole("alert").filter({ hasText: "We could not load this" });

test("customer sources still work when channel accounts and the catalog are not built", async ({
  page,
}) => {
  await failing(page, ["channel-accounts", "catalog"]);
  const calls: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") calls.push(new URL(r.url()).pathname);
  });
  await page.goto("/connectors");

  const rest = card(page, "REST API");
  await expect(rest).toBeVisible();
  await expect(rest).toContainText("Waiting for a test");
  await expect(card(page, "PostgreSQL")).toContainText("Connected");
  await expect(errors(page).first()).toBeVisible();

  await page.getByRole("button", { name: "Manage REST API" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await expect(dialog).toContainText(/checks/i);
  await expect(dialog.getByRole("listitem")).toHaveCount(3);
  expect(calls.some((path) => /\/customer-sources\/[^/]+\/test$/.test(path))).toBe(true);
});

test("a failed section shows its own error and Try again loads it", async ({ page }) => {
  await failing(page, ["channel-accounts", "catalog"]);
  await page.goto("/connectors");
  await expect(errors(page).first()).toBeVisible();
  await expect(errors(page).first().getByRole("button", { name: "Try again" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Email", exact: true })).toHaveCount(0);
  // the old catch-all banner must not replace or hide anything
  await expect(page.getByText("We could not check which connectors are connected")).toHaveCount(0);
  await expect(card(page, "REST API")).toBeVisible();

  await page.evaluate(() => localStorage.removeItem("e2e_fail"));
  while ((await errors(page).count()) > 0) {
    await errors(page).first().getByRole("button", { name: "Try again" }).click();
    await page.waitForTimeout(300);
  }
  await expect(page.getByRole("heading", { name: "Email", exact: true })).toBeVisible();
  await expect(card(page, "Google Workspace")).toContainText("Connected");
  await expect(card(page, "REST API")).toBeVisible();
});

test("customer sources failing leaves the mailbox section usable", async ({ page }) => {
  await failing(page, ["customer-sources"]);
  await page.goto("/connectors");
  await expect(card(page, "Google Workspace")).toContainText("Connected");
  await expect(page.getByRole("button", { name: "Manage Google Workspace" })).toBeVisible();
  await expect(errors(page).first()).toBeVisible();
  await expect(errors(page).first().getByRole("button", { name: "Try again" })).toBeVisible();
  await page.getByRole("button", { name: "Manage Google Workspace" }).click();
  await expect(
    page.getByRole("dialog").getByRole("button", { name: "Test connection" }),
  ).toBeVisible();
});

test("at 390px the partly failed page has no sideways scroll and no serious axe issues", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await failing(page, ["channel-accounts", "catalog"]);
  await page.goto("/connectors");
  await expect(card(page, "REST API")).toBeVisible();
  await expect(errors(page).first()).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await expectNoSeriousAxeIssues(page);
});
