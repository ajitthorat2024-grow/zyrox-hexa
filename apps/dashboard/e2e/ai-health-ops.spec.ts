/**
 * AI Health, tab "3 · AI & ML Ops" ("match the design" PR C). On MSW mock data, invented only.
 * Spec: .claude/reports/ai-health-match-plan.md (acceptance 11, 12, 16) and docs/design/ai-health-redesign.png.
 * Pure status rule: ai-health-ops-status.spec.ts. Privacy tab: pii-count.spec.ts.
 *
 * MODES
 *  - Mock mode (default scenario): sample mode on, the image's SAMPLE figures show.
 *  - Real mode (localStorage zyrox_mock_scenario = "real"): same /ai-ops answer, sample mode off.
 *    Real values only where /ai-ops has them (emails read, settled, p95, failed rate, PII count,
 *    recent calls). Everything else says "Not measured yet". Targets are shown (decision: they come
 *    from Ajit's image, flagged in the report).
 *
 * WORDING AND TESTIDS (the coder must match; CSS may upper-case, tests ignore case)
 *  - Header: heading level 2 "AI & ML Ops · last 24 hours". data-testid "ops-legend" holds the
 *    words "On target", "Watch", "Off target". data-testid "ops-updated" reads "updated <date time> IST".
 *  - data-testid "ops-tiles" holds six tiles, data-testid "ops-tile-emails" | "ops-tile-settled" |
 *    "ops-tile-p95" | "ops-tile-failed" | "ops-tile-pii" | "ops-tile-cost", in that order:
 *      emails   "Emails read"                 value 182    "target: all within 5 min"   (mock: "On target")
 *      settled  "Settled without a person"    value 84%    "target ≥ 80%"               "On target"
 *      p95      "Slowest 5% (p95)"            value 9.4 s  "target ≤ 10 s"              "Close to limit"
 *      failed   "Failed model calls"          value 1%     "target ≤ 2% · N retries"    "On target"
 *               N = sum of `retries` over recent_calls (seed: 1 -> "1 retry"; plural "retries")
 *      pii      "PII redacted"                value 135    "items hidden from the AI"   mock only: "0 leaks found"
 *      cost     "Cost per email"  (mock only) chip "SAMPLE", value ₹0.04, "GPU power, no API fees",
 *               "target ≤ ₹0.25", "On target". Real mode: value "Not measured yet", the target line
 *               stays, NO status word, no ₹0.04.
 *    The status is a word from STATUS_WORDS (never colour alone) computed from value and target
 *    by tileStatus (ops-status.ts). The label "Settled without a person" appears once on the tab.
 *    The PII tile is NOT a region named "PII redacted" (that is the Privacy tab).
 *  - Region "Time and tokens per step" (DataTable label), visible title "Time and tokens per
 *    step", hint "p50 = a normal email. p95 = the slowest 5 in 100." Columns (any case): Step,
 *    P50, P95, Target P95, Tokens in / out, Retries, Status. Mock mode: a chip (data-testid
 *    "sample-chip") "SAMPLE EXCEPT CLASSIFY & ASSIST" and 8 rows: Fetch from mailbox,
 *    Spam filter, PII redaction, Fast tier (bge-m3), Classify (LLM, vN), Customer lookup,
 *    Draft reply (assist vN), Guardrail check. Sample rows use the image's figures (Fetch 0.4 s,
 *    1.1 s, target 2 s; Guardrail check 0.3 s, 0.7 s, target 1 s; all "OK"). The Classify row
 *    (target 8 s) and the Draft reply row (target 10 s) are computed from recent_calls in BOTH
 *    modes: p50 and p95 of latency (seed has one call each, so both equal its latency), tokens
 *    "in / out", sum of retries, version from the call, Status "OK" | "Watch" | "Slow".
 *    Real mode: no chip, exactly those two rows, no sample rows.
 *  - Region "GPU and models" (mock mode only, chip "SAMPLE" with data-testid "sample-chip"): rows
 *    "Models loaded" "qwen3:4b-instruct · bge-m3"; "Served by" "Ollama · local GPU";
 *    "GPU memory (VRAM)" "6.1 / 12 GB" with role progressbar named "GPU memory (VRAM)";
 *    "GPU busy" "41%" progressbar named "GPU busy" (aria-valuenow 41); "Emails waiting in queue" "3";
 *    "Model up time" "99.6%". Real mode: the region is absent or says only "Not measured yet",
 *    with none of those values.
 *  - Latest AI calls (real data both modes): visible title "Latest AI calls"; the existing region
 *    and table name "Recent model calls" stays (other specs use it). Columns When, Step, Mailbox,
 *    Time, Tokens, 3-run agreed, Result. Row text as seed: "classify v4", "personal", "6.2 s",
 *    "520 in, 48 out", agreed "1", chip "OK"; "assist v2", "11.8 s", "800 in, 130 out", agreed
 *    "–", chip "OK · 1 retry".
 *  - Footer, data-testid "sample-footer", mock mode only, exact text "Labels marked SAMPLE are
 *    test figures for this mock-up. All other numbers come from the current AI Health page." Real
 *    mode: none. The SAMPLE chips on this tab are exactly three (cost tile, steps table, GPU).
 */
