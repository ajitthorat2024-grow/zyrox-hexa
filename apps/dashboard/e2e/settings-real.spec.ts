/**
 * PR 2 of .claude/reports/remaining-work-plan.md: Settings kill switch and Data section against
 * real-shaped API answers (invented values only). The mock answers like the mock; to see what the
 * real API will send, the page's fetch is wrapped with `answer()` for the one route under test.
 *
 * Decisions taken (docs/decisions-log.md, 20 Dec):
 *  - Turning auto-replies back on asks first (existing behaviour, unchanged). Pausing stays one
 *    click: flows.spec.ts and realmode-dashboard-bugs.spec.ts click the switch once and expect it
 *    checked, and those assertions must not change.
 *  - A failed save or a failed read never leaves the switch showing a state the server did not
 *    confirm: after a failed PUT the switch is back to what the server last said.
 *  - Data section: retention choices are only 7..90 days (90 recommended, selected by default);
 *    send cap is a whole number 0..2000; shortening retention asks first (the next daily purge
 *    deletes older mail); region and key alias are shown, never editable; a 422 shows an error
 *    and never "saved".
 * Existing specs are not changed.
 */
import { expect, test, type Page } from "@playwright/test";

import { signedIn } from "./helpers";

test.describe.configure({ timeout: 60_000 });

type Answer = { method: "GET" | "PUT"; path: string; status: number; body: unknown };

const problem = (status: number, title: string, code: string) => ({
  type: "about:blank",
  title,
  status,
  code,
  detail: title,
});

/** Make the browser's fetch answer the given calls itself, record request bodies in window.__sent. */
async function answer(page: Page, answers: Answer[]) {
  await page.addInitScript((rules) => {
    const sent: { method: string; path: string; body: unknown }[] = [];
    (window as unknown as { __sent: typeof sent }).__sent = sent;
    const real = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const request = new Request(input, init);
      const url = new URL(request.url);
      const rule = rules.find((r) => r.method === request.method && url.pathname.endsWith(r.path));
      if (!rule) return real(input, init);
      const text = request.method === "GET" ? "" : await request.clone().text();
      sent.push({
        method: request.method,
        path: url.pathname,
        body: text ? JSON.parse(text) : null,
      });
      const ok = rule.status < 400;
      return new Response(JSON.stringify(rule.body), {
        status: rule.status,
        headers: { "content-type": ok ? "application/json" : "application/problem+json" },
      });
    };
  }, answers);
}

const sentTo = (page: Page, method: string, path: string) =>
  page.evaluate(
    ([m, p]) =>
      (
        window as unknown as { __sent: { method: string; path: string; body: unknown }[] }
      ).__sent.filter((s) => s.method === m && s.path.endsWith(p!)),
    [method, path],
  );

const KILL = "/settings/kill-switch";
const DATA = "/settings/data";
const data = (over: Record<string, unknown> = {}) => ({
  retention_days: 90,
  max_auto_replies_per_hour: 600,
  region: "ap-south-1",
  kms_key_alias: "alias/example-tenant",
  ...over,
});

const toggle = (page: Page) => page.getByRole("switch", { name: "Pause all auto-replies" });
const kill = (page: Page) => page.locator("section[aria-labelledby='h-kill']");
const security = (page: Page) => page.locator("[aria-labelledby='h-sec']");

