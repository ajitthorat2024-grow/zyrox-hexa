/**
 * AI Health, Ops tab: the pure rule that turns a value and its target into a status word
 * (same pattern as gates.spec.ts: plain functions run inside Playwright, no browser page).
 * Spec: .claude/reports/ai-health-match-plan.md (acceptance 11) and docs/design/ai-health-redesign.png.
 *
 * CONTRACT: new file apps/dashboard/src/app/(app)/ai-health/ops-status.ts exports
 *   tileStatus(kind, value) -> "on" | "close" | "off" | "none"
 *     kind "settled": value is a fraction 0..1, target >= 0.80 (higher is better).
 *     kind "p95":     value is milliseconds, target <= 10 000 ms (lower is better).
 *     kind "failed":  value is a fraction 0..1, target <= 0.02 (lower is better).
 *     kind "cost":    value is rupees per email, target <= 0.25 (lower is better).
 *     null or undefined value: "none" (nothing measured, so no status is claimed).
 *   For lower-is-better kinds: "on" when clearly under the target, "close" when under or at the
 *   target but near it, "off" when over it. For "settled": "on" at or above the target, "off"
 *   when clearly below it. The tests only use values far from the edges (the exact width of the
 *   "close" band is a business choice, flagged to Ajit); the design shows 84% on, 9.4 s close,
 *   1% on, Rs 0.04 on.
 *   STATUS_WORDS = { on: "On target", close: "Close to limit", off: "Off target" } : words, so
 *   colour is never the only signal. TARGETS = { settled: 0.8, p95Ms: 10000, failed: 0.02,
 *   cost: 0.25 }.
 */
import { expect, test } from "@playwright/test";

type Kind = "settled" | "p95" | "failed" | "cost";
type Status = "on" | "close" | "off" | "none";
type OpsStatus = {
  STATUS_WORDS: Record<string, string>;
  TARGETS: { settled: number; p95Ms: number; failed: number; cost: number };
  tileStatus: (kind: Kind, value: number | null | undefined) => Status;
};

// Loaded at run time (not a static import) so the project still type-checks, and the dashboard
// still builds, before the coder adds the module. Until then these tests fail with "cannot find".
const MODULE = "../src/app/(app)/ai-health/ops-status";
const load = async () => (await import(MODULE)) as OpsStatus;

test("the targets are the ones in the design", async () => {
  const { TARGETS } = await load();
  expect(TARGETS.settled).toBe(0.8);
  expect(TARGETS.p95Ms).toBe(10_000);
  expect(TARGETS.failed).toBe(0.02);
  expect(TARGETS.cost).toBe(0.25);
});

test("the status words are plain English", async () => {
  const { STATUS_WORDS } = await load();
  expect(STATUS_WORDS).toEqual({ on: "On target", close: "Close to limit", off: "Off target" });
});

test("settled without a person: 84% and 95% are on target, 50% is off target", async () => {
  const { tileStatus } = await load();
  expect(tileStatus("settled", 0.84)).toBe("on");
  expect(tileStatus("settled", 0.95)).toBe("on");
  expect(tileStatus("settled", 0.5)).toBe("off");
  expect(tileStatus("settled", 0)).toBe("off");
});

test("slowest 5%: 4 s is on target, 9.4 s is close to the limit, 15 s is off target", async () => {
  const { tileStatus } = await load();
  expect(tileStatus("p95", 4000)).toBe("on");
  expect(tileStatus("p95", 9400)).toBe("close");
  expect(tileStatus("p95", 15_000)).toBe("off");
});

test("failed model calls: 0% and 1% are on target, 8% is off target", async () => {
  const { tileStatus } = await load();
  expect(tileStatus("failed", 0)).toBe("on");
  expect(tileStatus("failed", 0.01)).toBe("on");
  expect(tileStatus("failed", 0.08)).toBe("off");
});

test("cost per email: Rs 0.04 is on target, Rs 0.60 is off target", async () => {
  const { tileStatus } = await load();
  expect(tileStatus("cost", 0.04)).toBe("on");
  expect(tileStatus("cost", 0.6)).toBe("off");
});

test("nothing measured means no status is claimed", async () => {
  const { tileStatus } = await load();
  for (const kind of ["settled", "p95", "failed", "cost"] as const) {
    expect(tileStatus(kind, null)).toBe("none");
    expect(tileStatus(kind, undefined)).toBe("none");
  }
});