import { expect, test, type Locator, type Page } from "@playwright/test";

import { formatNumber } from "../src/lib/format";
import { aiOps } from "../src/mocks/seed";
import { expectNoSeriousAxeIssues, region, signedIn } from "./helpers";

async function open(page: Page, scenario?: "real") {
  await signedIn(page);
  if (scenario) {
    await page.addInitScript((name) => localStorage.setItem("zyrox_mock_scenario", name), scenario);
  }
  await page.goto("/ai-health?tab=ops");
  await expect(page.getByRole("heading", { level: 1, name: "AI Health" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "3 · AI & ML Ops" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(page.getByTestId("ops-tiles")).toBeVisible();
}

const tile = (page: Page, key: string) => page.getByTestId(`ops-tile-${key}`);
const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`;
const percent = (fraction: number) => `${Math.round(fraction * 100)}%`;

const classifyCall = aiOps.recent_calls.find((c) => c.prompt === "classify")!;
const assistCall = aiOps.recent_calls.find((c) => c.prompt === "assist")!;
const retries = aiOps.recent_calls.reduce((sum, c) => sum + c.retries, 0);

const row = (table: Locator, name: RegExp) => table.getByRole("row", { name });

test("the seed has one classify call and one assist call to compute the two real rows from", () => {
  expect(aiOps.recent_calls.filter((c) => c.prompt === "classify")).toHaveLength(1);
  expect(aiOps.recent_calls.filter((c) => c.prompt === "assist")).toHaveLength(1);
  expect(retries).toBe(1);
});

test.describe("Header and tiles (both modes)", () => {
  for (const mode of ["mock", "real"] as const) {
    const scenario = mode === "real" ? "real" : undefined;

    test(`${mode}: the header names the window, the legend and when it was updated`, async ({
      page,
    }) => {
      await open(page, scenario);
      await expect(
        page.getByRole("heading", { level: 2, name: "AI & ML Ops · last 24 hours" }),
      ).toBeVisible();
      const legend = page.getByTestId("ops-legend");
      for (const word of ["On target", "Watch", "Off target"]) {
        await expect(legend).toContainText(word);
      }
      await expect(page.getByTestId("ops-updated")).toHaveText(/^updated .+ IST$/);
    });

    test(`${mode}: six tiles in the design's order with their real values and targets`, async ({
      page,
    }) => {
      await open(page, scenario);
      const tiles = page.getByTestId("ops-tiles").locator('[data-testid^="ops-tile-"]');
      await expect(tiles).toHaveCount(6);
      const order = ["emails", "settled", "p95", "failed", "pii", "cost"];
      for (const [i, key] of order.entries()) {
        await expect(tiles.nth(i)).toHaveAttribute("data-testid", `ops-tile-${key}`);
      }

      await expect(tile(page, "emails")).toContainText("Emails read");
      await expect(tile(page, "emails")).toContainText(formatNumber(aiOps.classified_24h));
      await expect(tile(page, "emails")).toContainText("target: all within 5 min");

      await expect(tile(page, "settled")).toContainText("Settled without a person");
      await expect(tile(page, "settled")).toContainText(percent(aiOps.auto_share!));
      await expect(tile(page, "settled")).toContainText("target ≥ 80%");

      await expect(tile(page, "p95")).toContainText("Slowest 5% (p95)");
      await expect(tile(page, "p95")).toContainText(seconds(aiOps.latency_p95_ms!));
      await expect(tile(page, "p95")).toContainText("target ≤ 10 s");

      await expect(tile(page, "failed")).toContainText("Failed model calls");
      await expect(tile(page, "failed")).toContainText(percent(aiOps.error_rate!));
      await expect(tile(page, "failed")).toContainText("target ≤ 2%");
      await expect(tile(page, "failed")).toContainText(/\b1 retr(y|ies)\b/);

      await expect(tile(page, "pii")).toContainText("PII redacted");
      await expect(tile(page, "pii")).toContainText(formatNumber(aiOps.pii_redacted_24h));
      await expect(tile(page, "pii")).toContainText("items hidden from the AI");

      await expect(tile(page, "cost")).toContainText("Cost per email");
      await expect(tile(page, "cost")).toContainText("target ≤ ₹0.25");
    });

    test(`${mode}: status words are computed from value and target, in words`, async ({ page }) => {
      await open(page, scenario);
      // 84% vs >= 80%, 9.4 s vs <= 10 s, 1% vs <= 2% (seed values).
      await expect(tile(page, "settled")).toContainText("On target");
      await expect(tile(page, "p95")).toContainText("Close to limit");
      await expect(tile(page, "failed")).toContainText("On target");
      await expect(tile(page, "p95")).not.toContainText("On target");
      await expect(tile(page, "settled")).not.toContainText("Off target");
    });

    test(`${mode}: the PII tile is not a second region named PII redacted`, async ({ page }) => {
      await open(page, scenario);
      await expect(region(page, "PII redacted")).toHaveCount(0);
    });

    test(`${mode}: Settled without a person appears once on the tab`, async ({ page }) => {
      await open(page, scenario);
      await expect(page.getByText("Settled without a person")).toHaveCount(1);
    });
  }

  test("mock: every tile states its status, the cost tile and PII leak line are the samples", async ({
    page,
  }) => {
    await open(page);
    await expect(tile(page, "emails")).toContainText("On target");
    await expect(tile(page, "pii")).toContainText("0 leaks found");
    await expect(tile(page, "cost")).toContainText("₹0.04");
    await expect(tile(page, "cost")).toContainText("GPU power, no API fees");
    await expect(tile(page, "cost")).toContainText("On target");
    await expect(tile(page, "cost").getByTestId("sample-chip")).toHaveText("SAMPLE");
  });

  test("real: cost per email is Not measured yet, with its target and no invented value or status", async ({
    page,
  }) => {
    await open(page, "real");
    const cost = tile(page, "cost");
    await expect(cost).toContainText("Not measured yet");
    await expect(cost).toContainText("target ≤ ₹0.25");
    await expect(cost).not.toContainText("₹0.04");
    await expect(cost).not.toContainText("GPU power");
    await expect(cost.getByTestId("sample-chip")).toHaveCount(0);
    for (const word of ["On target", "Close to limit", "Off target"]) {
      await expect(cost).not.toContainText(word);
    }
  });

  test("real: the PII tile makes no leak claim it cannot measure", async ({ page }) => {
    await open(page, "real");
    await expect(tile(page, "pii")).not.toContainText("leaks");
  });
});

