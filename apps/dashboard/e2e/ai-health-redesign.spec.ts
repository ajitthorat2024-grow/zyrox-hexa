/**
 * AI Health, Evaluation tab ("match the design" PR A): "Model evaluation" panel, "Should vN go
 * live?" card, accuracy by prompt version chart, overfitting card. On MSW mock data.
 * Spec: .claude/reports/ai-health-match-plan.md (acceptance 1-9, 12) and docs/design/ai-health-redesign.png.
 *
 * MOCK-DATA CONTRACT (src/mocks/seed.ts and handlers.ts; invented data only)
 *  - `evalRuns`: newest first, at least 4 runs with 4 different prompt versions (v5, v4, v3, v2).
 *    The newest is the tested version. The runs keep `backfilled` on at least one row (not the
 *    newest), the newest keeps `human.total` below 20 (so below 50: corrections gate fails and the
 *    "Too few to trust" chip shows) and at least one top mistake.
 *  - One overfitting case: unseen % lower than the next lower version's while practice % is higher
 *    (seed: v5, unseen 94 -> 92, practice 91 -> 92).
 *  - `aiOps.recent_calls` has a `classify` call whose prompt_version is the live version (v4), so
 *    the page reads "v5 tested / v4 live". The newest classify call decides the live version.
 *  - Scenarios (localStorage zyrox_mock_scenario): "empty" (no runs), "one-run" (newest run only),
 *    "no-live" (no classify call in recent_calls), and NEW "real": same real-shaped API data as the
 *    default, but the mock-only sample data (SAMPLE chips, "Ollama, local GPU", invented figures)
 *    is switched off, as in production. See ai-health-tabs.spec.ts.
 *
 * LAYOUT AND WORDING (the coder must match; CSS may upper-case titles, tests ignore case)
 *  - The page has four tabs (ai-health-tabs.spec.ts); this file lives on the default one.
 *  - Outer region aria-label "Model evaluation" holds: the "Last check" block, the four cards, and
 *    inside it the nested region aria-label "Accuracy checks" (chart + legend + definitions,
 *    overfitting card, "Where the AI gets confused" table, "Recent eval runs" table).
 *  - Cards (data-testid): "score-unseen" (title "Unseen emails" + marker "MAIN SCORE"),
 *    "score-practice" ("Practice emails"), "score-corrections" ("Your corrections"). Each shows the
 *    whole percentage and "n of m correct". With a live run in the data each also shows
 *    "▲|▼ N pt(s) vs vL (X%)" (N = whole-percent difference tested minus live; "pt" when N is 1,
 *    otherwise "pts"; X = live run's whole percent). The corrections card also shows the chip
 *    "Too few to trust · need 50+" when total < 50. No "Test data" chip. No "Small sample".
 *    With no run each card shows "No data yet" (exactly three in the Model evaluation region; the
 *    nested Accuracy checks region has none; use "Not measured yet" for any other empty part).
 *  - Go-live card data-testid "go-live", heading "Should vN go live?", three list items:
 *    "Gate: unseen ≥ 90%" + Passed/Failed word, "Gate: no drop on unseen" + word + "(−D)" when it
 *    failed (D = live unseen % minus tested unseen %, U+2212 minus), "Gate: corrections ≥ 50
 *    emails" + word + "(T)" (T = the run's corrections total). Words "Passed", "Failed" or
 *    "Not measured yet" are real text (a visually hidden span is fine). Then "vN tested / vM live"
 *    (or "Live version not known yet"), then the verdict "Ready to go live" (all passed) or "Not
 *    yet", then, only when a live version is known and the verdict is "Not yet", the advice
 *    "Keep vM live. Re-test vN on a bigger unseen set."
 *  - "Last check" (in the Model evaluation region): IST date and time, "prompt vN", the run's
 *    model name and "3-run agreement" (mock only wording from the image).
 *  - Chart: role img, aria-label starting "Accuracy by prompt version"; y ticks every 10% from 50%
 *    to 100% (nothing below 50%); a dashed line data-testid "target-line"; legend element
 *    data-testid "chart-legend" with Unseen, Practice, Corrections and "Target 90%"; three polylines
 *    with three different stroke-dasharray values, a marker per point; x labels data-testid
 *    "x-label-v<N>" per run: text "vN" for others, "vL · LIVE" for the live version, and text
 *    containing "vN" and "tested, not live" for the tested one; the tested column is highlighted
 *    (data-testid "tested-highlight"); sr-only table aria-label "Accuracy over time by prompt
 *    version", one row per version plus the header. With fewer than 2 versions: the sentence
 *    "Run the accuracy check again to see a trend." and no legend, no Target 90%, no warning.
 *  - Under the chart (Accuracy checks region): a paragraph saying the axis starts at 50% and the
 *    test-set sizes as "unseen n=143, practice n=572, corrections n=5" (newest run's totals), and
 *    three definitions: Unseen ("kept aside"), Practice ("improving prompts"), Corrections ("a
 *    person fixed").
 *  - Overfitting card (inside Accuracy checks): text starts "Overfitting warning." and quotes the
 *    practice and unseen scores of the last three versions with arrows, for example
 *    "(89 → 91 → 92)" and "(96 → 94 → 92)"; absent when there is no case.
 *  - The chart must not print "No data yet".
 */
