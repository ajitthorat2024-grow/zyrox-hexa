/**
 * Sample-data rules for the MSW mock (src/mocks/seed.ts and handlers.ts). ADR-0012, ADR-0019.
 *
 * MOCK-DATA CONTRACT
 *  (a) Inbox: nothing is ever sent, so no mock message that has a draft panel (e1, e2, e4) may show
 *      the status "Auto-replied". The row shows "Needs approval" (a draft waiting for a person) or
 *      "Sent to a person" (e4's draft state is "person"). Neither the row nor the detail may say
 *      "Auto-replied" for these three.
 *  (b) Every email address or host name in the mock seed and handlers uses a reserved domain:
 *      example.com, example.org, anything under .example, .test or .invalid (for instance
 *      mail.example.test). The only other domain allowed is the sample tenant's own staff domain
 *      acme-retail.example (the sign-in identities every spec uses). No bank, shop or brand look-alike
 *      names (no hdfc, no "verify" domains). The spam sender local part stays "win-prize@" (flows
 *      and spam specs find the row by it). The Spam screen subject "Congratulations! You won an
 *      iPhone 17" stays.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { expect, test, type Page } from "@playwright/test";

import { region, signedIn } from "./helpers";

const read = (name: string) =>
  readFileSync(fileURLToPath(new URL(`../src/mocks/${name}`, import.meta.url)), "utf-8");

const RESERVED = [/(^|\.)example$/, /(^|\.)test$/, /(^|\.)invalid$/, /^example\.(com|org|net)$/];
// Slow under load (about 26 s of a 30 s default): give each test 60 s.
test.describe.configure({ timeout: 60_000 });

const STAFF_DOMAIN = "acme-retail.example";

function isReserved(domain: string): boolean {
  const d = domain.toLowerCase().replace(/\.$/, "");
  return d === STAFF_DOMAIN || RESERVED.some((re) => re.test(d));
}

/** Email domains and URL hosts found in a source text. */
function domainsIn(text: string): string[] {
  const found: string[] = [];
  for (const m of text.matchAll(/[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)/g)) {
    found.push(m[1]!);
  }
  for (const m of text.matchAll(/https?:\/\/([A-Za-z0-9.-]+)/g)) found.push(m[1]!);
  return found;
}

test.describe("mock seed uses only reserved domains", () => {
  for (const file of ["seed.ts", "handlers.ts"]) {
    test(`${file}: every email address and host name is reserved`, () => {
      const bad = [
        ...new Set(domainsIn(read(file)).filter((d) => d !== "localhost" && !isReserved(d))),
      ];
      expect(bad, "domains outside the reserved set").toEqual([]);
    });
  }

  test("seed.ts: no bank or brand look-alike in any address", () => {
    const text = read("seed.ts");
    const addresses = [...text.matchAll(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]+/g)].map(
      (m) => m[0],
    );
    expect(addresses.length).toBeGreaterThan(5);
    for (const a of addresses) expect(a, a).not.toMatch(/hdfc|icici|sbi|paytm|verify|bank/i);
  });

  test("the helper itself spots the known bad domains", () => {
    for (const d of [
      "luckydraw.biz",
      "hdfc-verify.co",
      "shopdeals.in",
      "spam.biz",
      "shettytraders.in",
    ]) {
      expect(isReserved(d), d).toBe(false);
    }
    for (const d of ["mail.example.test", "example.com", "x.invalid", "acme-retail.example"]) {
      expect(isReserved(d), d).toBe(true);
    }
  });

  test("the screens show only reserved domains: Spam, Audit, Inbox, Approvals", async ({
    page,
  }) => {
    await signedIn(page);
    const seen = new Set<string>();
    for (const path of ["/spam", "/audit", "/inbox", "/approvals", "/"]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await page.waitForTimeout(400);
      const text = await page.locator("body").innerText();
      for (const m of text.matchAll(/[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)/g)) {
        seen.add(m[1]!);
      }
    }
    expect([...seen].filter((d) => !isReserved(d))).toEqual([]);
  });

  test("the Spam screen still lists the win-prize sender and its subject", async ({ page }) => {
    await signedIn(page);
    await page.goto("/spam");
    await expect(page.getByText(/^win-prize@/)).toBeVisible();
    await expect(page.getByText("Congratulations! You won an iPhone 17")).toBeVisible();
  });
});

test.describe("inbox rows with a draft never say Auto-replied", () => {
  const row = (page: Page, name: RegExp) => region(page, "Emails").getByRole("button", { name });

  async function openInbox(page: Page) {
    await signedIn(page);
    await page.goto("/inbox");
    await expect(region(page, "Emails")).toBeVisible();
  }

  for (const [id, name] of [
    ["e1", /Rahul Mehta/],
    ["e2", /Priya Iyer/],
    ["e4", /Gopal Shetty/],
  ] as const) {
    test(`${id}: the row says Needs approval or Sent to a person, never Auto-replied`, async ({
      page,
    }) => {
      await openInbox(page);
      const r = row(page, name);
      await expect(r).toBeVisible();
      await expect(r).toContainText(/Needs approval|Sent to a person/);
      await expect(r).not.toContainText("Auto-replied");
    });

    test(`${id}: the detail does not claim a reply was sent or auto-replied`, async ({ page }) => {
      await signedIn(page);
      await page.goto(`/inbox?msg=${id}`);
      await expect(region(page, "Draft reply")).toBeVisible();
      // The list beside the detail still has auto-replied rows (e6 and others), so check the detail.
      const text = await region(page, "Selected email").innerText();
      expect(text).not.toContain("Auto-replied");
    });
  }

  test("e1 and e2 have a draft waiting, so they read Needs approval", async ({ page }) => {
    await openInbox(page);
    await expect(row(page, /Rahul Mehta/)).toContainText(/Needs approval/);
    await expect(row(page, /Priya Iyer/)).toContainText(/Needs approval/);
  });

  test("e4 (a person checks it) reads Sent to a person", async ({ page }) => {
    await openInbox(page);
    await expect(row(page, /Gopal Shetty/)).toContainText("Sent to a person");
  });
});
