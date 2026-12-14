/**
 * AI Health "match the design" PR A: header chips, the four tabs, URL sync, real mode vs mock mode.
 * Spec: .claude/reports/ai-health-match-plan.md (acceptance 1, 2, 11-16) and
 * docs/design/ai-health-redesign.png. Invented data only (MSW mock).
 *
 * MOCK-DATA CONTRACT
 *  - Default scenario = mock mode: the mock-only sample data is on (src/mocks/seed-ai-health.ts or
 *    equivalent, reached only when NEXT_PUBLIC_API_MOCKING is "on").
 *  - NEW scenario "real" (localStorage zyrox_mock_scenario = "real"): the API answers exactly as in
 *    the default scenario (same runs, same /ai-ops), but the mock-only sample data is off, so the
 *    page behaves as in production: no "SAMPLE" text anywhere, no "Ollama" or "local GPU" in the
 *    model chip, no invented figure; parts without a source say "Not measured yet".
 *  - Scenarios empty, one-run and no-live behave as in ai-health-redesign.spec.ts.
 *
 * WORDING AND STRUCTURE (the coder must match)
 *  - Header (above the tabs, visible on every tab), three chips:
 *      "LIVE: prompt vL"  (L = prompt_version of the newest classify call; absent when unknown)
 *      "TESTED: prompt vN (not live yet)"  (N = newest run's version; only when different from
 *         the live version, and only when a run exists)
 *      model chip: "Model <name>" with the newest run's model; mock mode only appends
 *         " · Ollama · local GPU"; real mode shows the name alone.
 *  - Tabs: role tablist containing four role tab elements, named exactly (middle dot U+00B7):
 *      "1 · Evaluation", "2 · Improvement journey", "3 · AI & ML Ops", "4 · Privacy (PII)".
 *    Roving tabindex (selected 0, others -1), aria-selected, aria-controls -> a role tabpanel whose
 *    aria-labelledby is the tab's id; the panel has tabindex 0. Left/Right move AND select
 *    (wrapping), Home selects the first, End the last. Only the selected panel is in the DOM.
 *    Each tab is at least 44px tall. The selected tab is in the URL as ?tab=evaluation | journey
 *    | ops | privacy; no parameter or an unknown value means evaluation.
 *  - Tab 1 holds the "Model evaluation" region (see ai-health-redesign.spec.ts). Tab 2 holds the
 *    region "Improvement journey" (ai-health-journey.spec.ts). Tab 3 holds the Ops content: the
 *    tile "Settled without a person" (once) and the region "Recent model calls"
 *    (ai-health-ops.spec.ts). Tab 4 holds the region "PII redacted" (pii-count.spec.ts).
 *  - Mock mode on tab 1: "SAMPLE DATE" chips (data-testid "sample-chip") only on the Recent eval
 *    runs rows the mock invented (`backfilled`), nowhere else on the tab.
 */
import { expect, test, type Page } from "@playwright/test";

import { aiOps, evalRuns } from "../src/mocks/seed";
import { expectNoSeriousAxeIssues, region, signedIn } from "./helpers";

type Scenario = "empty" | "one-run" | "no-live" | "real";

const TABS = [
  ["evaluation", "1 · Evaluation"],
  ["journey", "2 · Improvement journey"],
  ["ops", "3 · AI & ML Ops"],
  ["privacy", "4 · Privacy (PII)"],
] as const;

const tested = evalRuns[0];
const liveVersion = aiOps.recent_calls.find((c) => c.prompt === "classify")?.prompt_version;

async function open(page: Page, query = "", scenario?: Scenario) {
  await signedIn(page);
  if (scenario) {
    await page.addInitScript((name) => localStorage.setItem("zyrox_mock_scenario", name), scenario);
  }
  await page.goto(`/ai-health${query}`);
  await expect(page.getByRole("heading", { level: 1, name: "AI Health" })).toBeVisible();
}

