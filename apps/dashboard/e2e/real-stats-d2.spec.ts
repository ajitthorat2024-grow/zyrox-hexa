/**
 * PR D2 of .claude/reports/real-stubs-cheap-plan.md: the Overview on numbers shaped like the REAL
 * /stats answers (invented values). The answers are injected in the page, so these checks do not
 * depend on the mock seed; the real API tests are in tests/integration/test_stats_api.py.
 *
 * What the Overview must do:
 *  - tiles show the numbers from /stats/overview, the hourly chart draws 24 bars from
 *    /stats/hourly, outcomes show the three counts, and nothing says "Not built yet".
 *  - "Answered by AI" is 0 until replies are sent: the tile says "no replies sent yet" (plan
 *    decision), not a bare 0%.
 *  - A brand new tenant (nothing received) still gets "Connect a mailbox to get started".
 * Existing specs are not changed.
 */
import { expect, test, type Page } from "@playwright/test";

import { signedIn } from "./helpers";

test.describe.configure({ timeout: 60_000 });

type Answers = {
  overview: Record<string, number>;
  outcomes: Record<string, number>;
  hours: { hour: number; messages: number }[];
};

const HOURS = Array.from({ length: 24 }, (_, hour) => ({
  hour,
  messages: hour === 0 ? 4 : hour === 9 ? 17 : hour === 23 ? 2 : 0,
}));

const REAL: Answers = {
  overview: {
    emails_received: 23,
    emails_delta_pct: 15.0,
    chats_answered: 0,
    chat_first_words_ms_avg: 0,
    ai_answered_pct: 0,
    waiting_for_approval: 5,
  },
  outcomes: { ai_answered: 0, sent_to_person: 7, blocked: 9 },
  hours: HOURS,
};

async function realStats(page: Page, answers: Answers) {
  await page.addInitScript((a) => {
    const real = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const request = new Request(input, init);
      const { pathname } = new URL(request.url);
      const json = (body: unknown) =>
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      if (request.method === "GET") {
        if (pathname.endsWith("/stats/overview")) {
          const asked = ((window as unknown as { __asked?: string[] }).__asked ??= []);
          asked.push(new URL(request.url).searchParams.get("range") ?? "");
          return json(a.overview);
        }
        if (pathname.endsWith("/stats/outcomes")) return json(a.outcomes);
        if (pathname.endsWith("/stats/hourly")) return json({ hours: a.hours });
      }
      return real(input, init);
    };
  }, answers);
}

function watchFailures(page: Page) {
  const failed: string[] = [];
  page.on("response", (r) => {
    if (r.status() >= 400) failed.push(`${r.status()} ${new URL(r.url()).pathname}`);
  });
  return failed;
}

test.describe("Overview on real-shaped stats", () => {
  test("the tiles show the real numbers and nothing is marked not built", async ({ page }) => {
    await signedIn(page, { as: "neha" });
    await realStats(page, REAL);
    const failed = watchFailures(page);
    await page.goto("/");
    const received = page.locator("section, div, article").filter({ hasText: "Emails received" });
    await expect(received.first()).toContainText("23");
    await expect(page.getByText("+15% vs yesterday")).toBeVisible();
    await expect(page.getByText("Waiting for you").first()).toBeVisible();
    await expect(page.getByRole("link", { name: /Open approval queue/ })).toBeVisible();
    await expect(page.getByText("Not built yet")).toHaveCount(0);
    await expect(page.getByText("We could not load this")).toHaveCount(0);
    expect(failed).toEqual([]);
  });

  test("answered by AI says no replies have been sent yet while the number is 0", async ({
    page,
  }) => {
    await signedIn(page, { as: "neha" });
    await realStats(page, REAL);
    await page.goto("/");
    await expect(page.getByText(/no replies sent yet/i).first()).toBeVisible();
  });

  test("the hourly chart draws all 24 hours", async ({ page }) => {
    await signedIn(page, { as: "neha" });
    await realStats(page, REAL);
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Messages handled by hour" })).toBeVisible();
    const bars = page.getByRole("button", { name: /^\d\d:00, \d+ messages$/ });
    await expect(bars).toHaveCount(24);
    await expect(page.getByRole("button", { name: "09:00, 17 messages" })).toBeVisible();
    await expect(page.getByRole("button", { name: "00:00, 4 messages" })).toBeVisible();
    await expect(page.getByRole("button", { name: "23:00, 2 messages" })).toBeVisible();
    await expect(page.getByText(/peak 09:00/)).toBeVisible();
  });

  test("the outcomes show the three counts", async ({ page }) => {
    await signedIn(page, { as: "neha" });
    await realStats(page, REAL);
    await page.goto("/");
    const card = page
      .locator("section, div")
      .filter({ has: page.getByRole("heading", { name: "What happened to them" }) })
      .last();
    await expect(card).toContainText("Sent to a person");
    await expect(card).toContainText("7");
    await expect(card).toContainText("Spam and auto-mail blocked");
    await expect(card).toContainText("9");
  });

  test("switching to 7 days asks for the 7d numbers and keeps the page working", async ({
    page,
  }) => {
    await signedIn(page, { as: "neha" });
    await realStats(page, REAL);
    await page.goto("/");
    await page.getByRole("button", { name: "7 days", exact: true }).click();
    await expect
      .poll(() => page.evaluate(() => (window as unknown as { __asked?: string[] }).__asked ?? []))
      .toContain("7d");
    await expect(page.getByText("Not built yet")).toHaveCount(0);
  });

  test("a tenant with nothing received still sees the connect-a-mailbox start", async ({
    page,
  }) => {
    await signedIn(page, { as: "neha" });
    await realStats(page, {
      overview: {
        emails_received: 0,
        emails_delta_pct: 0,
        chats_answered: 0,
        chat_first_words_ms_avg: 0,
        ai_answered_pct: 0,
        waiting_for_approval: 0,
      },
      outcomes: { ai_answered: 0, sent_to_person: 0, blocked: 0 },
      hours: HOURS.map((h) => ({ ...h, messages: 0 })),
    });
    await page.goto("/");
    await expect(page.getByText("Connect a mailbox to get started")).toBeVisible();
  });
});