import { expect, test, type Page } from "@playwright/test";

import { aiOps, evalRuns } from "../src/mocks/seed";
import { expectNoSeriousAxeIssues, region, signedIn } from "./helpers";

type Scenario = "empty" | "one-run" | "no-live";
type Score = { correct: number; total: number };

const pct = (s: Score) => (100 * s.correct) / s.total;
const whole = (s: Score) => Math.round(pct(s));
const tested = evalRuns[0];
const liveCall = aiOps.recent_calls.find((c) => c.prompt === "classify");
const liveVersion = liveCall?.prompt_version;
const liveRun = evalRuns.find((r) => r.prompt_version === liveVersion);
const byVersion = [...evalRuns].sort((a, b) => a.prompt_version! - b.prompt_version!);

/** "▲ 1 pt vs v4 (91%)" worked out from the seed. */
function delta(key: "held_out" | "synthetic" | "human"): string {
  const change = whole(tested[key]) - whole(liveRun![key]);
  const n = Math.abs(change);
  const arrow = change > 0 ? "▲" : "▼";
  return `${arrow} ${n} pt${n === 1 ? "" : "s"} vs v${liveVersion} (${whole(liveRun![key])}%)`;
}

async function open(page: Page, scenario?: Scenario) {
  await signedIn(page);
  if (scenario) {
    await page.addInitScript((name) => localStorage.setItem("zyrox_mock_scenario", name), scenario);
  }
  await page.goto("/ai-health");
  await expect(page.getByRole("heading", { level: 1, name: "AI Health" })).toBeVisible();
}

const hero = (page: Page) => region(page, "Model evaluation");
const accuracy = (page: Page) => region(page, "Accuracy checks");
const goLive = (page: Page) => hero(page).getByTestId("go-live");

test("redesign: the seed meets the mock-data contract", () => {
  const versions = evalRuns.map((r) => r.prompt_version);
  expect(new Set(versions).size).toBeGreaterThanOrEqual(4);
  expect(versions.every((v) => v !== null)).toBe(true);
  expect(tested.human.total).toBeLessThan(20);
  expect(tested.backfilled).toBe(false);
  expect(liveCall, "a classify call in ai-ops recent_calls").toBeDefined();
  expect(liveRun, "a run for the live version").toBeDefined();
  const overfit = byVersion.some(
    (r, i) =>
      i > 0 &&
      pct(r.held_out) < pct(byVersion[i - 1]!.held_out) &&
      pct(r.synthetic) > pct(byVersion[i - 1]!.synthetic),
  );
  expect(overfit, "one overfitting case in the seed").toBe(true);
});

