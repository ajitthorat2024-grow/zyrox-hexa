/**
 * AI Health, tab "2 · Improvement journey" ("match the design" PR B).
 * Spec: .claude/reports/ai-health-match-plan.md (acceptance 10) and docs/design/ai-health-redesign.png.
 * Invented data only (MSW mock). The journey is MOCK-ONLY: decisions-log supports only the v5
 * CLS-FIX, so in real mode nothing may be invented.
 *
 * MOCK-DATA CONTRACT
 *  - Mock mode (default scenario): the page reads the journey from a mock-only seed (outside the
 *    OpenAPI schema, reached only when useSampleMode() is true). The figures below are the image's.
 *  - Real mode (localStorage zyrox_mock_scenario = "real"): the same API answers, sample mode is off.
 *
 * WORDING AND TESTIDS (the coder must match)
 *  - Region aria-label "Improvement journey" (both modes). Visible title "How we improved the AI
 *    so far" (mock mode).
 *  - Subtitle contains: "We have not re-trained the model's weights yet" (straight or curly
 *    apostrophe) and "Accuracy came from better prompts, better test data, fixes and human
 *    corrections."
 *  - Legend, data-testid "journey-legend", words "Done", "Eval checkpoint", "Next".
 *  - Timeline: an ordered list (ol) of exactly 7 items, each data-testid "journey-step", in this
 *    order, each with its title and description text:
 *      1  "LLM-first classifier"       state done        "qwen3:4b-instruct running on our own GPU via Ollama. No email leaves the machine."
 *      2  "800-email test set"         state done        "known answers, split into practice and unseen"
 *      3  "Fast tier with bge-m3"      state done        "Embeddings handle easy, look-alike emails quickly before the LLM."
 *      v3 "Prompt v3 · baseline"       state checkpoint  "First measured score."          scores unseen 96% / practice 89% / corr. 60%
 *      4  "CLS-FIX + corrections"      state done        "Fixed classification bug; fed human corrections back into the prompt."
 *      v4 "Prompt v4 · LIVE"           state checkpoint  "Better on practice, stable on unseen."   scores unseen 94% / practice 91% / corr. 60%
 *      v5 "Prompt v5 · tested"         state checkpoint  "Big jump on corrections, but unseen fell." scores unseen 92% / practice 92% / corr. 80%
 *    Each step has data-state="done" or "checkpoint". The state is also in words for screen
 *    readers: checkpoint steps contain the text "Eval checkpoint" and done steps "Done" (may be
 *    visually hidden), so colour is not the only signal.
 *  - Score boxes: data-testid "journey-scores", only inside the three checkpoint steps, text
 *    "unseen N%", "practice N%", "corr. N%".
 *  - Three cards, data-testid "journey-next", in this order, text:
 *      "Next: fix the" ... "Complaints" ... "bias." "Add clear Delivery and Refund examples to the prompt."
 *      "Next: bigger, frozen unseen set." "Grow to 300+ and never tune on it, so the score stays honest."
 *      "Later: fine-tune." "Once we have 500+ real corrected emails, train a small adapter (LoRA)."
 *  - Real mode: the region shows the text "Not measured yet" and NO journey-step, journey-scores,
 *    journey-next or journey-legend, no digit and no "%" anywhere in the region.
 *  - No "SAMPLE" chip on this tab in either mode.
 */
import { expect, test, type Page } from "@playwright/test";

import { expectNoSeriousAxeIssues, region, signedIn } from "./helpers";