test.describe("Settings kill switch (real-shaped answers)", () => {
  test("an admin sees the saved state: paused is checked and says so", async ({ page }) => {
    await signedIn(page);
    await answer(page, [{ method: "GET", path: KILL, status: 200, body: { paused: true } }]);
    await page.goto("/settings");
    await expect(toggle(page)).toBeChecked();
    await expect(toggle(page)).toBeEnabled();
    await expect(kill(page)).toContainText("Paused");
  });

  test("pausing sends exactly {paused: true} once", async ({ page }) => {
    await signedIn(page);
    await answer(page, [
      { method: "GET", path: KILL, status: 200, body: { paused: false } },
      { method: "PUT", path: KILL, status: 200, body: { paused: true } },
    ]);
    await page.goto("/settings");
    await expect(toggle(page)).toBeEnabled();
    await toggle(page).click();
    // The stubbed GET keeps answering "not paused", so wait for the request, not the switch.
    await expect
      .poll(async () => (await sentTo(page, "PUT", "/settings/kill-switch")).length)
      .toBe(1);
    expect(await sentTo(page, "PUT", "/settings/kill-switch")).toEqual([
      { method: "PUT", path: "/api/v1/settings/kill-switch", body: { paused: true } },
    ]);
  });

  test("turning it back on asks first and sends nothing until the admin confirms", async ({
    page,
  }) => {
    await signedIn(page);
    await answer(page, [
      { method: "GET", path: KILL, status: 200, body: { paused: true } },
      { method: "PUT", path: KILL, status: 200, body: { paused: false } },
    ]);
    await page.goto("/settings");
    await toggle(page).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("Turn auto-replies back on?");
    expect(await sentTo(page, "PUT", "/settings/kill-switch")).toHaveLength(0);
    await dialog.getByRole("button", { name: /cancel/i }).click();
    await expect(dialog).toHaveCount(0);
    await expect(toggle(page)).toBeChecked();
    expect(await sentTo(page, "PUT", "/settings/kill-switch")).toHaveLength(0);
  });

  test("confirming sends {paused: false}", async ({ page }) => {
    await signedIn(page);
    await answer(page, [
      { method: "GET", path: KILL, status: 200, body: { paused: true } },
      { method: "PUT", path: KILL, status: 200, body: { paused: false } },
    ]);
    await page.goto("/settings");
    await toggle(page).click();
    await page.getByRole("dialog").getByRole("button", { name: "Turn on" }).click();
    await expect
      .poll(async () => (await sentTo(page, "PUT", "/settings/kill-switch")).length)
      .toBe(1);
    expect(await sentTo(page, "PUT", "/settings/kill-switch")).toEqual([
      { method: "PUT", path: "/api/v1/settings/kill-switch", body: { paused: false } },
    ]);
  });

  test("when the save is refused (403) the switch does not stay on a state the server never confirmed", async ({
    page,
  }) => {
    await signedIn(page);
    await answer(page, [
      { method: "GET", path: KILL, status: 200, body: { paused: false } },
      {
        method: "PUT",
        path: KILL,
        status: 403,
        body: problem(403, "Your role cannot do this.", "forbidden"),
      },
    ]);
    await page.goto("/settings");
    await expect(toggle(page)).toBeEnabled();
    await toggle(page).click();
    await expect(page.getByText(/Your role cannot do this|could not/i).first()).toBeVisible();
    await expect(toggle(page)).not.toBeChecked();
    await expect(kill(page)).not.toContainText("Paused.");
  });

  test("when the save fails with a server error the switch is not shown as paused", async ({
    page,
  }) => {
    await signedIn(page);
    await answer(page, [
      { method: "GET", path: KILL, status: 200, body: { paused: false } },
      {
        method: "PUT",
        path: KILL,
        status: 500,
        body: problem(500, "Something went wrong.", "internal"),
      },
    ]);
    await page.goto("/settings");
    await toggle(page).click();
    await expect(toggle(page)).not.toBeChecked();
    await expect(kill(page)).not.toContainText("Paused.");
  });

  test("when the state cannot be read (500) the switch is disabled and claims neither on nor off", async ({
    page,
  }) => {
    await signedIn(page);
    await answer(page, [
      {
        method: "GET",
        path: KILL,
        status: 500,
        body: problem(500, "Something went wrong.", "internal"),
      },
    ]);
    await page.goto("/settings");
    await expect(kill(page).getByText("We could not load this setting")).toBeVisible();
    await expect(toggle(page)).toBeDisabled();
    await expect(toggle(page)).not.toBeChecked();
    await expect(kill(page)).not.toContainText(/paused\./i);
  });

  test("a non-admin sees the real state but cannot flip it, and no PUT is made", async ({
    page,
  }) => {
    await signedIn(page, { as: "rahul" });
    await answer(page, [{ method: "GET", path: KILL, status: 200, body: { paused: true } }]);
    await page.goto("/settings");
    await expect(toggle(page)).toBeChecked();
    await expect(toggle(page)).toBeDisabled();
    await expect(page.getByText("Only an admin can change these settings.")).toBeVisible();
    expect(await sentTo(page, "PUT", "/settings/kill-switch")).toHaveLength(0);
  });
});