test.describe("Time and tokens per step", () => {
  const table = (page: Page) => page.getByRole("table", { name: "Time and tokens per step" });

  test("both modes: title, hint and the seven columns", async ({ page }) => {
    await open(page);
    await expect(region(page, "Time and tokens per step")).toBeVisible();
    await expect(page.getByText("Time and tokens per step", { exact: true }).first()).toBeVisible();
    await expect(page.getByText(/p95 = the slowest 5 in 100/)).toBeVisible();
    const heads = table(page).getByRole("columnheader");
    await expect(heads).toHaveCount(7);
    const wanted = [
      /^step$/i,
      /^p50$/i,
      /^p95$/i,
      /^target p95$/i,
      /^tokens in \/ out$/i,
      /^retries$/i,
      /^status$/i,
    ];
    for (const [i, name] of wanted.entries()) await expect(heads.nth(i)).toHaveText(name);
  });

  test("mock: the label says SAMPLE EXCEPT CLASSIFY & ASSIST and all eight steps are listed", async ({
    page,
  }) => {
    await open(page);
    const box = region(page, "Time and tokens per step");
    await expect(box.getByTestId("sample-chip")).toHaveText("SAMPLE EXCEPT CLASSIFY & ASSIST");
    await expect(table(page).getByRole("row")).toHaveCount(9);
    for (const name of [
      "Fetch from mailbox",
      "Spam filter",
      "PII redaction",
      "Fast tier (bge-m3)",
      "Classify (LLM, v4)",
      "Customer lookup",
      "Draft reply (assist v2)",
      "Guardrail check",
    ]) {
      await expect(table(page).getByRole("cell", { name, exact: true })).toBeVisible();
    }
  });

  test("mock: sample rows carry the design's figures and an OK status word", async ({ page }) => {
    await open(page);
    const fetch = row(table(page), /Fetch from mailbox/);
    for (const text of ["0.4 s", "1.1 s", "2 s", "OK"]) await expect(fetch).toContainText(text);
    const guard = row(table(page), /Guardrail check/);
    for (const text of ["0.3 s", "0.7 s", "1 s", "OK"]) await expect(guard).toContainText(text);
  });

  for (const mode of ["mock", "real"] as const) {
    test(`${mode}: classify and assist rows are computed from the recent calls`, async ({
      page,
    }) => {
      await open(page, mode === "real" ? "real" : undefined);
      const classify = row(table(page), /Classify/);
      await expect(classify).toContainText(`v${classifyCall.prompt_version}`);
      await expect(
        classify.getByRole("cell", { name: seconds(classifyCall.latency_ms) }),
      ).toHaveCount(2);
      await expect(classify).toContainText("8 s");
      await expect(classify).toContainText(
        `${classifyCall.tokens_in} / ${classifyCall.tokens_out}`,
      );
      await expect(
        classify.getByRole("cell", { name: String(classifyCall.retries), exact: true }),
      ).toBeVisible();
      // 6.2 s against a target of 8 s: fine or close, never slow.
      await expect(classify).toContainText(/\b(OK|Watch)\b/);
      await expect(classify).not.toContainText("Slow");

      const assist = row(table(page), /Draft reply/);
      await expect(assist).toContainText(`v${assistCall.prompt_version}`);
      await expect(assist.getByRole("cell", { name: seconds(assistCall.latency_ms) })).toHaveCount(
        2,
      );
      await expect(assist).toContainText("10 s");
      await expect(assist).toContainText(`${assistCall.tokens_in} / ${assistCall.tokens_out}`);
      await expect(
        assist.getByRole("cell", { name: String(assistCall.retries), exact: true }),
      ).toBeVisible();
      // 11.8 s against a target of 10 s.
      await expect(assist).toContainText("Slow");
    });
  }

  test("real: only the classify and assist rows, no sample rows, no SAMPLE label", async ({
    page,
  }) => {
    await open(page, "real");
    await expect(region(page, "Time and tokens per step")).toBeVisible();
    await expect(table(page).getByRole("row")).toHaveCount(3);
    for (const name of [
      "Fetch from mailbox",
      "Spam filter",
      "PII redaction",
      "Fast tier",
      "Customer lookup",
      "Guardrail check",
    ]) {
      await expect(table(page).getByText(name)).toHaveCount(0);
    }
    await expect(region(page, "Time and tokens per step").getByTestId("sample-chip")).toHaveCount(
      0,
    );
    await expect(page.getByText("SAMPLE EXCEPT CLASSIFY & ASSIST")).toHaveCount(0);
  });
});