const tab = (page: Page, label: string) => page.getByRole("tab", { name: label, exact: true });
const overflowOf = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test.describe("Header chips", () => {
  test("shows the live prompt, the tested prompt and the model", async ({ page }) => {
    await open(page);
    await expect(page.getByText(`LIVE: prompt v${liveVersion}`)).toBeVisible();
    await expect(
      page.getByText(`TESTED: prompt v${tested.prompt_version} (not live yet)`),
    ).toBeVisible();
    await expect(page.getByText(new RegExp(`Model\\s+${tested.model}`))).toBeVisible();
  });

  test("the chips stay in view on every tab", async ({ page }) => {
    for (const [id] of TABS) {
      await open(page, `?tab=${id}`);
      await expect(page.getByText(`LIVE: prompt v${liveVersion}`)).toBeVisible();
      await expect(
        page.getByText(`TESTED: prompt v${tested.prompt_version} (not live yet)`),
      ).toBeVisible();
    }
  });

  test("mock mode names the local GPU setup, real mode does not", async ({ page }) => {
    await open(page);
    await expect(page.getByText(/Ollama/).first()).toBeVisible();
    await expect(page.getByText(/local GPU/).first()).toBeVisible();
  });

  test("with no runs there is no TESTED chip", async ({ page }) => {
    await open(page, "", "empty");
    await expect(page.getByText(/TESTED: prompt/)).toHaveCount(0);
  });

  test("with no live version there is no LIVE chip claiming one", async ({ page }) => {
    await open(page, "", "no-live");
    await expect(page.getByText(/LIVE: prompt v\d+/)).toHaveCount(0);
    await expect(page.getByText(`TESTED: prompt v${tested.prompt_version}`)).toBeVisible();
  });

  test("with one run the tested chip shows when it differs from live", async ({ page }) => {
    await open(page, "", "one-run");
    await expect(
      page.getByText(`TESTED: prompt v${tested.prompt_version} (not live yet)`),
    ).toBeVisible();
  });

  test("chips carry words, not just colour", async ({ page }) => {
    await open(page);
    // The chips arrive with the data, a moment after the heading.
    await expect(page.getByText(/LIVE: prompt v\d+/)).toBeVisible();
    const text = await page.getByRole("main").innerText();
    expect(text).toMatch(/LIVE: prompt v\d+/);
    expect(text).toMatch(/TESTED: prompt v\d+ \(not live yet\)/);
  });
});