test.describe("Model evaluation panel", () => {
  test("four cards in the image order: Unseen, Practice, Corrections, then the go-live card", async ({
    page,
  }) => {
    await open(page);
    const box = hero(page);
    await expect(box).toBeVisible();
    for (const [id, title, score, note] of [
      ["score-unseen", /unseen emails/i, tested.held_out, "never used while tuning"],
      ["score-practice", /practice emails/i, tested.synthetic, "used while tuning"],
      ["score-corrections", /your corrections/i, tested.human, "a person fixed"],
    ] as const) {
      const card = box.getByTestId(id);
      await expect(card).toBeVisible();
      await expect(card).toContainText(title);
      await expect(card).toContainText(`${whole(score)}%`);
      await expect(card).toContainText(`${score.correct} of ${score.total} correct`);
      await expect(card).toContainText(note);
      await expect(card).not.toContainText("emails correct");
    }
    const xs: number[] = [];
    for (const id of ["score-unseen", "score-practice", "score-corrections", "go-live"]) {
      const b = await box.getByTestId(id).boundingBox();
      xs.push(b!.x);
    }
    expect(xs).toEqual([...xs].sort((a, b) => a - b));
  });

  test("the Unseen card carries the MAIN SCORE marker and is not smaller than the others", async ({
    page,
  }) => {
    await open(page);
    const box = hero(page);
    await expect(box.getByTestId("score-unseen")).toContainText(/main score/i);
    await expect(box.getByTestId("score-practice")).not.toContainText(/main score/i);
    await expect(box.getByTestId("score-corrections")).not.toContainText(/main score/i);
    const size = async (id: string) => {
      const b = await box.getByTestId(id).boundingBox();
      return b!.width * b!.height;
    };
    expect(await size("score-unseen")).toBeGreaterThanOrEqual(await size("score-practice"));
    expect(await size("score-unseen")).toBeGreaterThanOrEqual(await size("score-corrections"));
  });

  test("each card says how it compares with the live version", async ({ page }) => {
    await open(page);
    const box = hero(page);
    await expect(box.getByTestId("score-unseen")).toContainText(delta("held_out"));
    await expect(box.getByTestId("score-practice")).toContainText(delta("synthetic"));
    await expect(box.getByTestId("score-corrections")).toContainText(delta("human"));
  });

  test("there is no Test data chip and no Small sample text any more", async ({ page }) => {
    await open(page);
    await expect(hero(page).getByText("Test data")).toHaveCount(0);
    await expect(page.getByText("Small sample")).toHaveCount(0);
    await expect(page.getByText("too few emails to be sure")).toHaveCount(0);
  });

  test("a small number of corrections says: Too few to trust, need 50+", async ({ page }) => {
    await open(page);
    await expect(hero(page).getByTestId("score-corrections")).toContainText(
      "Too few to trust · need 50+",
    );
    await expect(hero(page).getByText("Too few to trust · need 50+")).toHaveCount(1);
    await expect(hero(page).getByTestId("score-unseen")).not.toContainText("Too few to trust");
    await expect(hero(page).getByTestId("score-practice")).not.toContainText("Too few to trust");
  });

  test("Last check names the date in IST, the prompt, the model and the 3-run agreement", async ({
    page,
  }) => {
    await open(page);
    const box = hero(page);
    await expect(box).toContainText("Last check");
    await expect(box).toContainText(`prompt v${tested.prompt_version}`);
    await expect(box).toContainText(tested.model!);
    await expect(box).toContainText("3-run agreement");
    await expect(box).toContainText(/IST/);
  });

  test("the panel is titled Model evaluation", async ({ page }) => {
    await open(page);
    await expect(page.getByRole("heading", { name: "Model evaluation" })).toBeVisible();
  });
});

