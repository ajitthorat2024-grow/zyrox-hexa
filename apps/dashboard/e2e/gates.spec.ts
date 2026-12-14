/**
 * AI Health redesign, PR 1: the pure rules in `ai-health/gates.ts` (same pattern as redact.spec.ts:
 * plain functions run inside Playwright, no browser page needed).
 * Spec: .claude/reports/ai-health-plan.md, "Interfaces" and acceptance 5 and 7.
 *
 * Contract the coder must match (from the plan):
 *   releaseGates(tested, live) -> three items in this order: "unseen", "no_drop", "corrections".
 *     unseen      pass when tested unseen (held_out) is 90% or more, NOT rounded (89.9 fails, 90 passes).
 *     no_drop     pass when tested unseen % is not lower than the live run's unseen %;
 *                 "unknown" when there is no live run to compare with.
 *     corrections pass when tested human.total is 50 or more (49 fails, 50 passes).
 *     No tested run: all three are "unknown". Unseen total 0: "unseen" is "unknown".
 *   overfitting(runs) -> { version, message } | null. Compares runs by prompt version (not by date,
 *     input order does not matter, newest-first or oldest-first). Overfitting at version N means
 *     unseen % is lower than the next lower version's while practice % is higher. Ties are not
 *     overfitting. Runs with a null prompt_version are ignored. With several cases the newest
 *     version is returned.
 */
import { expect, test } from "@playwright/test";

import {
  MIN_CORRECTIONS,
  UNSEEN_TARGET,
  overfitting,
  releaseGates,
} from "../src/app/(app)/ai-health/gates";
import type { Schemas } from "../src/api/client";

type Run = Schemas["EvalRun"];
type Score = { correct: number; total: number };

let nextId = 1;
function run(
  version: number | null,
  parts: { human?: Score; practice?: Score; unseen?: Score } = {},
): Run {
  const id = nextId++;
  return {
    id,
    at: new Date(Date.UTC(2026, 10, id)).toISOString(),
    model: "qwen3:4b-instruct",
    avg_seconds: 7,
    backfilled: false,
    prompt_version: version,
    labelled: 100,
    correct: 90,
    accuracy: 0.9,
    human: parts.human ?? { correct: 40, total: 60 },
    synthetic: parts.practice ?? { correct: 90, total: 100 },
    held_out: parts.unseen ?? { correct: 95, total: 100 },
    flagged_for_person: 0,
    by_method: [],
    per_topic: [],
    top_mistakes: [],
  };
}

const state = (gates: ReturnType<typeof releaseGates>, id: string) =>
  gates.find((g) => g.id === id)?.state;

test.describe("thresholds", () => {
  test("the thresholds are 90% and 50 corrections", () => {
    expect(UNSEEN_TARGET).toBe(90);
    expect(MIN_CORRECTIONS).toBe(50);
  });
});

test.describe("releaseGates", () => {
  test("returns the three gates in a fixed order with plain text for each", () => {
    const gates = releaseGates(run(5), run(4));
    expect(gates.map((g) => g.id)).toEqual(["unseen", "no_drop", "corrections"]);
    for (const g of gates) {
      expect(g.label.length).toBeGreaterThan(5);
      expect(g.detail.length).toBeGreaterThan(0);
    }
  });

  test("unseen exactly 90% passes", () => {
    const gates = releaseGates(run(5, { unseen: { correct: 9, total: 10 } }), undefined);
    expect(state(gates, "unseen")).toBe("pass");
    const big = releaseGates(run(5, { unseen: { correct: 900, total: 1000 } }), undefined);
    expect(state(big, "unseen")).toBe("pass");
  });

  test("unseen 89.9% fails: the score is not rounded up", () => {
    const gates = releaseGates(run(5, { unseen: { correct: 899, total: 1000 } }), undefined);
    expect(state(gates, "unseen")).toBe("fail");
  });

  test("unseen with no emails is not measured, not a pass or a fail", () => {
    const gates = releaseGates(run(5, { unseen: { correct: 0, total: 0 } }), run(4));
    expect(state(gates, "unseen")).toBe("unknown");
  });

  test("corrections: 49 fails, 50 passes", () => {
    expect(
      state(releaseGates(run(5, { human: { correct: 40, total: 49 } }), run(4)), "corrections"),
    ).toBe("fail");
    expect(
      state(releaseGates(run(5, { human: { correct: 40, total: 50 } }), run(4)), "corrections"),
    ).toBe("pass");
  });

  test("corrections: zero corrections fails", () => {
    const gates = releaseGates(run(5, { human: { correct: 0, total: 0 } }), run(4));
    expect(state(gates, "corrections")).toBe("fail");
  });

  test("no drop: a lower unseen score than the live version fails", () => {
    const tested = run(5, { unseen: { correct: 92, total: 100 } });
    const live = run(4, { unseen: { correct: 94, total: 100 } });
    expect(state(releaseGates(tested, live), "no_drop")).toBe("fail");
  });

  test("no drop: the same or a higher unseen score passes", () => {
    const live = run(4, { unseen: { correct: 94, total: 100 } });
    expect(
      state(releaseGates(run(5, { unseen: { correct: 94, total: 100 } }), live), "no_drop"),
    ).toBe("pass");
    expect(
      state(releaseGates(run(5, { unseen: { correct: 95, total: 100 } }), live), "no_drop"),
    ).toBe("pass");
  });

  test("no drop compares unseen scores of different sizes by percentage", () => {
    const tested = run(5, { unseen: { correct: 47, total: 50 } }); // 94%
    const live = run(4, { unseen: { correct: 188, total: 200 } }); // 94%
    expect(state(releaseGates(tested, live), "no_drop")).toBe("pass");
  });

  test("no live version: the no-drop gate is not measured, the other two still count", () => {
    const gates = releaseGates(
      run(5, { unseen: { correct: 95, total: 100 }, human: { correct: 3, total: 5 } }),
      undefined,
    );
    expect(state(gates, "no_drop")).toBe("unknown");
    expect(state(gates, "unseen")).toBe("pass");
    expect(state(gates, "corrections")).toBe("fail");
  });

  test("no drop: a run is never compared with itself", () => {
    const same = run(5);
    expect(state(releaseGates(same, same), "no_drop")).toBe("unknown");
  });

  test("no tested run: nothing is claimed", () => {
    const gates = releaseGates(undefined, run(4));
    expect(gates.map((g) => g.state)).toEqual(["unknown", "unknown", "unknown"]);
  });

  test("all three passing", () => {
    const gates = releaseGates(
      run(5, { unseen: { correct: 95, total: 100 }, human: { correct: 50, total: 60 } }),
      run(4, { unseen: { correct: 93, total: 100 } }),
    );
    expect(gates.map((g) => g.state)).toEqual(["pass", "pass", "pass"]);
  });
});