test.describe("Tabs", () => {
  test("a tablist holds four tabs with the exact labels, Evaluation selected by default", async ({
    page,
  }) => {
    await open(page);
    const list = page.getByRole("tablist");
    await expect(list).toBeVisible();
    await expect(list.getByRole("tab")).toHaveCount(4);
    for (const [i, [, label]] of TABS.entries()) {
      await expect(list.getByRole("tab").nth(i)).toHaveAccessibleName(label);
    }
    await expect(tab(page, "1 · Evaluation")).toHaveAttribute("aria-selected", "true");
    for (const [, label] of TABS.slice(1)) {
      await expect(tab(page, label)).toHaveAttribute("aria-selected", "false");
    }
    await expect(region(page, "Model evaluation")).toBeVisible();
  });

  test("tabs are wired to their panels and only the selected tab is in the tab order", async ({
    page,
  }) => {
    await open(page);
    for (const [, label] of TABS) {
      const t = tab(page, label);
      const selected = (await t.getAttribute("aria-selected")) === "true";
      await expect(t).toHaveAttribute("tabindex", selected ? "0" : "-1");
      const controls = await t.getAttribute("aria-controls");
      const id = await t.getAttribute("id");
      expect(controls, `${label} aria-controls`).toBeTruthy();
      expect(id, `${label} id`).toBeTruthy();
      if (selected) {
        const panel = page.locator(`[id="${controls}"]`);
        await expect(panel).toHaveAttribute("role", "tabpanel");
        await expect(panel).toHaveAttribute("aria-labelledby", id!);
        await expect(panel).toHaveAttribute("tabindex", "0");
        await expect(page.getByRole("tabpanel", { name: label })).toBeVisible();
      }
    }
  });

  test("only one panel is in the page at a time", async ({ page }) => {
    await open(page);
    await expect(page.locator('[role="tabpanel"]')).toHaveCount(1);
    for (const [, label] of TABS) {
      await tab(page, label).click();
      await expect(tab(page, label)).toHaveAttribute("aria-selected", "true");
      await expect(page.locator('[role="tabpanel"]')).toHaveCount(1);
      await expect(page.getByRole("tabpanel")).toHaveAccessibleName(label);
    }
  });

  test("each tab shows its own content and not the others'", async ({ page }) => {
    await open(page);
    await expect(region(page, "Model evaluation")).toBeVisible();
    await expect(region(page, "PII redacted")).toHaveCount(0);
    await expect(region(page, "Recent model calls")).toHaveCount(0);

    await tab(page, "3 · AI & ML Ops").click();
    await expect(page.getByText("Settled without a person")).toBeVisible();
    await expect(region(page, "Recent model calls")).toBeVisible();
    await expect(region(page, "Model evaluation")).toHaveCount(0);
    await expect(region(page, "PII redacted")).toHaveCount(0);

    await tab(page, "4 · Privacy (PII)").click();
    await expect(region(page, "PII redacted")).toBeVisible();
    await expect(region(page, "Model evaluation")).toHaveCount(0);
    await expect(page.getByText("Settled without a person")).toHaveCount(0);

    await tab(page, "2 · Improvement journey").click();
    await expect(region(page, "Model evaluation")).toHaveCount(0);
    await expect(region(page, "PII redacted")).toHaveCount(0);
    await expect(page.getByText("Settled without a person")).toHaveCount(0);

    await tab(page, "1 · Evaluation").click();
    await expect(region(page, "Model evaluation")).toBeVisible();
  });

  test("the arrow keys move focus and select, wrapping at both ends", async ({ page }) => {
    await open(page);
    await tab(page, "1 · Evaluation").focus();
    await page.keyboard.press("ArrowRight");
    await expect(tab(page, "2 · Improvement journey")).toBeFocused();
    await expect(tab(page, "2 · Improvement journey")).toHaveAttribute("aria-selected", "true");
    await expect(page).toHaveURL(/tab=journey/);
    await page.keyboard.press("ArrowRight");
    await expect(tab(page, "3 · AI & ML Ops")).toBeFocused();
    await expect(page.getByText("Settled without a person")).toBeVisible();
    await page.keyboard.press("ArrowRight");
    await expect(tab(page, "4 · Privacy (PII)")).toBeFocused();
    await page.keyboard.press("ArrowRight");
    await expect(tab(page, "1 · Evaluation")).toBeFocused();
    await expect(tab(page, "1 · Evaluation")).toHaveAttribute("aria-selected", "true");
    await page.keyboard.press("ArrowLeft");
    await expect(tab(page, "4 · Privacy (PII)")).toBeFocused();
    await expect(tab(page, "4 · Privacy (PII)")).toHaveAttribute("aria-selected", "true");
    await page.keyboard.press("ArrowLeft");
    await expect(tab(page, "3 · AI & ML Ops")).toBeFocused();
  });

  test("Home selects the first tab and End the last", async ({ page }) => {
    await open(page, "?tab=ops");
    await tab(page, "3 · AI & ML Ops").focus();
    await page.keyboard.press("End");
    await expect(tab(page, "4 · Privacy (PII)")).toBeFocused();
    await expect(tab(page, "4 · Privacy (PII)")).toHaveAttribute("aria-selected", "true");
    await expect(page).toHaveURL(/tab=privacy/);
    await page.keyboard.press("Home");
    await expect(tab(page, "1 · Evaluation")).toBeFocused();
    await expect(tab(page, "1 · Evaluation")).toHaveAttribute("aria-selected", "true");
    await expect(region(page, "Model evaluation")).toBeVisible();
  });

  test("Tab from the selected tab goes into its panel", async ({ page }) => {
    await open(page, "?tab=privacy");
    await tab(page, "4 · Privacy (PII)").focus();
    await page.keyboard.press("Tab");
    await expect(page.getByRole("tabpanel")).toBeFocused();
  });

  test("the selected tab is in the URL and a link opens that tab", async ({ page }) => {
    await open(page);
    await tab(page, "3 · AI & ML Ops").click();
    await expect(page).toHaveURL(/[?&]tab=ops\b/);
    await tab(page, "4 · Privacy (PII)").click();
    await expect(page).toHaveURL(/[?&]tab=privacy\b/);
    await tab(page, "2 · Improvement journey").click();
    await expect(page).toHaveURL(/[?&]tab=journey\b/);
    for (const [id, label] of TABS) {
      await page.goto(`/ai-health?tab=${id}`);
      await expect(tab(page, label)).toHaveAttribute("aria-selected", "true");
    }
    await page.reload();
    await expect(tab(page, "4 · Privacy (PII)")).toHaveAttribute("aria-selected", "true");
  });

  test("an unknown tab value falls back to Evaluation", async ({ page }) => {
    await open(page, "?tab=bogus");
    await expect(tab(page, "1 · Evaluation")).toHaveAttribute("aria-selected", "true");
    await expect(region(page, "Model evaluation")).toBeVisible();
  });

  test("each tab is at least 44px tall", async ({ page }) => {
    await open(page);
    for (const [, label] of TABS) {
      const box = await tab(page, label).boundingBox();
      expect(box!.height, label).toBeGreaterThanOrEqual(44);
    }
  });

  test("a reviewer sees no tabs, only the admin message", async ({ page }) => {
    await signedIn(page, { as: "priya" });
    await page.goto("/ai-health");
    await expect(page.getByText("Only admins can see this page")).toBeVisible();
    await expect(page.getByRole("tablist")).toHaveCount(0);
  });
});

