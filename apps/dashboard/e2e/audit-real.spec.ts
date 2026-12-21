/**
 * PR 6 of .claude/reports/plan-pr6-audit.md: Audit log list and Export CSV against real-shaped API
 * answers (invented ids only, example.test domains).
 *
 * Decisions taken (plan defaults):
 *  - The export sends BOTH `from` and `to` (the API requires them; at most 31 days).
 *  - Export CSV is shown to admin and supervisor, hidden for an agent.
 *  - A 422 from the export (range_too_long or too_many_rows) shows its message in the error toast.
 *  - Rows show ids and phrases only: "Auto-replied", "Approved by a person", "Blocked".
 * Plain strings only, no patterns built from variables (Semgrep blocks those).
 */
import { expect, test, type Page } from "@playwright/test";

import { signedIn } from "./helpers";

test.describe.configure({ timeout: 60_000 });

type Answer = { method: string; path: string; status: number; body: unknown; text?: string };

const problem = (status: number, title: string, code: string) => ({
  type: "about:blank",
  title,
  status,
  code,
  detail: title,
});

/** Answer the given calls inside the browser and record each request URL. */
async function answer(page: Page, answers: Answer[]) {
  await page.addInitScript((rules) => {
    const sent: { method: string; path: string; query: Record<string, string> }[] = [];
    (window as unknown as { __sent: typeof sent }).__sent = sent;
    const real = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const request = new Request(input, init);
      const url = new URL(request.url);
      const rule = rules.find((r) => r.method === request.method && url.pathname.endsWith(r.path));
      if (!rule) return real(input, init);
      sent.push({
        method: request.method,
        path: url.pathname,
        query: Object.fromEntries(url.searchParams.entries()),
      });
      if (rule.text !== undefined) {
        return new Response(rule.text, { status: 200, headers: { "content-type": "text/csv" } });
      }
      const ok = rule.status < 400;
      return new Response(JSON.stringify(rule.body), {
        status: rule.status,
        headers: { "content-type": ok ? "application/json" : "application/problem+json" },
      });
    };
  }, answers);
}

const sentTo = (page: Page, path: string) =>
  page.evaluate(
    (p) =>
      (
        window as unknown as {
          __sent: { method: string; path: string; query: Record<string, string> }[];
        }
      ).__sent.filter((s) => s.path.endsWith(p)),
    path,
  );

const events = [
  {
    id: "101",
    at: "2030-01-02T09:30:00Z",
    channel: "email",
    customer: "cust-17",
    topic: "refund",
    result: "auto_replied",
    result_text: "Auto-replied",
    trace_id: "trace-aaa-1",
  },
  {
    id: "100",
    at: "2030-01-02T08:00:00Z",
    channel: "chat",
    customer: "cust-18",
    topic: "billing",
    result: "blocked",
    result_text: "Blocked",
    trace_id: "trace-bbb-2",
  },
];
const list: Answer = {
  method: "GET",
  path: "/audit-events",
  status: 200,
  body: { items: events, next_cursor: null },
};
const exportOk: Answer = {
  method: "GET",
  path: "/audit-events/export.csv",
  status: 200,
  body: null,
  text: "event_id,time_utc\n101,2030-01-02T09:30:00Z\n",
};
const exportTooLong: Answer = {
  method: "GET",
  path: "/audit-events/export.csv",
  status: 422,
  body: problem(422, "Choose 31 days or fewer.", "range_too_long"),
};

test.describe("Audit log: list", () => {
  test("rows show the real answer with ids and phrases only", async ({ page }) => {
    await signedIn(page);
    await answer(page, [list]);
    await page.goto("/audit");
    const log = page.getByRole("region", { name: "Audit log" });
    await expect(log).toContainText("cust-17");
    await expect(log).toContainText("cust-18");
    await expect(log).toContainText("Auto-replied");
    await expect(log).toContainText("Blocked");
    await expect(log).not.toContainText("Approved by Neha");
    await expect.poll(async () => (await sentTo(page, "/audit-events")).length).toBeGreaterThan(0);
  });

  test("changing the Result filter asks the API for that result", async ({ page }) => {
    await signedIn(page);
    await answer(page, [list]);
    await page.goto("/audit");
    await page.getByLabel("Result").selectOption("blocked");
    await expect
      .poll(async () =>
        (await sentTo(page, "/audit-events")).some((c) => c.query.result === "blocked"),
      )
      .toBe(true);
  });
});

test.describe("Audit log: Export CSV", () => {
  for (const [name, who] of [
    ["admin", "neha"],
    ["supervisor", "amit"],
  ] as const) {
    test(`${name} downloads a CSV and the request carries both dates`, async ({ page }) => {
      await signedIn(page, { as: who });
      await answer(page, [list, exportOk]);
      await page.goto("/audit");
      const download = page.waitForEvent("download");
      await page.getByRole("button", { name: "Export CSV" }).click();
      const file = await download;
      expect(file.suggestedFilename().endsWith(".csv")).toBe(true);
      await expect
        .poll(async () => (await sentTo(page, "/audit-events/export.csv")).length)
        .toBe(1);
      const calls = await sentTo(page, "/audit-events/export.csv");
      expect(calls[0]!.query.from).toMatch(/^\d{4}-\d{2}-\d{2}$/);
      expect(calls[0]!.query.to).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    });
  }

  test("an agent cannot see the Export CSV button or the log", async ({ page }) => {
    await signedIn(page, { as: "rahul" });
    await answer(page, [list]);
    await page.goto("/audit");
    await expect(page.getByRole("button", { name: "Export CSV" })).toHaveCount(0);
    await expect(page.getByText("Only admins and supervisors can see the audit log")).toBeVisible();
    expect(await sentTo(page, "/audit-events")).toHaveLength(0);
  });

  test("a range that is too long shows the message in a toast and downloads nothing", async ({
    page,
  }) => {
    await signedIn(page);
    await answer(page, [list, exportTooLong]);
    await page.goto("/audit");
    await page.getByLabel("Date").selectOption("30d");
    let downloaded = false;
    page.on("download", () => {
      downloaded = true;
    });
    await page.getByRole("button", { name: "Export CSV" }).click();
    await expect(page.getByText("Choose 31 days or fewer.").first()).toBeVisible();
    expect(downloaded).toBe(false);
  });

  test("Last 30 days is sent as a range of at most 31 days", async ({ page }) => {
    await signedIn(page);
    await answer(page, [list, exportOk]);
    await page.goto("/audit");
    await page.getByLabel("Date").selectOption("30d");
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export CSV" }).click();
    await download;
    await expect
      .poll(async () => (await sentTo(page, "/audit-events/export.csv")).length)
      .toBeGreaterThan(0);
    const calls = await sentTo(page, "/audit-events/export.csv");
    const last = calls[calls.length - 1]!;
    const days =
      (Date.parse(last.query.to!) - Date.parse(last.query.from!)) / (24 * 60 * 60 * 1000) + 1;
    expect(days).toBeLessThanOrEqual(31);
    expect(days).toBeGreaterThanOrEqual(30);
  });

  test("a row still opens its trace panel", async ({ page }) => {
    await signedIn(page);
    await answer(page, [list]);
    await page.goto("/audit");
    await page.getByRole("button", { name: /Show trace for cust-18/ }).click();
    await expect(page).toHaveURL(/trace=trace-bbb-2/);
  });
});