test.describe("overfitting", () => {
  const good = { practice: { correct: 90, total: 100 }, unseen: { correct: 95, total: 100 } };

  test("unseen falls while practice rises: a warning for the later version", () => {
    const found = overfitting([
      run(4, good),
      run(5, { practice: { correct: 94, total: 100 }, unseen: { correct: 91, total: 100 } }),
    ]);
    expect(found).not.toBeNull();
    expect(found!.version).toBe(5);
    expect(found!.message.length).toBeGreaterThan(10);
  });

  test("the order of the input does not matter, the version does", () => {
    const older = run(4, good);
    const newer = run(5, {
      practice: { correct: 94, total: 100 },
      unseen: { correct: 91, total: 100 },
    });
    expect(overfitting([older, newer])?.version).toBe(5);
    expect(overfitting([newer, older])?.version).toBe(5);
  });

  test("compares by version, not by date", () => {
    // The v5 run was saved first (older date) and the v4 run later: still v4 -> v5.
    const v5 = run(5, {
      practice: { correct: 94, total: 100 },
      unseen: { correct: 91, total: 100 },
    });
    const v4 = run(4, good);
    expect(new Date(v5.at).getTime()).toBeLessThan(new Date(v4.at).getTime());
    expect(overfitting([v4, v5])?.version).toBe(5);
  });

  test("both scores falling is not overfitting", () => {
    expect(
      overfitting([
        run(4, good),
        run(5, { practice: { correct: 85, total: 100 }, unseen: { correct: 90, total: 100 } }),
      ]),
    ).toBeNull();
  });

  test("both scores rising is not overfitting", () => {
    expect(
      overfitting([
        run(4, good),
        run(5, { practice: { correct: 95, total: 100 }, unseen: { correct: 97, total: 100 } }),
      ]),
    ).toBeNull();
  });

  test("unseen falling with practice unchanged is not overfitting (ties are ignored)", () => {
    expect(
      overfitting([
        run(4, good),
        run(5, { practice: { correct: 90, total: 100 }, unseen: { correct: 90, total: 100 } }),
      ]),
    ).toBeNull();
  });

  test("practice rising with unseen unchanged is not overfitting", () => {
    expect(
      overfitting([
        run(4, good),
        run(5, { practice: { correct: 95, total: 100 }, unseen: { correct: 95, total: 100 } }),
      ]),
    ).toBeNull();
  });

  test("scores are compared as percentages, not as counts", () => {
    // Unseen 190/200 = 95% is the same as 95/100: not a fall. Practice rises.
    expect(
      overfitting([
        run(4, good),
        run(5, { practice: { correct: 190, total: 200 }, unseen: { correct: 190, total: 200 } }),
      ]),
    ).toBeNull();
  });

  test("one run, no runs: nothing to compare", () => {
    expect(overfitting([run(5)])).toBeNull();
    expect(overfitting([])).toBeNull();
  });

  test("runs with no prompt version are ignored", () => {
    const noVersion = run(null, {
      practice: { correct: 99, total: 100 },
      unseen: { correct: 50, total: 100 },
    });
    expect(overfitting([run(4, good), noVersion])).toBeNull();
    expect(overfitting([noVersion])).toBeNull();
  });

  test("several cases: the newest version is reported", () => {
    const v3 = run(3, {
      practice: { correct: 80, total: 100 },
      unseen: { correct: 96, total: 100 },
    });
    const v4 = run(4, {
      practice: { correct: 85, total: 100 },
      unseen: { correct: 94, total: 100 },
    });
    const v5 = run(5, {
      practice: { correct: 90, total: 100 },
      unseen: { correct: 92, total: 100 },
    });
    expect(overfitting([v5, v4, v3])?.version).toBe(5);
  });

  test("an older case does not flag a newer version that recovered", () => {
    const v3 = run(3, {
      practice: { correct: 80, total: 100 },
      unseen: { correct: 96, total: 100 },
    });
    const v4 = run(4, {
      practice: { correct: 85, total: 100 },
      unseen: { correct: 94, total: 100 },
    });
    const v5 = run(5, {
      practice: { correct: 90, total: 100 },
      unseen: { correct: 97, total: 100 },
    });
    const found = overfitting([v5, v4, v3]);
    expect(found?.version).toBe(4);
  });
});