test.describe("Should vN go live?", () => {
  test("the card is headed with the tested version and lists three gates in words", async ({
    page,
  }) => {
    await open(page);
    const card = goLive(page);
    await expect(
      card.getByRole("heading", { name: `Should v${tested.prompt_version} go live?` }),
    ).toBeVisible();
    const items = card.getByRole("listitem");
    await expect(items).toHaveCount(3);
    await expect(items.nth(0)).toHaveText(/unseen.*90%/i);
    await expect(items.nth(1)).toHaveText(/no drop|not dropped/i);
    await expect(items.nth(2)).toHaveText(/50.*corrections|corrections.*50/i);
    for (const i of [0, 1, 2]) {
      await expect(items.nth(i)).toHaveText(/Passed|Failed|Not measured yet/);
    }
  });

  test("with the seed: unseen passes, no drop fails with its size, corrections fail with their count", async ({
    page,
  }) => {
    const unseen = pct(tested.held_out) >= 90 ? "Passed" : "Failed";
    const noDrop = pct(tested.held_out) >= pct(liveRun!.held_out) ? "Passed" : "Failed";
    const corrections = tested.human.total >= 50 ? "Passed" : "Failed";
    const drop = whole(liveRun!.held_out) - whole(tested.held_out);
    await open(page);
    const items = goLive(page).getByRole("listitem");
    await expect(items.nth(0)).toContainText(unseen);
    await expect(items.nth(1)).toContainText(noDrop);
    await expect(items.nth(2)).toContainText(corrections);
    expect(corrections).toBe("Failed");
    expect(noDrop).toBe("Failed");
    await expect(items.nth(0)).toContainText("≥ 90%");
    await expect(items.nth(1)).toContainText(new RegExp(`\\(\\s*[−-]\\s*${drop}\\s*\\)`));
    await expect(items.nth(2)).toContainText("≥ 50");
    await expect(items.nth(2)).toContainText(`(${tested.human.total})`);
    await expect(goLive(page)).toContainText("Not yet");
    await expect(goLive(page)).not.toContainText("Ready to go live");
  });

  test("it advises keeping the live version and re-testing on a bigger unseen set", async ({
    page,
  }) => {
    await open(page);
    await expect(goLive(page)).toContainText(
      `Keep v${liveVersion} live. Re-test v${tested.prompt_version} on a bigger unseen set.`,
    );
  });

  test("each gate shows its words, so colour is never the only signal", async ({ page }) => {
    await open(page);
    const items = goLive(page).getByRole("listitem");
    for (let i = 0; i < 3; i++) {
      const text = (await items.nth(i).innerText()).trim();
      expect(text).toMatch(/Passed|Failed|Not measured yet/);
    }
  });

  test("it says which version was tested and which is live", async ({ page }) => {
    await open(page);
    await expect(goLive(page)).toContainText(
      `v${tested.prompt_version} tested / v${liveVersion} live`,
    );
  });

  test("with no live version the page says so, no advice is given and no-drop is not measured", async ({
    page,
  }) => {
    await open(page, "no-live");
    const card = goLive(page);
    await expect(card).toContainText(`v${tested.prompt_version} tested`);
    await expect(card).toContainText(/live version not known yet/i);
    await expect(card.getByRole("listitem").nth(1)).toContainText("Not measured yet");
    await expect(card).not.toContainText("Ready to go live");
    await expect(card).not.toContainText(/v\d+ live/);
    await expect(card).not.toContainText(/Keep v\d+ live/);
  });

  test("with one run the live run is missing, so the no-drop gate is not measured", async ({
    page,
  }) => {
    await open(page, "one-run");
    const card = goLive(page);
    await expect(card.getByRole("listitem").nth(1)).toContainText("Not measured yet");
    await expect(card).toContainText("Not yet");
  });
});

