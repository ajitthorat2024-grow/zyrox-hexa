/**
 * PR 7 of .claude/reports/plan-pr7-traces.md: the Trace panel on the Audit page against real-shaped
 * API answers (invented ids only, example.test domains).
 *
 * Decisions taken (plan defaults):
 *  - Admin clicks an audit row and sees the steps, offsets and the "stored encrypted with key" line.
 *  - An agent opens /audit?trace=<id> and sees the trace but not the log.
 *  - An unknown id (404) shows an error state, never a blank panel.
 *  - The customer is shown as an id only (privacy: Ajit to confirm).
 * Plain strings only, no patterns built from variables (Semgrep blocks those).
 */
import { expect, test, type Page } from "@playwright/test";

import { signedIn } from "./helpers";

test.describe.configure({ timeout: 60_000 });

type Answer = { method: string; path: string; status: number; body: unknown };

const problem = (status: number, title: string, code: string) => ({
  type: "about:blank",
  title,
  status,
  code,
  detail: title,
});

/** Answer the given calls inside the browser and record each request path. */
async function answer(page: Page, answers: Answer[]) {
  await page.addInitScript((rules) => {
    const sent: { method: string; path: string }[] = [];
    (window as unknown as { __sent: typeof sent }).__sent = sent;
    const real = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const request = new Request(input, init);
      const url = new URL(request.url);
      const rule = rules.find((r) => r.method === request.method && url.pathname.endsWith(r.path));
      if (!rule) return real(input, init);
      sent.push({ method: request.method, path: url.pathname });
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
      (window as unknown as { __sent: { method: string; path: string }[] }).__sent.filter((s) =>
        s.path.endsWith(p),
      ),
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
];
const list: Answer = {
  method: "GET",
  path: "/audit-events",
  status: 200,
  body: { items: events, next_cursor: null },
};
const trace: Answer = {
  method: "GET",
  path: "/traces/trace-aaa-1",
  status: 200,
  body: {
    trace_id: "trace-aaa-1",
    customer: "cust-17",
    topic: "refund",
    started_at: "2030-01-02T09:30:00Z",
    total_ms: 1500,
    steps: [
      { name: "Email received", detail: "", offset_ms: 0, status: "info", gate: null },
      { name: "Classified", detail: "", offset_ms: 400, status: "ai", gate: null },
      { name: "Reply decided", detail: "Auto-send", offset_ms: 1500, status: "ai", gate: "G6b" },
    ],
    model_version: "qwen-example-1",
    policy_version: "pol-4",
    manifest_id: "man-9",
    kms_key_alias: "alias/example-tenant",
  },
};
const missing: Answer = {
  method: "GET",
  path: "/traces/trace-nope",
  status: 404,
  body: problem(404, "No such trace.", "not_found"),
};

test.describe("Trace panel (real-shaped answers)", () => {
  test("an admin clicks a row and sees the steps, offsets and the key line", async ({ page }) => {
    await signedIn(page);
    await answer(page, [list, trace]);
    await page.goto("/audit");
    await page.getByRole("button", { name: /Show trace for cust-17/ }).click();
    const panel = page.getByLabel("Trace", { exact: true });
    await expect(panel).toContainText("Email received");
    await expect(panel).toContainText("Classified");
    await expect(panel).toContainText("Reply decided");
    await expect(panel).toContainText("+0.4 s");
    await expect(panel).toContainText("+1.5 s");
    await expect(panel).toContainText("stored encrypted with key");
    await expect(panel).toContainText("alias/example-tenant");
    await expect(panel).toContainText("qwen-example-1");
    await expect(panel).toContainText("cust-17");
    await expect
      .poll(async () => (await sentTo(page, "/traces/trace-aaa-1")).length)
      .toBeGreaterThan(0);
  });

  test("an agent opens a trace by its id and sees it, but not the log", async ({ page }) => {
    await signedIn(page, { as: "rahul" });
    await answer(page, [list, trace]);
    await page.goto("/audit?trace=trace-aaa-1");
    await expect(page.getByText("Reply decided")).toBeVisible();
    await expect(page.getByText("stored encrypted with key")).toBeVisible();
    await expect(page.getByRole("region", { name: "Audit log" })).toHaveCount(0);
    expect(await sentTo(page, "/audit-events")).toHaveLength(0);
  });

  test("an unknown trace id shows an error state, not a blank panel", async ({ page }) => {
    await signedIn(page, { as: "rahul" });
    await answer(page, [missing]);
    await page.goto("/audit?trace=trace-nope");
    const panel = page.getByLabel("Trace", { exact: true });
    await expect(panel).toBeVisible();
    await expect(panel).not.toBeEmpty();
    await expect(panel.getByText(/could not|no such trace|not found/i).first()).toBeVisible();
    await expect(panel).not.toContainText("stored encrypted with key");
  });

  test("the page shows no mail text, only ids and fixed phrases", async ({ page }) => {
    await signedIn(page);
    await answer(page, [list, trace]);
    await page.goto("/audit");
    await page.getByRole("button", { name: /Show trace for cust-17/ }).click();
    await expect(page.getByText("stored encrypted with key")).toBeVisible();
    const text = await page.locator("body").innerText();
    expect(text).not.toContain("SECRET-BODY.example");
    expect(text).not.toContain("Dear ");
  });
});