async function open(page: Page, scenario?: "real") {
  await signedIn(page);
  if (scenario) {
    await page.addInitScript((name) => localStorage.setItem("zyrox_mock_scenario", name), scenario);
  }
  await page.goto("/ai-health?tab=journey");
  await expect(page.getByRole("heading", { level: 1, name: "AI Health" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "2 · Improvement journey" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
}

const journey = (page: Page) => region(page, "Improvement journey");
const steps = (page: Page) => page.getByTestId("journey-step");

const STEPS = [
  {
    title: "LLM-first classifier",
    state: "done",
    text: ["qwen3:4b-instruct running on our own GPU via Ollama", "No email leaves the machine."],
  },
  {
    title: "800-email test set",
    state: "done",
    text: ["Synthetic", "Demo Retail", "known answers, split into practice and unseen"],
  },
  {
    title: "Fast tier with bge-m3",
    state: "done",
    text: ["Embeddings handle easy, look-alike emails quickly before the LLM."],
  },
  {
    title: "Prompt v3 · baseline",
    state: "checkpoint",
    text: ["First measured score."],
    scores: ["unseen 96%", "practice 89%", "corr. 60%"],
  },
  {
    title: "CLS-FIX + corrections",
    state: "done",
    text: ["Fixed classification bug; fed human corrections back into the prompt."],
  },
  {
    title: "Prompt v4 · LIVE",
    state: "checkpoint",
    text: ["Better on practice, stable on unseen."],
    scores: ["unseen 94%", "practice 91%", "corr. 60%"],
  },
  {
    title: "Prompt v5 · tested",
    state: "checkpoint",
    text: ["Big jump on corrections, but unseen fell."],
    scores: ["unseen 92%", "practice 92%", "corr. 80%"],
  },
] as const;

test.describe("Mock mode: the journey from the design", () => {
  test("shows the title, the subtitle and the legend", async ({ page }) => {
    await open(page);
    const box = journey(page);
    await expect(box.getByText("How we improved the AI so far", { exact: true })).toBeVisible();
    await expect(box).toContainText(/We have not re-trained the model.s weights yet/);
    await expect(box).toContainText(
      "Accuracy came from better prompts, better test data, fixes and human corrections.",
    );
    const legend = box.getByTestId("journey-legend");
    await expect(legend).toBeVisible();
    for (const word of ["Done", "Eval checkpoint", "Next"]) {
      await expect(legend).toContainText(word);
    }
  });

  test("the timeline is an ordered list of seven steps in the design's order", async ({ page }) => {
    await open(page);
    await expect(journey(page).getByRole("list").first()).toBeVisible();
    await expect(steps(page)).toHaveCount(7);
    await expect(page.locator("ol").getByTestId("journey-step")).toHaveCount(7);
    for (const [i, step] of STEPS.entries()) {
      await expect(steps(page).nth(i)).toContainText(step.title);
    }
  });

  test("every step has its description", async ({ page }) => {
    await open(page);
    for (const [i, step] of STEPS.entries()) {
      for (const fragment of step.text) await expect(steps(page).nth(i)).toContainText(fragment);
    }
  });

  test("each step carries its state in data and in words, not only in colour", async ({ page }) => {
    await open(page);
    for (const [i, step] of STEPS.entries()) {
      const item = steps(page).nth(i);
      await expect(item).toHaveAttribute("data-state", step.state);
      await expect(item).toContainText(step.state === "done" ? "Done" : "Eval checkpoint");
    }
  });

  test("small score boxes sit under the three checkpoint steps only", async ({ page }) => {
    await open(page);
    await expect(page.getByTestId("journey-scores")).toHaveCount(3);
    for (const [i, step] of STEPS.entries()) {
      const boxes = steps(page).nth(i).getByTestId("journey-scores");
      if (!("scores" in step)) {
        await expect(boxes).toHaveCount(0);
        continue;
      }
      await expect(boxes).toHaveCount(1);
      for (const score of step.scores) await expect(boxes).toContainText(score);
    }
  });

  test("the three Next and Later cards say what comes next", async ({ page }) => {
    await open(page);
    const cards = page.getByTestId("journey-next");
    await expect(cards).toHaveCount(3);
    await expect(cards.nth(0)).toContainText("Next: fix the");
    await expect(cards.nth(0)).toContainText("Complaints");
    await expect(cards.nth(0)).toContainText("bias.");
    await expect(cards.nth(0)).toContainText(
      "Add clear Delivery and Refund examples to the prompt.",
    );
    await expect(cards.nth(1)).toContainText("Next: bigger, frozen unseen set.");
    await expect(cards.nth(1)).toContainText(
      "Grow to 300+ and never tune on it, so the score stays honest.",
    );
    await expect(cards.nth(2)).toContainText("Later: fine-tune.");
    await expect(cards.nth(2)).toContainText(
      "Once we have 500+ real corrected emails, train a small adapter (LoRA).",
    );
  });

  test("there is no SAMPLE chip on this tab", async ({ page }) => {
    await open(page);
    await expect(steps(page)).toHaveCount(7);
    await expect(page.getByTestId("sample-chip")).toHaveCount(0);
  });

  test("shows no email address and no long digit string", async ({ page }) => {
    await open(page);
    await expect(steps(page)).toHaveCount(7);
    const text = await journey(page).innerText();
    expect(text).not.toMatch(/@/);
    expect(text).not.toMatch(/\b\d{10,}\b/);
  });

  test("at 390px the journey stays in its box and the page does not scroll sideways", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page);
    await expect(steps(page)).toHaveCount(7);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
    const box = await journey(page).boundingBox();
    expect(box!.x + box!.width).toBeLessThanOrEqual(390);
    await expect(page.getByTestId("journey-next")).toHaveCount(3);
  });

  test("has no serious accessibility issues", async ({ page }) => {
    await open(page);
    await expect(steps(page)).toHaveCount(7);
    await expectNoSeriousAxeIssues(page);
  });
});

test.describe("Real mode: honest empty state, nothing invented", () => {
  test("says Not measured yet and shows no steps, scores or cards", async ({ page }) => {
    await open(page, "real");
    const box = journey(page);
    await expect(box).toBeVisible();
    await expect(box.getByText("Not measured yet")).toBeVisible();
    for (const id of ["journey-step", "journey-scores", "journey-next", "journey-legend"]) {
      await expect(page.getByTestId(id)).toHaveCount(0);
    }
  });

  test("none of the design's invented story or scores appears", async ({ page }) => {
    await open(page, "real");
    await expect(journey(page).getByText("Not measured yet")).toBeVisible();
    const text = await journey(page).innerText();
    for (const invented of [
      "800-email",
      "bge-m3",
      "CLS-FIX",
      "LoRA",
      "Prompt v3",
      "Prompt v4",
      "Prompt v5",
      "Complaints",
      "Eval checkpoint",
    ]) {
      expect(text, invented).not.toContain(invented);
    }
    // No figure at all: not a score, not a count, not a percentage.
    expect(text).not.toMatch(/\d/);
    expect(text).not.toContain("%");
  });

  test("no SAMPLE text and no local GPU claim", async ({ page }) => {
    await open(page, "real");
    await expect(journey(page).getByText("Not measured yet")).toBeVisible();
    await expect(page.getByTestId("sample-chip")).toHaveCount(0);
    await expect(page.getByText(/SAMPLE/)).toHaveCount(0);
    await expect(page.getByText(/Ollama|local GPU/)).toHaveCount(0);
  });

  test("has no serious accessibility issues and fits 390px", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page, "real");
    await expect(journey(page).getByText("Not measured yet")).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
    await expectNoSeriousAxeIssues(page);
  });
});