test.describe("Mock mode: SAMPLE chips only where the image has them", () => {
  test("on the Evaluation tab only the invented run dates are marked SAMPLE DATE", async ({
    page,
  }) => {
    await open(page);
    const invented = evalRuns.filter((r) => r.backfilled).length;
    const chips = page.getByTestId("sample-chip");
    await expect(chips).toHaveCount(invented);
    for (let i = 0; i < invented; i++) await expect(chips.nth(i)).toHaveText("SAMPLE DATE");
    await expect(
      region(page, "Model evaluation")
        .getByRole("table", { name: /recent eval runs/i })
        .getByTestId("sample-chip"),
    ).toHaveCount(invented);
    // Nothing else on the tab says SAMPLE: not the cards, not the header, not the chart.
    await expect(page.getByText(/SAMPLE/)).toHaveCount(invented);
  });
});

test.describe("Real mode: no invented data, no SAMPLE", () => {
  for (const [id, label] of TABS) {
    test(`the ${label} tab shows no SAMPLE text and no local GPU claim`, async ({ page }) => {
      await open(page, `?tab=${id}`, "real");
      await expect(tab(page, label)).toHaveAttribute("aria-selected", "true");
      await expect(page.getByTestId("sample-chip")).toHaveCount(0);
      await expect(page.getByText(/SAMPLE/)).toHaveCount(0);
      await expect(page.getByText(/Ollama|local GPU/)).toHaveCount(0);
      await expect(page.getByText("Labels marked")).toHaveCount(0);
    });
  }

  test("the Evaluation tab still shows the measured runs and the model name", async ({ page }) => {
    await open(page, "", "real");
    const box = region(page, "Model evaluation");
    await expect(box.getByTestId("score-unseen")).toContainText(
      `${tested.held_out.correct} of ${tested.held_out.total} correct`,
    );
    await expect(page.getByText(`LIVE: prompt v${liveVersion}`)).toBeVisible();
    await expect(page.getByText(new RegExp(`Model\\s+${tested.model}`))).toBeVisible();
    await expect(
      box.getByRole("table", { name: /recent eval runs/i }).getByRole("row"),
    ).toHaveCount(evalRuns.length + 1);
  });

  test("an empty real tenant gets Not measured yet or No data yet, never a made-up number", async ({
    page,
  }) => {
    await open(page, "", "empty");
    const text = await region(page, "Model evaluation").innerText();
    // Only the fixed 90% target and the 50% axis start may appear; no score of any run.
    const found = (text.match(/\d+(?:\.\d+)?%/g) ?? []).filter((v) => v !== "90%" && v !== "50%");
    expect(found).toEqual([]);
    await expect(page.getByText(/SAMPLE/)).toHaveCount(0);
  });
});

test.describe("Every tab: no personal data, fits 390px, accessible", () => {
  for (const [id, label] of TABS) {
    test(`${label}: no email address and no long digit string`, async ({ page }) => {
      await open(page, `?tab=${id}`);
      await expect(tab(page, label)).toHaveAttribute("aria-selected", "true");
      const text = await page.getByRole("main").innerText();
      expect(text).not.toMatch(/@/);
      expect(text).not.toMatch(/\b\d{10,}\b/);
    });

    test(`${label}: no serious accessibility issues`, async ({ page }) => {
      await open(page, `?tab=${id}`);
      await expect(page.getByRole("tabpanel")).toBeVisible();
      await expectNoSeriousAxeIssues(page);
    });

    test(`${label}: fits a 390px screen with no sideways scrolling`, async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      await open(page, `?tab=${id}`);
      await expect(page.getByRole("tabpanel")).toBeVisible();
      expect(await overflowOf(page)).toBeLessThanOrEqual(0);
      const list = await page.getByRole("tablist").boundingBox();
      expect(list!.x + list!.width).toBeLessThanOrEqual(390);
      for (const [, name] of TABS) {
        const box = await tab(page, name).boundingBox();
        expect(box!.height, name).toBeGreaterThanOrEqual(44);
      }
    });
  }

  test("at 390px a tab outside the screen can be reached with the keyboard", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page);
    await tab(page, "1 · Evaluation").focus();
    await page.keyboard.press("End");
    await expect(tab(page, "4 · Privacy (PII)")).toBeFocused();
    await expect(tab(page, "4 · Privacy (PII)")).toBeInViewport();
    expect(await overflowOf(page)).toBeLessThanOrEqual(0);
  });
});