test.describe("GPU and models", () => {
  test("mock: the panel is marked SAMPLE and shows the design's figures", async ({ page }) => {
    await open(page);
    const gpu = region(page, "GPU and models");
    await expect(gpu).toBeVisible();
    await expect(gpu.getByText("GPU and models", { exact: true }).first()).toBeVisible();
    await expect(gpu.getByTestId("sample-chip")).toHaveText("SAMPLE");
    await expect(gpu).toContainText("Models loaded");
    await expect(gpu).toContainText("qwen3:4b-instruct · bge-m3");
    await expect(gpu).toContainText("Served by");
    await expect(gpu).toContainText("Ollama · local GPU");
    await expect(gpu).toContainText("GPU memory (VRAM)");
    await expect(gpu).toContainText("6.1 / 12 GB");
    await expect(gpu).toContainText("GPU busy");
    await expect(gpu).toContainText("41%");
    await expect(gpu).toContainText("Emails waiting in queue");
    await expect(gpu).toContainText("Model up time");
    await expect(gpu).toContainText("99.6%");
  });

  test("mock: the two bars are real progress bars with a name and a value", async ({ page }) => {
    await open(page);
    const gpu = region(page, "GPU and models");
    const busy = gpu.getByRole("progressbar", { name: "GPU busy" });
    await expect(busy).toHaveAttribute("aria-valuenow", "41");
    const vram = gpu.getByRole("progressbar", { name: "GPU memory (VRAM)" });
    const now = Number(await vram.getAttribute("aria-valuenow"));
    expect(now).toBeGreaterThanOrEqual(50);
    expect(now).toBeLessThanOrEqual(51);
  });

  test("real: no GPU figures at all, at most a Not measured yet line", async ({ page }) => {
    await open(page, "real");
    const gpu = region(page, "GPU and models");
    if ((await gpu.count()) > 0) {
      await expect(gpu).toContainText("Not measured yet");
      await expect(gpu.getByTestId("sample-chip")).toHaveCount(0);
    }
    for (const invented of [
      "6.1 / 12 GB",
      "99.6%",
      "qwen3:4b-instruct · bge-m3",
      "Emails waiting in queue",
    ]) {
      await expect(page.getByText(invented)).toHaveCount(0);
    }
    await expect(page.getByRole("progressbar")).toHaveCount(0);
  });
});

