import type { Schemas } from "../../../api/client";

type Run = Schemas["EvalRun"];
type Score = Schemas["EvalScore"];

export const UNSEEN_TARGET = 90;
export const MIN_CORRECTIONS = 50;

export type GateState = "pass" | "fail" | "unknown";
export type Gate = {
  id: "unseen" | "no_drop" | "corrections";
  label: string;
  state: GateState;
  detail: string;
};

const hasEmails = (score: Score) => score.total > 0;

/** The newest run that scored at least one email in any split (runs are newest first). */
export function newestScoredRun(runs: Run[]): Run | undefined {
  return runs.find((run) => [run.held_out, run.synthetic, run.human].some(hasEmails));
}
const percentText = (score: Score) => `${((100 * score.correct) / score.total).toFixed(1)}%`;

/** Whole percent, but one decimal when rounding would show the target (90%) on a score below it. */
export function scoreText(score: Score): string {
  const exact = (100 * score.correct) / score.total;
  const below = score.correct * 100 < UNSEEN_TARGET * score.total;
  return below && Math.round(exact) >= UNSEEN_TARGET
    ? `${exact.toFixed(1)}%`
    : `${Math.round(exact)}%`;
}

const LIVE_NOTE = "Live is the version on the latest model call in the last 24 hours.";

/** Sign of (a % - b %), worked out with whole numbers so nothing is rounded. */
const compare = (a: Score, b: Score) => Math.sign(a.correct * b.total - b.correct * a.total);

function unseenGate(tested: Run | undefined): Gate {
  const label = `Unseen score is at least ${UNSEEN_TARGET}%`;
  const score = tested?.held_out;
  if (!score || !hasEmails(score)) {
    return { id: "unseen", label, state: "unknown", detail: "No unseen emails were checked." };
  }
  const pass = score.correct * 100 >= UNSEEN_TARGET * score.total;
  return {
    id: "unseen",
    label,
    state: pass ? "pass" : "fail",
    detail: `${percentText(score)} on ${score.total} unseen emails.`,
  };
}

function noDropGate(tested: Run | undefined, live: Run | undefined): Gate {
  const label = "No drop on unseen emails against the live version";
  const now = tested?.held_out;
  const before = live?.held_out;
  // The same saved check cannot be compared with itself.
  if (!now || !before || tested?.id === live?.id || !hasEmails(now) || !hasEmails(before)) {
    return {
      id: "no_drop",
      label,
      state: "unknown",
      detail: `There is no separate saved check of the live version to compare with. ${LIVE_NOTE}`,
    };
  }
  return {
    id: "no_drop",
    label,
    state: compare(now, before) >= 0 ? "pass" : "fail",
    detail: `${percentText(now)} now, ${percentText(before)} on the live version. ${LIVE_NOTE}`,
  };
}

function correctionsGate(tested: Run | undefined): Gate {
  const label = `At least ${MIN_CORRECTIONS} corrections checked`;
  if (!tested) {
    return { id: "corrections", label, state: "unknown", detail: "No check has run yet." };
  }
  const total = tested.human.total;
  return {
    id: "corrections",
    label,
    state: total >= MIN_CORRECTIONS ? "pass" : "fail",
    detail: `${total} ${total === 1 ? "correction" : "corrections"} checked.`,
  };
}

/** The three checks a new prompt version must pass before it goes live. */
export function releaseGates(tested: Run | undefined, live: Run | undefined): Gate[] {
  return [unseenGate(tested), noDropGate(tested, live), correctionsGate(tested)];
}

/** Unseen score down while the practice score is up, compared version by version. */
export function overfitting(runs: Run[]): { version: number; message: string } | null {
  const newestPerVersion = new Map<number, Run>();
  for (const run of runs) {
    if (run.prompt_version == null) continue;
    const kept = newestPerVersion.get(run.prompt_version);
    if (!kept || new Date(run.at) > new Date(kept.at))
      newestPerVersion.set(run.prompt_version, run);
  }
  const ordered = [...newestPerVersion.entries()].sort((a, b) => a[0] - b[0]);
  for (let i = ordered.length - 1; i > 0; i--) {
    const [version, now] = ordered[i]!;
    const before = ordered[i - 1]![1];
    const measured = [now.held_out, now.synthetic, before.held_out, before.synthetic].every(
      hasEmails,
    );
    if (measured && compare(now.held_out, before.held_out) < 0) {
      if (compare(now.synthetic, before.synthetic) > 0) {
        return {
          version,
          message:
            `Possible overfitting at v${version}: the practice score went up but the unseen ` +
            "score went down. The AI may be learning the practice emails, not the topics.",
        };
      }
    }
  }
  return null;
}
