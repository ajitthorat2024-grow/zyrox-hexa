/**
 * PR 3a of .claude/reports/plan-pr3-users-admin.md: Settings > Team (invite, change role, remove)
 * against real-shaped API answers (invented values only, example.test domains).
 *
 * Decisions taken (plan, lead decisions):
 *  - Invite modal button says "Create invite link" (not "Send invite"). After success the modal
 *    stays open and shows the link once in a read-only field with a "Copy link" button, the text
 *    "Share this link with them. It works once and expires in 7 days. We did not send an email."
 *    and a "Done" button. It never auto-closes.
 *  - No "Invite sent" toast (it was untrue: no email is sent, and it put the address in a toast).
 *  - Problem codes get friendly messages: last_admin "There must always be one admin.",
 *    email_taken "That address cannot be invited.".
 *  - Role change goes through the confirm dialog ("Change role"); remove through "Remove".
 * The test uses plain strings only, no patterns built from variables (Semgrep blocks those).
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

/** Make the browser's fetch answer the given calls itself, and record request bodies. */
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
      if (rule.status === 204) return new Response(null, { status: 204 });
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

const LINK = "https://app.example.test/accept-invite?token=abc123-invented-token";
const people = [
  { id: "u1", name: "Neha Sharma", email: "neha@acme-retail.example", role: "admin" },
  { id: "u2", name: "Rahul Verma", email: "rahul@acme-retail.example", role: "agent" },
];
const list = {
  method: "GET",
  path: "/users",
  status: 200,
  body: { items: people, next_cursor: null },
};
const invited = {
  id: "u9",
  name: "Isha Invented",
  email: "isha@acme-retail.example",
  role: "reviewer",
};
const inviteOk: Answer = {
  method: "POST",
  path: "/users/invite",
  status: 201,
  body: { user: invited, invite_link: LINK, expires_at: "2030-01-08T00:00:00Z" },
};

const team = (page: Page) => page.locator("[aria-labelledby='h-team']");
const dialog = (page: Page) => page.getByRole("dialog");

async function fillInvite(page: Page) {
  await team(page).getByRole("button", { name: "Invite person" }).click();
  await dialog(page).getByLabel("Name").fill("Isha Invented");
  await dialog(page).getByLabel("Work email").fill("isha@acme-retail.example");
  await dialog(page).getByLabel("Role").selectOption("reviewer");
}

test.describe("Settings team: invite", () => {
  test("the button says Create invite link, not Send invite", async ({ page }) => {
    await signedIn(page);
    await answer(page, [list]);
    await page.goto("/settings");
    await team(page).getByRole("button", { name: "Invite person" }).click();
    await expect(dialog(page).getByRole("button", { name: "Create invite link" })).toBeVisible();
    await expect(dialog(page).getByRole("button", { name: "Send invite" })).toHaveCount(0);
  });

  test("creating an invite sends name, email and role, then shows the link once", async ({
    page,
  }) => {
    await signedIn(page);
    await answer(page, [list, inviteOk]);
    await page.goto("/settings");
    await fillInvite(page);
    await dialog(page).getByRole("button", { name: "Create invite link" }).click();
    await expect.poll(async () => (await sentTo(page, "POST", "/users/invite")).length).toBe(1);
    expect(await sentTo(page, "POST", "/users/invite")).toEqual([
      {
        method: "POST",
        path: "/api/v1/users/invite",
        body: { name: "Isha Invented", email: "isha@acme-retail.example", role: "reviewer" },
      },
    ]);
    // The modal stays open and shows the link, read-only, with the explanation.
    await expect(dialog(page)).toBeVisible();
    const field = dialog(page).getByRole("textbox", { name: "Invite link" });
    await expect(field).toHaveValue(LINK);
    await expect(field).toHaveAttribute("readonly", "");
    await expect(dialog(page)).toContainText(
      "Share this link with them. It works once and expires in 7 days. We did not send an email.",
    );
    await expect(dialog(page).getByRole("button", { name: "Copy link" })).toBeVisible();
    await expect(dialog(page).getByRole("button", { name: "Done" })).toBeVisible();
    // Never auto-closes.
    await page.waitForTimeout(1500);
    await expect(dialog(page)).toBeVisible();
  });

  test("there is no false 'Invite sent' toast, and the address is not put in a toast", async ({
    page,
  }) => {
    await signedIn(page);
    await answer(page, [list, inviteOk]);
    await page.goto("/settings");
    await fillInvite(page);
    await dialog(page).getByRole("button", { name: "Create invite link" }).click();
    await expect(dialog(page).getByRole("textbox", { name: "Invite link" })).toBeVisible();
    await expect(page.getByText("Invite sent")).toHaveCount(0);
    await expect(
      page.getByRole("status").filter({ hasText: "isha@acme-retail.example" }),
    ).toHaveCount(0);
  });

  test("Copy link puts the link on the clipboard", async ({ page, context }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await signedIn(page);
    await answer(page, [list, inviteOk]);
    await page.goto("/settings");
    await fillInvite(page);
    await dialog(page).getByRole("button", { name: "Create invite link" }).click();
    await dialog(page).getByRole("button", { name: "Copy link" }).click();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(LINK);
  });

  test("Done closes the modal and the link is not shown again", async ({ page }) => {
    await signedIn(page);
    await answer(page, [list, inviteOk]);
    await page.goto("/settings");
    await fillInvite(page);
    await dialog(page).getByRole("button", { name: "Create invite link" }).click();
    await dialog(page).getByRole("button", { name: "Done" }).click();
    await expect(dialog(page)).toHaveCount(0);
    await expect(page.getByText(LINK)).toHaveCount(0);
    await team(page).getByRole("button", { name: "Invite person" }).click();
    await expect(dialog(page).getByRole("textbox", { name: "Invite link" })).toHaveCount(0);
    await expect(dialog(page).getByLabel("Name")).toHaveValue("");
    await expect(page.getByText(LINK)).toHaveCount(0);
  });

  test("an address that cannot be invited (409 email_taken) shows a friendly message", async ({
    page,
  }) => {
    await signedIn(page);
    await answer(page, [
      list,
      {
        method: "POST",
        path: "/users/invite",
        status: 409,
        body: problem(409, "Conflict", "email_taken"),
      },
    ]);
    await page.goto("/settings");
    await fillInvite(page);
    await dialog(page).getByRole("button", { name: "Create invite link" }).click();
    await expect(page.getByText("That address cannot be invited.").first()).toBeVisible();
    await expect(dialog(page).getByRole("textbox", { name: "Invite link" })).toHaveCount(0);
    await expect(page.getByText("Invite sent")).toHaveCount(0);
  });

  test("a non-admin sees no Invite or Remove controls", async ({ page }) => {
    await signedIn(page, { as: "amit" });
    await answer(page, [list]);
    await page.goto("/settings");
    await expect(team(page)).toContainText("Rahul Verma");
    await expect(team(page).getByRole("button", { name: "Invite person" })).toHaveCount(0);
    await expect(team(page).getByRole("button", { name: "Remove Rahul Verma" })).toHaveCount(0);
  });
});

