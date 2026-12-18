/**
 * PR-A of .claude/reports/realmode-bugs-plan.md, on MSW mock data (invented values only).
 *
 * Mock contract the coder must add (src/mocks/handlers.ts, localStorage "zyrox_mock_scenario"):
 *  - "raw-order-id": GET /messages/e1 answers with classification.entities
 *    [{ type: "order", value: "ZR-2026-001678" }] and the subject and body mention that id.
 *  - "kill-switch-error": every GET /settings/kill-switch answers 501 (a Problem).
 *  - "kill-switch-flaky": the first GET /settings/kill-switch answers 501, later ones succeed.
 *  - "review-list-error": GET /review-items answers 501 while /review-items/count answers 0.
 *  - "evals-newest-no-split": GET /ai-health/evals as usual, but runs[0] has held_out, synthetic
 *    and human all { correct: 0, total: 0 } (older runs unchanged).
 *  - "evals-no-split": every run has those three splits at 0 / 0 (the chart still has points
 *    from the other numbers, or from the versions).
 * The existing "slow" scenario (3 s delay on every call) is used for the loading state.
 */
import { expect, test, type Page } from "@playwright/test";

import { evalRuns } from "../src/mocks/seed";
import { region, signedIn } from "./helpers";

const RAW_ID = "ZR-2026-001678";
const MASKED_ID = "ZR-\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u202278";

async function start(page: Page, url: string, scenario?: string, redact?: "0" | "1") {
  await signedIn(page);
  await page.addInitScript(
    ([name, flag]) => {
      if (name) localStorage.setItem("zyrox_mock_scenario", name);
      if (flag) localStorage.setItem("zyrox.redact", flag);
    },
    [scenario ?? "", redact ?? ""] as const,
  );
  await page.goto(url);
}

test.describe("Inbox detail with Redact PII", () => {
  test("no raw order id appears anywhere in the detail pane, including 'Found in email'", async ({
    page,
  }) => {
    await start(page, "/inbox?msg=e1", "raw-order-id", "1");
    await expect(page.getByText("Found in email")).toBeVisible();
    const found = page
      .locator("dt", { hasText: "Found in email" })
      .locator("xpath=following-sibling::dd[1]");
    await expect(found).toContainText(MASKED_ID);
    await expect(found).not.toContainText(RAW_ID);

    const html = await page.evaluate(() => {
      const pane = document.querySelector("main") ?? document.body;
      const attrs: string[] = [];
      for (const el of pane.querySelectorAll("*")) {
        for (const name of ["title", "aria-label", "alt", "placeholder"]) {
          const value = el.getAttribute(name);
          if (value) attrs.push(value);
        }
      }
      return { text: (pane as HTMLElement).innerText, attrs: attrs.join("\n") };
    });
    expect(html.text).not.toContain(RAW_ID);
    expect(html.attrs).not.toContain(RAW_ID);
  });

  test("with Redact PII off the raw id is shown", async ({ page }) => {
    await start(page, "/inbox?msg=e1", "raw-order-id", "0");
    const found = page
      .locator("dt", { hasText: "Found in email" })
      .locator("xpath=following-sibling::dd[1]");
    await expect(found).toContainText(RAW_ID);
  });
});

