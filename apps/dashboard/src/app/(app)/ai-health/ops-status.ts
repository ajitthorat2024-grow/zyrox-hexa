/** Targets for the Ops tiles (business thresholds taken from the approved AI Health design). */
export const TARGETS = { settled: 0.8, p95Ms: 10_000, failed: 0.02, cost: 0.25 } as const;

export const STATUS_WORDS = {
  on: "On target",
  close: "Close to limit",
  off: "Off target",
} as const;

export type TileKind = "settled" | "p95" | "failed" | "cost";
export type TileStatus = "on" | "close" | "off" | "none";

/**
 * "Close to limit" rule: the value still meets the target but is within 10% of it
 * (for example 9.4 s against 10 s, or 76% against 80%). Past that band on the wrong side it is "off".
 */
export const CLOSE_BAND = 0.1;

export function tileStatus(kind: TileKind, value: number | null | undefined): TileStatus {
  if (value === null || value === undefined) return "none";
  if (kind === "settled") {
    if (value >= TARGETS.settled) return "on";
    return value >= TARGETS.settled * (1 - CLOSE_BAND) ? "close" : "off";
  }
  const target = kind === "p95" ? TARGETS.p95Ms : kind === "failed" ? TARGETS.failed : TARGETS.cost;
  if (value > target) return "off";
  return value >= target * (1 - CLOSE_BAND) ? "close" : "on";
}

export type StepStatus = "ok" | "watch" | "slow";

/** A pipeline step: OK within its p95 target, Watch up to 10% over it, Slow beyond that. */
export function stepStatus(p95Ms: number, targetMs: number): StepStatus {
  if (p95Ms <= targetMs) return "ok";
  return p95Ms <= targetMs * (1 + CLOSE_BAND) ? "watch" : "slow";
}