test.describe("Accuracy by prompt version chart", () => {
  const chart = (page: Page) =>
    accuracy(page).getByRole("img", { name: /^Accuracy by prompt version/ });

  test("has an accessible name and the old trend card is gone", async ({ page }) => {
    await open(page);
    await expect(chart(page)).toBeVisible();
    const label = (await chart(page).getAttribute("aria-label")) ?? "";
    expect(label.length).toBeGreaterThan(30);
    await expect(accuracy(page).getByText("How accuracy changed over time")).toHaveCount(0);
    await expect(
      accuracy(page).getByRole("heading", { name: "Accuracy by prompt version" }),
    ).toBeVisible();
  });

  test("the legend names the three lines and the 90% target", async ({ page }) => {
    await open(page);
    const legend = accuracy(page).getByTestId("chart-legend");
    await expect(legend).toBeVisible();
    for (const word of ["Unseen", "Practice", "Corrections", "Target 90%"]) {
      await expect(legend).toContainText(word);
    }
  });

  test("the y-axis runs from 50% to 100% in tens and the 90% target line is dashed and labelled", async ({
    page,
  }) => {
    await open(page);
    const svg = chart(page);
    await expect(svg.getByText("Target 90%")).toBeVisible();
    const labels = await svg.locator("text").allTextContents();
    const ticks = labels
      .map((t) => t.trim())
      .filter((t) => /^\d+%$/.test(t))
      .map((t) => parseInt(t, 10));
    for (const n of [50, 60, 70, 80, 90, 100]) expect(ticks).toContain(n);
    expect(Math.min(...ticks)).toBe(50);
    const dash = await svg.getByTestId("target-line").getAttribute("stroke-dasharray");
    expect(dash ?? "").not.toBe("");
  });

  test("the target line sits above 80% and below 100% on the axis", async ({ page }) => {
    await open(page);
    const svg = chart(page);
    const y = async (text: string) =>
      Number(await svg.getByText(text, { exact: true }).first().getAttribute("y"));
    const target = Number(await svg.getByTestId("target-line").first().getAttribute("y1"));
    // Higher on screen = smaller y. Tick label y is a few pixels below its line.
    expect(target).toBeLessThan((await y("80%")) - 4);
    expect(target).toBeGreaterThan((await y("100%")) - 4);
  });

  test("three lines use three different dash patterns, each with markers", async ({ page }) => {
    await open(page);
    const svg = chart(page);
    const lines = svg.locator("polyline");
    await expect(lines).toHaveCount(3);
    const dashes = await lines.evaluateAll((els) =>
      els.map((e) => e.getAttribute("stroke-dasharray") ?? ""),
    );
    expect(new Set(dashes).size).toBe(3);
    const markers = await svg.locator("circle, rect, polygon").count();
    expect(markers).toBeGreaterThanOrEqual(evalRuns.length * 3);
  });

  test("the x-axis names the live version, the tested one and the rest by version", async ({
    page,
  }) => {
    await open(page);
    for (const run of evalRuns) {
      const label = chart(page).getByTestId(`x-label-v${run.prompt_version}`);
      await expect(label).toHaveCount(1);
      if (run.prompt_version === liveVersion) {
        await expect(label).toContainText(new RegExp(`v${liveVersion}\\s*·\\s*LIVE`));
      } else if (run.prompt_version === tested.prompt_version) {
        await expect(label).toContainText(`v${run.prompt_version}`);
        await expect(label).toContainText("tested, not live");
      } else {
        await expect(label).toHaveText(`v${run.prompt_version}`);
      }
    }
  });

  test("the tested, not live column is highlighted", async ({ page }) => {
    await open(page);
    await expect(chart(page).getByTestId("tested-highlight")).toHaveCount(1);
  });

  test("a hidden table has one row per version with the same numbers", async ({ page }) => {
    await open(page);
    const table = accuracy(page).getByRole("table", {
      name: "Accuracy over time by prompt version",
    });
    await expect(table).toBeAttached();
    await expect(table.getByRole("row")).toHaveCount(evalRuns.length + 1);
    for (const run of evalRuns) {
      const row = table.getByRole("row").filter({
        has: page.getByRole("rowheader", { name: String(run.prompt_version), exact: true }),
      });
      await expect(row).toContainText(`${whole(run.held_out)}%`);
      await expect(row).toContainText(`${whole(run.synthetic)}%`);
      await expect(row).toContainText(`${whole(run.human)}%`);
    }
  });

  test("a note explains the axis and the test-set sizes, then Unseen, Practice, Corrections are defined", async ({
    page,
  }) => {
    await open(page);
    const section = accuracy(page);
    await expect(section).toContainText("starts at 50%");
    await expect(section).toContainText(`unseen n=${tested.held_out.total}`);
    await expect(section).toContainText(`practice n=${tested.synthetic.total}`);
    await expect(section).toContainText(`corrections n=${tested.human.total}`);
    await expect(section.getByText(/kept aside/i)).toBeVisible();
    await expect(section.getByText(/improving prompts/i)).toBeVisible();
    await expect(section.getByText(/a person fixed/i)).toBeVisible();
  });

  test("the overfitting warning is a card in the Accuracy checks area with the real scores", async ({
    page,
  }) => {
    await open(page);
    const warning = accuracy(page).getByText(/Overfitting warning/);
    await expect(warning).toBeVisible();
    const last3 = byVersion.slice(-3);
    const seq = (key: "held_out" | "synthetic") =>
      last3.map((r) => whole(r[key])).join("\\s*→\\s*");
    const text = (await accuracy(page).innerText()).replace(/\s+/g, " ");
    expect(text).toMatch(new RegExp(seq("synthetic")));
    expect(text).toMatch(new RegExp(seq("held_out")));
    await expect(accuracy(page).getByText(/Possible overfitting/)).toHaveCount(0);
  });

  test("with one run the chart asks for another check and there is no warning", async ({
    page,
  }) => {
    await open(page, "one-run");
    await expect(
      accuracy(page).getByText("Run the accuracy check again to see a trend."),
    ).toBeVisible();
    await expect(accuracy(page).getByText(/Overfitting warning/)).toHaveCount(0);
    await expect(accuracy(page).getByText("Target 90%")).toHaveCount(0);
  });
});