test.describe("Settings kill switch", () => {
  const toggle = (page: Page) => page.getByRole("switch", { name: "Pause all auto-replies" });
  const section = (page: Page) => page.locator("section[aria-labelledby='h-kill']");

  test("when the state cannot load: error with Retry, toggle disabled and unchecked, no OFF/Paused claim", async ({
    page,
  }) => {
    await start(page, "/settings", "kill-switch-error");
    await expect(section(page).getByText("We could not load this setting")).toBeVisible();
    await expect(section(page).getByRole("button", { name: "Retry" })).toBeVisible();
    await expect(toggle(page)).toBeDisabled();
    await expect(toggle(page)).not.toBeChecked();
    await expect(section(page)).not.toContainText(/\boff\b/i);
    await expect(section(page)).not.toContainText(/paused\./i);
    await expect(section(page)).not.toContainText(/\bon\b/i);
  });

  test("Retry loads the real state and the toggle works again", async ({ page }) => {
    await start(page, "/settings", "kill-switch-flaky");
    await expect(section(page).getByText("We could not load this setting")).toBeVisible();
    await section(page).getByRole("button", { name: "Retry" }).click();
    await expect(section(page).getByText("We could not load this setting")).toHaveCount(0);
    await expect(toggle(page)).toBeEnabled();
    await expect(toggle(page)).not.toBeChecked();
    await toggle(page).click();
    await expect(toggle(page)).toBeChecked();
  });

  test("while loading there is a skeleton and the toggle cannot be used", async ({ page }) => {
    await start(page, "/settings", "slow");
    await expect(section(page).locator("[aria-busy='true'], .animate-pulse").first()).toBeVisible();
    await expect(toggle(page)).toBeDisabled();
    await expect(toggle(page)).not.toBeChecked();
    await expect(toggle(page)).toBeEnabled({ timeout: 15_000 });
  });

  test("normal state still works", async ({ page }) => {
    await start(page, "/settings");
    await expect(toggle(page)).toBeEnabled();
    await toggle(page).click();
    await expect(toggle(page)).toBeChecked();
    await expect(section(page)).toContainText("Paused");
  });
});

test.describe("AI Health evaluation cards", () => {
  const cards = [
    ["score-unseen", "held_out"],
    ["score-practice", "synthetic"],
    ["score-corrections", "human"],
  ] as const;
  const hero = (page: Page) => region(page, "Model evaluation");
  const chart = (page: Page) => page.getByRole("img", { name: /Accuracy by prompt version/ });

  test("when the newest run has no split scores the cards use the newest run that has them", async ({
    page,
  }) => {
    await start(page, "/ai-health", "evals-newest-no-split");
    await expect(chart(page)).toBeVisible();
    const older = evalRuns[1]!;
    for (const [id, key] of cards) {
      const card = hero(page).getByTestId(id);
      await expect(card).toContainText(`${older[key].correct} of ${older[key].total} correct`);
      await expect(card).not.toContainText("No data yet");
    }
    const line = hero(page).getByTestId("scores-from");
    // The seed dates are relative to page load, so match the shape and the version, not the minute.
    await expect(line).toHaveText(
      new RegExp(
        `^Scores from the check on .+ IST, ` +
          (older.prompt_version == null ? "no AI step used" : `prompt v${older.prompt_version}$`),
      ),
    );
  });

  test("when the newest run is the one scored, the 'Scores from' line is absent", async ({
    page,
  }) => {
    await start(page, "/ai-health");
    await expect(chart(page)).toBeVisible();
    await expect(hero(page).getByTestId("score-unseen")).toBeVisible();
    await expect(hero(page).getByTestId("scores-from")).toHaveCount(0);
  });

  test("when no run has split scores the cards say so and never 'No data yet' beside a chart", async ({
    page,
  }) => {
    await start(page, "/ai-health", "evals-no-split");
    await expect(chart(page)).toBeVisible();
    for (const [id] of cards) {
      const card = hero(page).getByTestId(id);
      await expect(card).toContainText("Latest run has no split scores");
      await expect(card).not.toContainText("No data yet");
    }
  });
});

test.describe("Needs approval count", () => {
  test("hides 'N waiting' when the list could not load", async ({ page }) => {
    await start(page, "/approvals", "review-list-error");
    await expect(
      page.getByRole("heading", { level: 1, name: "Needs your approval" }),
    ).toBeVisible();
    await expect(page.getByText(/\d+ waiting/)).toHaveCount(0);
  });

  test("shows the count when the list loads", async ({ page }) => {
    await start(page, "/approvals");
    await expect(page.getByText(/\d+ waiting/)).toBeVisible();
  });
});
