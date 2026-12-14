"use client";

import { useQuery } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "@/api/client";
import { Card, Chip, H2, Loadable, cx } from "@/components/ui/basics";

import { releaseGates, scoreText, type Gate, type GateState } from "./gates";

type Run = Schemas["EvalRun"];
type Score = Schemas["EvalScore"];
type Call = Schemas["AiOps"]["recent_calls"][number];

const SMALL_SAMPLE = 20;

const STATE: Record<GateState, { word: string; icon: string; className: string }> = {
  pass: { word: "Passed", icon: "✓", className: "text-green-text" },
  fail: { word: "Failed", icon: "✗", className: "text-red-text" },
  unknown: { word: "Not measured yet", icon: "–", className: "text-muted" },
};

/** The live version is the one on the newest classify call of the last 24 hours. */
function liveVersion(calls: Call[]): number | null {
  const newest = calls
    .filter((c) => c.prompt === "classify")
    .sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime())[0];
  return newest?.prompt_version ?? null;
}

function ScoreCard({
  id,
  title,
  score,
  testData,
  main,
  note,
}: {
  id: string;
  title: string;
  score: Score | undefined;
  testData?: boolean;
  main?: boolean;
  note?: string;
}) {
  const shown = score && score.total > 0 ? score : undefined;
  return (
    <div
      data-testid={id}
      className={cx(
        "min-w-0 rounded-card border border-line bg-surface p-5",
        main && "border-line-strong py-7 sm:col-span-2 lg:col-span-1",
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-semibold tracking-[0.1em] text-muted uppercase">{title}</h3>
        {testData && shown && <Chip>Test data</Chip>}
      </div>
      {shown ? (
        <>
          <p
            className={cx(
              "mt-2 mb-1 font-display leading-tight font-bold tracking-[-0.02em]",
              main ? "text-[56px]" : "text-[34px]",
            )}
          >
            {scoreText(shown)}
          </p>
          <p className="text-[13px] text-muted">
            {shown.correct} of {shown.total} emails
          </p>
          {note && <p className="mt-2 text-[13px] text-muted">{note}</p>}
          {title === "Corrections" && shown.total < SMALL_SAMPLE && (
            <p className="mt-1 text-[13px] font-semibold text-amber-text">
              Small sample: too few emails to be sure
            </p>
          )}
        </>
      ) : (
        <p className="mt-2 text-[15px] font-semibold">No data yet</p>
      )}
    </div>
  );
}

function GateRow({ gate }: { gate: Gate }) {
  const look = STATE[gate.state];
  return (
    <li className="flex gap-3 border-t border-line-soft py-3 text-[14px]">
      <span aria-hidden="true" className={cx("w-5 shrink-0 text-center font-bold", look.className)}>
        {look.icon}
      </span>
      <span className="min-w-0">
        <span className="block font-semibold">{gate.label}</span>
        <span className="block text-muted">{gate.detail}</span>
        <span className={cx("block font-semibold", look.className)}>{look.word}</span>
      </span>
    </li>
  );
}

function GoLive({ tested, live, liveRun }: { tested: Run; live: number | null; liveRun?: Run }) {
  const gates = releaseGates(tested, liveRun);
  const ready = gates.every((g) => g.state === "pass");
  const version = tested.prompt_version;
  return (
    <Card data-testid="go-live" className="min-w-0 p-5" aria-label="Release checks">
      <h3 className="font-display text-[20px] font-bold">
        {version == null ? "Should this version go live?" : `Should v${version} go live?`}
      </h3>
      <ul className="mt-2">
        {gates.map((gate) => (
          <GateRow key={gate.id} gate={gate} />
        ))}
      </ul>
      <p className="mt-1 border-t border-line-soft pt-3 text-[13px] text-muted">
        {version == null ? "Tested version not named" : `v${version} tested`}
        {" / "}
        {live === null ? "Live version not known yet" : `v${live} live`}
        {" (live = version on the latest model call in the last 24 hours)"}
      </p>
      <p
        className={cx("mt-1 text-[18px] font-bold", ready ? "text-green-text" : "text-amber-text")}
      >
        {ready ? "Ready to go live" : "Not yet"}
      </p>
    </Card>
  );
}

export function ModelEvaluation({ calls }: { calls: Call[] }) {
  const evals = useQuery({
    queryKey: ["ai-health-evals"],
    queryFn: () => unwrap(api.GET("/api/v1/ai-health/evals", { params: { query: { limit: 20 } } })),
  });
  return (
    <div className="mt-6">
      <Loadable query={evals} rows={3}>
        {({ runs }) => {
          const tested = runs[0];
          const live = liveVersion(calls);
          // Runs are newest first. The tested run is never its own live comparison.
          const liveRun =
            live === null || !tested
              ? undefined
              : runs.find((r) => r.id !== tested.id && r.prompt_version === live);
          return (
            <section aria-label="Model evaluation" className="space-y-4">
              <H2>Model evaluation</H2>
              <div className="grid items-start gap-4 sm:grid-cols-2 lg:grid-cols-[1.4fr_1fr_1fr]">
                <ScoreCard
                  id="score-unseen"
                  title="Unseen"
                  score={tested?.held_out}
                  testData
                  main
                  note="Practice emails the AI had not seen while it was being tuned."
                />
                <ScoreCard
                  id="score-practice"
                  title="Practice"
                  score={tested?.synthetic}
                  testData
                />
                <ScoreCard id="score-corrections" title="Corrections" score={tested?.human} />
                {tested && (
                  <div className="sm:col-span-2 lg:col-span-3">
                    <GoLive tested={tested} live={live} liveRun={liveRun} />
                  </div>
                )}
              </div>
            </section>
          );
        }}
      </Loadable>
    </div>
  );
}