test.describe("Settings team: change role and remove", () => {
  test("changing a role asks first, then sends only the role", async ({ page }) => {
    await signedIn(page);
    await answer(page, [
      list,
      {
        method: "PATCH",
        path: "/users/u2",
        status: 200,
        body: { ...people[1], role: "supervisor" },
      },
    ]);
    await page.goto("/settings");
    await team(page).getByLabel("Role of Rahul Verma").selectOption("supervisor");
    await expect(dialog(page)).toContainText("Make Rahul Verma Supervisor?");
    expect(await sentTo(page, "PATCH", "/users/u2")).toHaveLength(0);
    await dialog(page).getByRole("button", { name: "Change role" }).click();
    await expect.poll(async () => (await sentTo(page, "PATCH", "/users/u2")).length).toBe(1);
    expect(await sentTo(page, "PATCH", "/users/u2")).toEqual([
      { method: "PATCH", path: "/api/v1/users/u2", body: { role: "supervisor" } },
    ]);
  });

  test("demoting the only admin shows 'There must always be one admin.'", async ({ page }) => {
    await signedIn(page);
    await answer(page, [
      {
        ...list,
        body: {
          items: [people[0], { ...people[1], role: "admin" }],
          next_cursor: null,
        },
      },
      {
        method: "PATCH",
        path: "/users/u2",
        status: 409,
        body: problem(409, "Conflict", "last_admin"),
      },
    ]);
    await page.goto("/settings");
    await team(page).getByLabel("Role of Rahul Verma").selectOption("agent");
    await dialog(page).getByRole("button", { name: "Change role" }).click();
    await expect(page.getByText("There must always be one admin.").first()).toBeVisible();
    await expect(page.getByText("Role changed.")).toHaveCount(0);
  });

  test("removing a person asks first, then calls DELETE", async ({ page }) => {
    await signedIn(page);
    await answer(page, [list, { method: "DELETE", path: "/users/u2", status: 204, body: null }]);
    await page.goto("/settings");
    await team(page).getByRole("button", { name: "Remove Rahul Verma" }).click();
    await expect(dialog(page)).toContainText("Remove Rahul Verma?");
    expect(await sentTo(page, "DELETE", "/users/u2")).toHaveLength(0);
    await dialog(page).getByRole("button", { name: "Remove", exact: true }).click();
    await expect.poll(async () => (await sentTo(page, "DELETE", "/users/u2")).length).toBe(1);
    await expect(page.getByText("Removed from the team.").first()).toBeVisible();
  });

  test("removing the only admin shows the friendly message and no success", async ({ page }) => {
    await signedIn(page);
    await answer(page, [
      list,
      {
        method: "DELETE",
        path: "/users/u2",
        status: 409,
        body: problem(409, "Conflict", "last_admin"),
      },
    ]);
    await page.goto("/settings");
    await team(page).getByRole("button", { name: "Remove Rahul Verma" }).click();
    await dialog(page).getByRole("button", { name: "Remove", exact: true }).click();
    await expect(page.getByText("There must always be one admin.").first()).toBeVisible();
    await expect(page.getByText("Removed from the team.")).toHaveCount(0);
  });

  test("an admin has no role selector or Remove button on their own row", async ({ page }) => {
    await signedIn(page);
    await answer(page, [list]);
    await page.goto("/settings");
    await expect(team(page).getByLabel("Role of Neha Sharma")).toHaveCount(0);
    await expect(team(page).getByRole("button", { name: "Remove Neha Sharma" })).toHaveCount(0);
  });
});
