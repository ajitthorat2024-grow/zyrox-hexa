import { spawnSync } from "node:child_process";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { PASSWORD, codeFor, emailFor, secretFor } from "./authenticator";

/** What the database holds for the test tenant's labels, read straight from Postgres. */
function savedCorrections(): string[] {
  const root = path.resolve(import.meta.dirname, "../../..");
  const run = spawnSync("uv", ["run", "python", "-m", "scripts.e2e_rows"], {
    cwd: root,
    encoding: "utf-8",
  });
  if (run.status !== 0) throw new Error("Could not read the labels: " + run.stderr);
  return run.stdout.trim().split(/\r?\n/);
}

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Work email").fill(emailFor("inbox"));
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByLabel("6-digit code").fill(codeFor(secretFor("inbox")));
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Inbox");
}

test("mail sent through the real pipeline shows in Inbox and Spam, and release moves it", async ({
  page,
}) => {
  await signIn(page);

  // The customer mail passed the filters; the auto-reply did not.
  await page.goto("/inbox");
  const row = page.getByRole("button", { name: /Re: Where is my refund\?/ });
  await expect(row).toBeVisible();
  await expect(page.getByText("Out of office")).toHaveCount(0);
  await row.click();
  await expect(page.getByText("no refund")).toBeVisible();
  await expect(page.getByText("We have started your refund")).toHaveCount(0); // old mail cut off
  await expect(page.getByText("Refunds · REFUND_STATUS")).toBeVisible();
  await expect(page.getByText("Matched a known phrase")).toBeVisible();
  await expect(page.getByText("Not read by the AI yet")).toHaveCount(0);

  // Redact PII hides addresses on screen and comes back off (same sign-in: a code works once).
  // The sender shows by name; the address is in its tooltip, and masked when redacting.
  const sender = page.getByTestId("sender");
  await expect(sender).toHaveText("Asha Rao");
  await expect(sender).toHaveAttribute("title", "asha@example.test");
  await page.getByRole("switch", { name: "Redact PII" }).click();
  await expect(sender).toHaveAttribute("title", "a•••@e•••.test");
  await page.getByRole("switch", { name: "Redact PII" }).click();
  await expect(sender).toHaveAttribute("title", "asha@example.test");
  await expect(page.getByText("Needs approval")).toBeVisible();
  await expect(page.getByRole("link", { name: /Needs approval/ })).not.toContainText("14");
  await expect(page.getByText("Most are already answered")).toHaveCount(0);

  // A person corrects the topic: it is saved on the server and shown, with the reason required.
  await expect(page.getByText("Checked by a person")).toHaveCount(0);
  // Both label buttons sit at the top of the panel, next to the subject and above the body.
  const actions = page.getByTestId("label-actions");
  await expect(actions.getByRole("button", { name: "Change topic" })).toBeVisible();
  await expect(actions.getByRole("button", { name: "Topic is correct" })).toBeVisible();
  const actionsBox = await actions.boundingBox();
  const bodyBox = await page.getByText("no refund").first().boundingBox();
  expect(actionsBox && bodyBox && actionsBox.y < bodyBox.y).toBe(true);
  await page.getByRole("button", { name: "Change topic" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Topic").selectOption("Billing");
  await dialog.getByLabel(/Why is it wrong/).fill("It is about a charge");
  await dialog.getByRole("button", { name: "Save correction" }).click();
  await expect(page.getByText("Checked by a person")).toBeVisible();
  await expect(page.getByText("Billing · REFUND_STATUS")).toBeVisible();
  await page.reload();
  await expect(page.getByText("Checked by a person")).toBeVisible();
  // The label is really in the corrections table of this tenant (not only shown on screen).
  const saved = savedCorrections();
  expect(saved[0]).toBe("corrections=1");
  expect(saved[1]).toMatch(/^topic:.+->Billing$/);

  await page.goto("/spam");
  await expect(page.getByText("Out of office")).toBeVisible();
  await page.getByRole("button", { name: "Not spam, release" }).click();
  await expect(page.getByText("Out of office")).toHaveCount(0);

  await page.goto("/inbox");
  await expect(page.getByRole("button", { name: /Out of office/ })).toBeVisible();
});
