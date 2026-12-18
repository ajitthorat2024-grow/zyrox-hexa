"use client";

import type { Schemas } from "@/api/client";
import { Card, Chip, cx } from "@/components/ui/basics";
import { formatRunDate } from "@/lib/format";
import { useSampleMode } from "@/lib/sample";

import { AccuracyChecks } from "./accuracy";
import {
  MIN_CORRECTIONS,
  UNSEEN_TARGET,
  newestScoredRun,
  releaseGates,
  scoreText,
  type Gate,
} from "./gates";

type Run = Schemas["EvalRun"];
type Score = Schemas["EvalScore"];
type Call = Schemas["AiOps"]["recent_calls"][number];

/** The live version is the one on the newest classify call of the last 24 hours. */
export function liveVersion(calls: Call[]): number | null {
  const newest = calls
    .filter((c) => c.prompt === "classify")
    .sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime())[0];
  return newest?.prompt_version ?? null;
}

const whole = (score: Score) => Math.round((100 * score.correct) / score.total);

function ScoreCard({
  id,
  title,
  note,
  score,
  liveScore,
  live,
  bar,
  main,
  tooFew,
  hasRuns,
}: {
  id: string;
  title: string;
  note: string;
  score: Score | undefined;
  liveScore: Score | undefined;
  live: number | null;
  bar: string;
  main?: boolean;
  tooFew?: boolean;
  hasRuns: boolean;
}) {
  const shown = score && score.total > 0 ? score : undefined;
  const before = liveScore && liveScore.total > 0 ? liveScore : undefined;
  const change = shown && before && live !== null ? whole(shown) - whole(before) : null;
  const points = change === null ? 0 : Math.abs(change);
  return (
    <div
      data-testid={id}
      className="flex min-w-0 flex-col rounded-card border border-line bg-surface p-5"
    >
      <h3 className="text-xs font-semibold tracking-[0.1em] text-muted uppercase">
        {title}
        {main && (
          <span className="ml-2 text-orange-text">
            <span aria-hidden="true">★ </span>Main score
          </span>
        )}
      </h3>
      {shown ? (
        <>
          <p className="mt-2 mb-1 font-display text-[40px] leading-tight font-bold tracking-[-0.02em]">
            {scoreText(shown)}
          </p>
          <p className="text-[13px] text-muted">
            {`${shown.correct} of ${shown.total} correct · ${note}`}
          </p>
          {change !== null && (
            <p
              className={cx(
                "mt-2 font-mono text-[13px] font-semibold",
                change > 0 ? "text-green-text" : change < 0 ? "text-red-text" : "text-muted",
              )}
            >
              {change === 0
                ? `No change vs v${live} (${whole(before!)}%)`
                : `${change > 0 ? "▲" : "▼"} ${points} pt${points === 1 ? "" : "s"} vs v${live} (${whole(before!)}%)`}
            </p>
          )}
          <div aria-hidden="true" className="mt-auto pt-3">
            <div className="h-1.5 rounded-full bg-line-soft">
              <div
                className={cx("h-1.5 rounded-full", bar)}
                style={{ width: `${Math.min(100, whole(shown))}%` }}
              />
            </div>
          </div>
          {tooFew && shown.total < MIN_CORRECTIONS && (
            <p className="mt-3">
              <Chip tone="waiting">Too few to trust · need {MIN_CORRECTIONS}+</Chip>
            </p>
          )}
        </>
      ) : (
        <p className="mt-2 text-[15px] font-semibold">
          {hasRuns ? "Latest run has no split scores" : "No data yet"}
        </p>
      )}
    </div>
  );
}

const GATE_TEXT: Record<Gate["id"], string> = {
  unseen: `Gate: unseen ≥ ${UNSEEN_TARGET}%`,
  no_drop: "Gate: no drop on unseen",
  corrections: `Gate: corrections ≥ ${MIN_CORRECTIONS} emails`,
};

function GateLine({ gate, tested, liveRun }: { gate: Gate; tested: Run; liveRun?: Run }) {
  let extra = "";
  if (gate.id === "no_drop" && gate.state === "fail" && liveRun) {
    const drop = whole(liveRun.held_out) - whole(tested.held_out);
    if (drop > 0) extra = ` (−${drop})`;
  }
  if (gate.id === "corrections" && gate.state !== "unknown") extra = ` (${tested.human.total})`;
  const mark = gate.state === "pass" ? "✓" : gate.state === "fail" ? "✗" : "–";
  const color =
    gate.state === "pass"
      ? "text-green-text"
      : gate.state === "fail"
        ? "text-red-text"
        : "text-muted";
  return (
    <li className="text-[13px] text-ink-2">
      {GATE_TEXT[gate.id]}{" "}
      <span className={cx("font-bold", color)}>
        <span aria-hidden="true">{mark}</span>
        {extra}
        <span className={gate.state === "unknown" ? "ml-1 font-semibold" : "sr-only"}>
          {gate.state === "pass"
            ? " Passed"
            : gate.state === "fail"
              ? " Failed"
              : "Not measured yet"}
        </span>
      </span>
    </li>
  );
}