test.describe("Latest AI calls", () => {
  const calls = (page: Page) => page.getByRole("table", { name: "Recent model calls" });

  for (const mode of ["mock", "real"] as const) {
    test(`${mode}: the table is real data in the design's columns`, async ({ page }) => {
      await open(page, mode === "real" ? "real" : undefined);
      await expect(page.getByText("Latest AI calls", { exact: true })).toBeVisible();
      const heads = calls(page).getByRole("columnheader");
      await expect(heads).toHaveCount(7);
      const wanted = [
        /^when$/i,
        /^step$/i,
        /^mailbox$/i,
        /^time$/i,
        /^tokens$/i,
        /^3-run agreed$/i,
        /^result$/i,
      ];
      for (const [i, name] of wanted.entries()) await expect(heads.nth(i)).toHaveText(name);
      await expect(calls(page).getByRole("row")).toHaveCount(aiOps.recent_calls.length + 1);

      const classify = row(calls(page), /classify v4/);
      for (const text of [
        "personal",
        seconds(classifyCall.latency_ms),
        `${classifyCall.tokens_in} in, ${classifyCall.tokens_out} out`,
        "OK",
      ]) {
        await expect(classify).toContainText(text);
      }
      const assist = row(calls(page), /assist v2/);
      for (const text of [
        seconds(assistCall.latency_ms),
        `${assistCall.tokens_in} in, ${assistCall.tokens_out} out`,
        "OK · 1 retry",
      ]) {
        await expect(assist).toContainText(text);
      }
    });
  }

  test("the table has no sample chip in either mode", async ({ page }) => {
    await open(page);
    await expect(region(page, "Recent model calls").getByTestId("sample-chip")).toHaveCount(0);
  });
});

test.describe("SAMPLE labels: mock only", () => {
  test("mock: exactly three SAMPLE chips (cost, steps table, GPU) and the footer", async ({
    page,
  }) => {
    await open(page);
    await expect(page.getByTestId("sample-chip")).toHaveCount(3);
    await expect(page.getByTestId("sample-footer")).toHaveText(
      "Labels marked SAMPLE are test figures for this mock-up. All other numbers come from the current AI Health page.",
    );
  });

  test("real: no SAMPLE chip, no SAMPLE text, no footer, no local GPU claim", async ({ page }) => {
    await open(page, "real");
    await expect(page.getByTestId("sample-chip")).toHaveCount(0);
    await expect(page.getByTestId("sample-footer")).toHaveCount(0);
    await expect(page.getByText(/SAMPLE/)).toHaveCount(0);
    await expect(page.getByText("Labels marked")).toHaveCount(0);
    await expect(page.getByText(/Ollama|local GPU/)).toHaveCount(0);
  });

  test("the footer shows on the Ops tab only", async ({ page }) => {
    await signedIn(page);
    for (const id of ["evaluation", "journey", "privacy"]) {
      await page.goto(`/ai-health?tab=${id}`);
      await expect(page.getByRole("tabpanel")).toBeVisible();
      await expect(page.getByTestId("sample-footer")).toHaveCount(0);
    }
  });
});