test.describe("Empty and one-run", () => {
  test("no runs: every card says No data yet and no verdict is claimed", async ({ page }) => {
    await open(page, "empty");
    const box = hero(page);
    await expect(box).toBeVisible();
    await expect(box.getByText("No data yet")).toHaveCount(3);
    await expect(box).not.toContainText(/Passed|Failed|Not yet|Ready to go live/);
    await expect(box).not.toContainText(/v\d+ tested/);
    await expect(box).not.toContainText("Too few to trust");
    await expect(box.getByText("Test data")).toHaveCount(0);
    await expect(page.getByText("We could not load this")).toHaveCount(0);
    // The nested Accuracy checks area adds no "No data yet" of its own.
    await expect(accuracy(page).getByText("No data yet")).toHaveCount(0);
    await expect(accuracy(page).getByText(/Overfitting warning/)).toHaveCount(0);
  });

  test("one run: the cards show the newest run and no change is invented", async ({ page }) => {
    await open(page, "one-run");
    const box = hero(page);
    await expect(box.getByTestId("score-unseen")).toContainText(`${whole(tested.held_out)}%`);
    await expect(box.getByTestId("score-unseen")).toContainText(
      `${tested.held_out.correct} of ${tested.held_out.total} correct`,
    );
    await expect(box.getByText("No data yet")).toHaveCount(0);
    for (const id of ["score-unseen", "score-practice", "score-corrections"]) {
      await expect(box.getByTestId(id)).not.toContainText(/pts? vs v\d+/);
    }
  });

  test("no live version: no card compares with a live score", async ({ page }) => {
    await open(page, "no-live");
    for (const id of ["score-unseen", "score-practice", "score-corrections"]) {
      await expect(hero(page).getByTestId(id)).not.toContainText(/pts? vs v\d+/);
    }
  });
});