function GoLive({ tested, live, liveRun }: { tested: Run; live: number | null; liveRun?: Run }) {
  const gates = releaseGates(tested, liveRun);
  const ready = gates.every((g) => g.state === "pass");
  const version = tested.prompt_version;
  return (
    <Card data-testid="go-live" className="flex min-w-0 flex-col p-5" aria-label="Release checks">
      <h3 className="text-xs font-semibold tracking-[0.1em] text-muted uppercase">
        {version == null ? "Should this version go live?" : `Should v${version} go live?`}
      </h3>
      <p
        className={cx(
          "mt-2 font-display text-[28px] leading-tight font-bold",
          ready ? "text-green-text" : "text-amber-text",
        )}
      >
        {ready ? "Ready to go live" : "Not yet"}
      </p>
      <ul className="mt-2 space-y-1">
        {gates.map((gate) => (
          <GateLine key={gate.id} gate={gate} tested={tested} liveRun={liveRun} />
        ))}
      </ul>
      <p className="mt-3 text-[12px] text-muted">
        {version == null ? "Tested version not named" : `v${version} tested`}
        {" / "}
        {live === null ? "Live version not known yet" : `v${live} live`}
        {" (live = version on the latest model call in the last 24 hours)"}
      </p>
      {!ready && live !== null && version != null && (
        <p className="mt-2 text-[13px]">
          <strong>Keep v{live} live.</strong> Re-test v{version} on a bigger unseen set.
        </p>
      )}
    </Card>
  );
}

export function ModelEvaluation({ runs, live }: { runs: Run[]; live: number | null }) {
  const sample = useSampleMode();
  const tested = runs[0];
  // The cards show the newest run that has split scores, so an empty newest run does not blank them.
  const scored = newestScoredRun(runs);
  const scoredLive =
    live === null || !scored
      ? undefined
      : runs.find((r) => r.id !== scored.id && r.prompt_version === live);
  // The live run is the newest check of the live version, never the tested run itself.
  const liveRun =
    live === null || !tested
      ? undefined
      : runs.find((r) => r.id !== tested.id && r.prompt_version === live);
  return (
    <section
      aria-label="Model evaluation"
      className="rounded-card border border-orange-border border-l-4 border-l-orange bg-orange-wash p-5 sm:p-6"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-3">
            <h2 className="font-display text-[26px] font-bold tracking-[-0.02em]">
              Model evaluation
            </h2>
            <Chip tone="accent">EVALS</Chip>
          </div>
          <p className="mt-1 text-[14px] text-muted">
            We test the AI on emails where we already know the right answer, and count how many it
            gets right.
          </p>
        </div>
        {tested && (
          <div className="text-[12px] text-muted sm:text-right">
            <p>Last check</p>
            <p className="font-mono text-[14px] font-semibold text-ink">
              {formatRunDate(tested.at)} IST
            </p>
            <p>
              {tested.prompt_version == null
                ? "no AI step used"
                : `prompt v${tested.prompt_version}`}
              {tested.model ? ` · ${tested.model}` : ""}
              {sample ? " · 3-run agreement" : ""}
            </p>
          </div>
        )}
      </div>
      <div className="mt-4 grid items-stretch gap-4 lg:grid-cols-4">
        <ScoreCard
          id="score-unseen"
          title="Unseen emails"
          note="never used while tuning"
          score={scored?.held_out}
          liveScore={scoredLive?.held_out}
          hasRuns={runs.length > 0}
          live={live}
          bar="bg-green"
          main
        />
        <ScoreCard
          id="score-practice"
          title="Practice emails"
          note="used while tuning"
          score={scored?.synthetic}
          liveScore={scoredLive?.synthetic}
          hasRuns={runs.length > 0}
          live={live}
          bar="bg-blue"
        />
        <ScoreCard
          id="score-corrections"
          title="Your corrections"
          note="emails a person fixed"
          score={scored?.human}
          liveScore={scoredLive?.human}
          hasRuns={runs.length > 0}
          live={live}
          bar="bg-orange"
          tooFew
        />
        {tested && <GoLive tested={tested} live={live} liveRun={liveRun} />}
      </div>
      {scored && tested && scored.id !== tested.id && (
        <p data-testid="scores-from" className="mt-3 text-[12px] text-muted">
          Scores from the check on {formatRunDate(scored.at)} IST,{" "}
          {scored.prompt_version == null ? "no AI step used" : `prompt v${scored.prompt_version}`}
        </p>
      )}
      <AccuracyChecks runs={runs} live={live} />
    </section>
  );
}