test.describe("Real mode: every number comes from the mock API response", () => {
  test("no figure on the Ops tab is hard-coded", async ({ page }) => {
    await open(page, "real");
    await expect(page.getByRole("table", { name: "Recent model calls" })).toBeVisible();
    await expect(page.getByRole("table", { name: "Time and tokens per step" })).toBeVisible();
    const text = await page.getByRole("tabpanel").innerText();

    // Take out what is not a measurement: the window, the updated stamp, dates and times, the
    // targets the design fixes, step versions and the words p50 / p95 / 3-run / "5%" in titles.
    const cleaned = text
      .replace(/^updated .*$/gim, "")
      .replace(/target[^·\n]*/gi, "")
      .replace(/last 24 hours/gi, "")
      .replace(/\b(p50|p95)\b/gi, "")
      .replace(/\b3-run\b/gi, "")
      .replace(/\bv\d+\b/gi, "")
      .replace(/Slowest 5%/gi, "")
      .replace(/\b\d{1,2}:\d{2}(:\d{2})?\b/g, "")
      .replace(/\b\d{1,2} [A-Z][a-z]{2}( \d{4})?\b/g, "")
      .replace(/\b[A-Z][a-z]{2} \d{1,2}(,? \d{4})?\b/g, "");
    const found = (cleaned.match(/\d[\d,]*(?:\.\d+)?/g) ?? []).map((n) => n.replace(/,/g, ""));

    const fromApi = new Set<string>([
      String(aiOps.classified_24h),
      String(Math.round(aiOps.auto_share! * 100)),
      (aiOps.latency_p95_ms! / 1000).toFixed(1),
      String(Math.round(aiOps.error_rate! * 100)),
      String(aiOps.pii_redacted_24h),
      "0",
      "1",
      String(retries),
    ]);
    for (const c of aiOps.recent_calls) {
      for (const n of [c.tokens_in, c.tokens_out, c.retries, c.agreement ?? 0])
        fromApi.add(String(n));
      fromApi.add((c.latency_ms / 1000).toFixed(1));
    }
    // The fixed targets from the design may show in the "Target P95" column (8 s and 10 s).
    const targets = new Set(["8", "10"]);
    const unexplained = found.filter((n) => !fromApi.has(n) && !targets.has(n));
    expect(unexplained).toEqual([]);
    // And the sample figures of the design are absent.
    for (const sample of ["0.04", "99.6", "6.1", "0.4", "1.1"]) expect(found).not.toContain(sample);
  });
});

test.describe("Ops tab: no personal data, small screen, targets, accessibility", () => {
  test("shows no email address and no long digit string", async ({ page }) => {
    await open(page);
    const text = await page.getByRole("tabpanel").innerText();
    expect(text).not.toMatch(/@/);
    expect(text).not.toMatch(/\b\d{10,}\b/);
  });

  for (const mode of ["mock", "real"] as const) {
    test(`${mode}: at 390px nothing pushes the page sideways and the tables scroll in their box`, async ({
      page,
    }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      await open(page, mode === "real" ? "real" : undefined);
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow).toBeLessThanOrEqual(0);
      for (const name of ["Time and tokens per step", "Recent model calls"]) {
        const box = await region(page, name).boundingBox();
        expect(box!.x + box!.width, name).toBeLessThanOrEqual(390);
      }
      const tiles = await page.getByTestId("ops-tiles").boundingBox();
      expect(tiles!.x + tiles!.width).toBeLessThanOrEqual(390);
    });

    test(`${mode}: no serious accessibility issues`, async ({ page }) => {
      await open(page, mode === "real" ? "real" : undefined);
      await expectNoSeriousAxeIssues(page);
    });
  }

  test("every link and button on the tab is at least 44px tall", async ({ page }) => {
    await open(page);
    const targets = page.getByRole("tabpanel").locator("a, button");
    const count = await targets.count();
    for (let i = 0; i < count; i++) {
      const box = await targets.nth(i).boundingBox();
      expect(box!.height, `control ${i}`).toBeGreaterThanOrEqual(44);
    }
  });
});