test.describe("Honest numbers", () => {
  test("every percentage in the panel comes from a saved run, or is the 90% target or the 50% axis start", async ({
    page,
  }) => {
    await open(page);
    const allowed = new Set<string>(["90%", "50%"]);
    for (const run of evalRuns) {
      for (const s of [run.held_out, run.synthetic, run.human]) {
        allowed.add(`${whole(s)}%`);
        allowed.add(`${pct(s).toFixed(1)}%`);
      }
    }
    // The chart's own axis ticks (50%..100%) are constants; everything else is checked.
    const text = await hero(page).evaluate((el) => {
      const copy = el.cloneNode(true) as HTMLElement;
      copy.querySelectorAll("svg").forEach((n) => n.remove());
      return copy.textContent ?? "";
    });
    const found = text.match(/\d+(?:\.\d+)?%/g) ?? [];
    expect(found.length).toBeGreaterThan(0);
    for (const value of found) expect(allowed, `unexpected number ${value}`).toContain(value);
  });

  test("the panel shows no personal data and no email text", async ({ page }) => {
    await open(page);
    const text = await hero(page).innerText();
    expect(text).not.toMatch(/@/);
    expect(text).not.toMatch(/\b\d{10,}\b/);
  });

  test("with no live version no number is invented for the live score", async ({ page }) => {
    await open(page, "no-live");
    const text = await goLive(page).innerText();
    const live = liveRun
      ? [`${whole(liveRun.held_out)}%`, `${pct(liveRun.held_out).toFixed(1)}%`]
      : [];
    for (const value of live) {
      if (
        value !== `${whole(tested.held_out)}%` &&
        value !== `${pct(tested.held_out).toFixed(1)}%`
      ) {
        expect(text).not.toContain(value);
      }
    }
  });
});

test.describe("Small screens and access", () => {
  test("at 390px nothing overflows and the chart fits", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page);
    await expect(hero(page)).toBeVisible();
    await expect(goLive(page)).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
    for (const box of [await goLive(page).boundingBox(), await hero(page).boundingBox()]) {
      expect(box).not.toBeNull();
      expect(box!.x + box!.width).toBeLessThanOrEqual(390);
    }
    const chartBox = await accuracy(page)
      .getByRole("img", { name: /^Accuracy by prompt version/ })
      .boundingBox();
    expect(chartBox).not.toBeNull();
    expect(chartBox!.x + chartBox!.width).toBeLessThanOrEqual(390);
  });

  test("at 390px the four cards stack in one column", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page);
    const xs = new Set<number>();
    for (const id of ["score-unseen", "score-practice", "score-corrections", "go-live"]) {
      xs.add(Math.round((await hero(page).getByTestId(id).boundingBox())!.x));
    }
    expect(xs.size).toBe(1);
  });

  test("buttons and links in the new sections are at least 44px tall", async ({ page }) => {
    await open(page);
    for (const scope of [hero(page), accuracy(page)]) {
      const targets = scope.locator("a[href], button, [role='button'], input, select");
      const count = await targets.count();
      for (let i = 0; i < count; i++) {
        const box = await targets.nth(i).boundingBox();
        if (box) expect(box.height, `target ${i}`).toBeGreaterThanOrEqual(44);
      }
    }
  });

  test("no serious accessibility issues, including colour contrast", async ({ page }) => {
    await open(page);
    await expect(goLive(page)).toBeVisible();
    await expect(accuracy(page)).toBeVisible();
    await expectNoSeriousAxeIssues(page);
  });

  test("no serious accessibility issues in the empty state", async ({ page }) => {
    await open(page, "empty");
    await expect(hero(page)).toBeVisible();
    await expectNoSeriousAxeIssues(page);
  });

  test("a reviewer still sees only the admin message", async ({ page }) => {
    await signedIn(page, { as: "priya" });
    await page.goto("/ai-health");
    await expect(page.getByText("Only admins can see this page")).toBeVisible();
    await expect(hero(page)).toHaveCount(0);
  });
});