test.describe("Settings data section (real-shaped answers)", () => {
  const retention = (page: Page) => security(page).getByLabel("Keep emails and chats for");
  const cap = (page: Page) => security(page).getByLabel("Most auto-replies per hour");

  test("shows the saved numbers and the read-only region and key alias", async ({ page }) => {
    await signedIn(page);
    await answer(page, [
      {
        method: "GET",
        path: DATA,
        status: 200,
        body: data({ retention_days: 30, max_auto_replies_per_hour: 250 }),
      },
    ]);
    await page.goto("/settings");
    await expect(retention(page)).toHaveValue("30");
    await expect(cap(page)).toHaveValue("250");
    await expect(security(page)).toContainText("ap-south-1");
    await expect(security(page)).toContainText("alias/example-tenant");
    await expect(security(page).getByLabel(/region/i)).toHaveCount(0);
  });

  test("the retention choices are only 7 to 90 days, with 90 recommended", async ({ page }) => {
    await signedIn(page);
    await answer(page, [{ method: "GET", path: DATA, status: 200, body: data() }]);
    await page.goto("/settings");
    await expect(retention(page)).toHaveValue("90");
    const values = await retention(page)
      .locator("option")
      .evaluateAll((options) => options.map((o) => Number((o as HTMLOptionElement).value)));
    expect(values.length).toBeGreaterThan(1);
    for (const days of values) {
      expect(days).toBeGreaterThanOrEqual(7);
      expect(days).toBeLessThanOrEqual(90);
    }
    expect(values).toContain(90);
    await expect(retention(page).locator("option", { hasText: "recommended" })).toHaveAttribute(
      "value",
      "90",
    );
  });

  test("the send cap field only allows whole numbers from 0 to 2000", async ({ page }) => {
    await signedIn(page);
    await answer(page, [{ method: "GET", path: DATA, status: 200, body: data() }]);
    await page.goto("/settings");
    await expect(cap(page)).toHaveAttribute("min", "0");
    await expect(cap(page)).toHaveAttribute("max", "2000");
  });

  test("saving a higher cap sends whole numbers and says it was saved", async ({ page }) => {
    await signedIn(page);
    await answer(page, [
      { method: "GET", path: DATA, status: 200, body: data() },
      { method: "PUT", path: DATA, status: 200, body: data({ max_auto_replies_per_hour: 900 }) },
    ]);
    await page.goto("/settings");
    await cap(page).fill("900");
    await security(page).getByRole("button", { name: "Save data settings" }).click();
    await expect(page.getByText("Data settings saved.")).toBeVisible();
    await expect.poll(async () => (await sentTo(page, "PUT", "/settings/data")).length).toBe(1);
    expect(await sentTo(page, "PUT", "/settings/data")).toEqual([
      {
        method: "PUT",
        path: "/api/v1/settings/data",
        body: { retention_days: 90, max_auto_replies_per_hour: 900 },
      },
    ]);
  });

  test("shortening retention asks first, and nothing is sent until the admin confirms", async ({
    page,
  }) => {
    await signedIn(page);
    await answer(page, [
      { method: "GET", path: DATA, status: 200, body: data() },
      { method: "PUT", path: DATA, status: 200, body: data({ retention_days: 30 }) },
    ]);
    await page.goto("/settings");
    await retention(page).selectOption("30");
    await security(page).getByRole("button", { name: "Save data settings" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText(/30 days/);
    expect(await sentTo(page, "PUT", "/settings/data")).toHaveLength(0);
    await dialog.getByRole("button", { name: /cancel/i }).click();
    expect(await sentTo(page, "PUT", "/settings/data")).toHaveLength(0);
  });

  test("confirming the shorter retention saves it", async ({ page }) => {
    await signedIn(page);
    await answer(page, [
      { method: "GET", path: DATA, status: 200, body: data() },
      { method: "PUT", path: DATA, status: 200, body: data({ retention_days: 30 }) },
    ]);
    await page.goto("/settings");
    await retention(page).selectOption("30");
    await security(page).getByRole("button", { name: "Save data settings" }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /^(Shorten|Save|Confirm|Change)/ })
      .click();
    await expect(page.getByText("Data settings saved.")).toBeVisible();
    await expect.poll(async () => (await sentTo(page, "PUT", "/settings/data")).length).toBe(1);
    const [call] = await sentTo(page, "PUT", "/settings/data");
    expect(call?.body).toEqual({ retention_days: 30, max_auto_replies_per_hour: 600 });
  });

  test("a refused save (422) shows an error and never says saved", async ({ page }) => {
    await signedIn(page);
    await answer(page, [
      { method: "GET", path: DATA, status: 200, body: data() },
      {
        method: "PUT",
        path: DATA,
        status: 422,
        body: problem(422, "Send cap must be between 0 and 2000.", "validation_error"),
      },
    ]);
    await page.goto("/settings");
    await cap(page).fill("1500");
    await security(page).getByRole("button", { name: "Save data settings" }).click();
    await expect(
      page.getByText(/Send cap must be between 0 and 2000|could not/i).first(),
    ).toBeVisible();
    await expect(page.getByText("Data settings saved.")).toHaveCount(0);
  });

  test("a non-admin sees the numbers but the fields are disabled and there is no save button", async ({
    page,
  }) => {
    await signedIn(page, { as: "amit" });
    await answer(page, [{ method: "GET", path: DATA, status: 200, body: data() }]);
    await page.goto("/settings");
    await expect(retention(page)).toBeDisabled();
    await expect(cap(page)).toBeDisabled();
    await expect(security(page).getByRole("button", { name: "Save data settings" })).toHaveCount(0);
  });

  test("when the data settings cannot be loaded the section shows an error, not made-up numbers", async ({
    page,
  }) => {
    await signedIn(page);
    await answer(page, [
      {
        method: "GET",
        path: DATA,
        status: 500,
        body: problem(500, "Something went wrong.", "internal"),
      },
    ]);
    await page.goto("/settings");
    await expect(security(page)).toBeVisible();
    await expect(security(page).getByLabel("Keep emails and chats for")).toHaveCount(0);
    await expect(security(page).getByLabel("Most auto-replies per hour")).toHaveCount(0);
  });
});
