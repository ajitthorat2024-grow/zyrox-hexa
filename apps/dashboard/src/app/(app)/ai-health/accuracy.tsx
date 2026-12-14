"use client";

import { useQuery } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "@/api/client";
import { Card, Chip, DataTable, H2, Loadable, StatTile } from "@/components/ui/basics";
import { formatTime } from "@/lib/format";

import { AccuracyByVersion } from "./version-chart";

type Run = Schemas["EvalRun"];
type Score = Schemas["EvalScore"];
type Kind = "human" | "synthetic" | "held_out";

const SMALL_SAMPLE = 20;

const KINDS: { key: Kind; title: string }[] = [
  { key: "human", title: "Your corrections" },
  { key: "synthetic", title: "Practice emails" },
  { key: "held_out", title: "Unseen practice emails" },
];

const percentOf = (score: Score): number | null =>
  score.total > 0 ? Math.round((100 * score.correct) / score.total) : null;

function pointsText(change: number): string {
  if (change === 0) return "no change";
  const points = Math.abs(change);
  return `${change > 0 ? "up" : "down"} ${points} point${points === 1 ? "" : "s"}`;
}

function ScoreCard({ kind, title, runs }: { kind: Kind; title: string; runs: Run[] }) {
  const latest = runs[0];
  const score = latest?.[kind];
  const now = score ? percentOf(score) : null;
  if (!score || now === null) return <StatTile label={title} value="No data yet" />;
  const before = runs[1] ? percentOf(runs[1][kind]) : null;
  return (
    <StatTile
      label={title}
      value={`${now}%`}
      note={
        <>
          <span className="block">
            {score.correct} of {score.total} emails
          </span>
          <span className="block">
            {before === null ? "First check" : `Since the last check: ${pointsText(now - before)}`}
          </span>
          {kind === "human" && score.total < SMALL_SAMPLE && (
            <span className="block font-semibold text-amber-text">
              Small sample: too few emails to be sure
            </span>
          )}
        </>
      }
    />
  );
}

function changeText(run: Run, previous: Run | undefined, label: string, predicted: string) {
  if (!previous) return "First check";
  const before = previous.top_mistakes.find((m) => m.label === label && m.predicted === predicted);
  const now = run.top_mistakes.find((m) => m.label === label && m.predicted === predicted);
  if (!before) return "New";
  const change = (now?.count ?? 0) - before.count;
  if (change === 0) return "No change";
  return `${change > 0 ? "Up" : "Down"} ${Math.abs(change)}`;
}

function Mistakes({ latest, previous }: { latest: Run; previous?: Run }) {
  const rows = latest.top_mistakes.slice(0, 5);
  if (rows.length === 0) return <p className="text-sm text-muted">No mistakes in the last check</p>;
  return (
    <Card>
      <DataTable
        label="Top mistakes"
        columns={["Real topic", "AI said", "Times", "Change since last run"]}
        minWidth={420}
      >
        {rows.map((m) => (
          <tr key={`${m.label}>${m.predicted}`}>
            <td>{m.label}</td>
            <td>{m.predicted}</td>
            <td>{m.count}</td>
            <td>{changeText(latest, previous, m.label, m.predicted)}</td>
          </tr>
        ))}
      </DataTable>
    </Card>
  );
}

export function AccuracyChecks() {
  const evals = useQuery({
    queryKey: ["ai-health-evals"],
    queryFn: () => unwrap(api.GET("/api/v1/ai-health/evals", { params: { query: { limit: 20 } } })),
  });
  return (
    <section aria-labelledby="accuracy-title" className="mt-6 space-y-4">
      <H2 id="accuracy-title">Accuracy checks</H2>
      <Loadable query={evals} rows={3}>
        {({ runs }) => (
          <>
            {runs[0] && (
              <p className="flex flex-wrap items-center gap-2 text-sm text-muted">
                <span>
                  Latest check: {formatTime(runs[0].at)}
                  {runs[0].model ? `, model ${runs[0].model}` : ""}
                  {runs[0].prompt_version === null
                    ? ", no AI step used"
                    : `, prompt version ${runs[0].prompt_version}`}
                </span>
                {runs[0].backfilled && <Chip>Added from earlier results</Chip>}
              </p>
            )}
            <div className="grid grid-cols-[repeat(auto-fit,minmax(190px,1fr))] gap-4">
              {KINDS.map(({ key, title }) => (
                <ScoreCard key={key} kind={key} title={title} runs={runs} />
              ))}
            </div>
            <AccuracyByVersion runs={runs} />
            {runs[0] && <Mistakes latest={runs[0]} previous={runs[1]} />}
          </>
        )}
      </Loadable>
    </section>
  );
}
