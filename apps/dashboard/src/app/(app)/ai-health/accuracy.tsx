"use client";

import { useQuery } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "@/api/client";
import { Card, Chip, DataTable, H2, Loadable, StatTile } from "@/components/ui/basics";
import { formatTime } from "@/lib/format";

type Run = Schemas["EvalRun"];
type Score = Schemas["EvalScore"];
type Kind = "human" | "synthetic" | "held_out";

const SMALL_SAMPLE = 20;
const TREND_HINT = "Run the accuracy check again to see a trend.";

const KINDS: { key: Kind; title: string; short: string }[] = [
  { key: "human", title: "Your corrections", short: "Corrections" },
  { key: "synthetic", title: "Practice emails", short: "Practice" },
  { key: "held_out", title: "Unseen practice emails", short: "Unseen practice" },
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

// One look per line, so the chart never depends on colour alone.
const LOOKS: Record<Kind, { dash?: string; stroke: string; fill: string }> = {
  human: { stroke: "stroke-orange-text", fill: "fill-orange-text" },
  synthetic: { dash: "6 4", stroke: "stroke-blue", fill: "fill-blue" },
  held_out: { dash: "2 3", stroke: "stroke-green-text", fill: "fill-green-text" },
};

const W = 400;
const H = 220;
const LEFT = 36;
const RIGHT = 14;
const TOP = 14;
const BOTTOM = 40;

function Marker({ kind, x, y }: { kind: Kind; x: number; y: number }) {
  const look = LOOKS[kind];
  if (kind === "human") return <circle cx={x} cy={y} r={4} className={look.fill} />;
  if (kind === "synthetic") {
    return <rect x={x - 3.5} y={y - 3.5} width={7} height={7} className={look.fill} />;
  }
  return (
    <polygon points={`${x},${y - 5} ${x + 5},${y + 4} ${x - 5},${y + 4}`} className={look.fill} />
  );
}

function Trend({ newest, runs }: { newest: Run; runs: Run[] }) {
  const ordered = [...runs].reverse(); // oldest to newest
  const x = (i: number) =>
    ordered.length === 1
      ? (LEFT + W - RIGHT) / 2
      : LEFT + (i * (W - LEFT - RIGHT)) / (ordered.length - 1);
  const y = (pct: number) => TOP + ((100 - pct) * (H - TOP - BOTTOM)) / 100;
  const summary = KINDS.map(({ key, title }) => {
    const pct = percentOf(newest[key]);
    return `${title.toLowerCase()} ${pct === null ? "no data" : `${pct}%`}`;
  }).join(", ");
  const label =
    `Accuracy trend over ${ordered.length} checks, from ${formatTime((ordered[0] ?? newest).at)} ` +
    `to ${formatTime(newest.at)}. Latest: ${summary}.`;
  const step = Math.ceil(ordered.length / 6);
  return (
    <div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={label}
        className="block h-auto w-full max-w-[640px]"
      >
        {[0, 50, 100].map((tick) => (
          <g key={tick}>
            <line
              x1={LEFT}
              x2={W - RIGHT}
              y1={y(tick)}
              y2={y(tick)}
              className="stroke-line"
              strokeWidth={1}
            />
            <text
              x={LEFT - 6}
              y={y(tick) + 4}
              textAnchor="end"
              fontSize={12}
              className="fill-muted"
            >
              {tick}%
            </text>
          </g>
        ))}
        {KINDS.map(({ key }) => {
          const look = LOOKS[key];
          const points = ordered
            .map((run, i) => ({ pct: percentOf(run[key]), i }))
            .filter((p): p is { pct: number; i: number } => p.pct !== null);
          return (
            <g key={key}>
              <polyline
                points={points.map((p) => `${x(p.i)},${y(p.pct)}`).join(" ")}
                fill="none"
                strokeWidth={2}
                strokeDasharray={look.dash}
                className={look.stroke}
              />
              {points.map((p) => (
                <Marker key={p.i} kind={key} x={x(p.i)} y={y(p.pct)} />
              ))}
            </g>
          );
        })}
        {ordered.map((run, i) =>
          i % step === 0 || i === ordered.length - 1 ? (
            <text
              key={run.id}
              x={x(i)}
              y={H - BOTTOM + 18}
              textAnchor="middle"
              fontSize={12}
              className="fill-muted"
            >
              {run.prompt_version === null ? "–" : `v${run.prompt_version}`}
            </text>
          ) : null,
        )}
        <text
          x={(LEFT + W - RIGHT) / 2}
          y={H - 4}
          textAnchor="middle"
          fontSize={12}
          className="fill-muted"
        >
          Prompt version of each check, oldest to newest
        </text>
      </svg>
      <ul className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-muted" aria-hidden="true">
        {KINDS.map(({ key, short }) => (
          <li key={key} className="flex items-center gap-2">
            <svg width={34} height={12} viewBox="0 0 34 12">
              <line
                x1={0}
                x2={34}
                y1={6}
                y2={6}
                strokeWidth={2}
                strokeDasharray={LOOKS[key].dash}
                className={LOOKS[key].stroke}
              />
              <Marker kind={key} x={17} y={6} />
            </svg>
            {short}
          </li>
        ))}
      </ul>
      <div className="sr-only">
        <table aria-label="Accuracy over time">
          <thead>
            <tr>
              <th scope="col">Check</th>
              <th scope="col">Prompt version</th>
              {KINDS.map(({ key, title }) => (
                <th key={key} scope="col">
                  {title} score
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr key={run.id}>
                <th scope="row">{formatTime(run.at)}</th>
                <td>{run.prompt_version ?? "none"}</td>
                {KINDS.map(({ key }) => {
                  const pct = percentOf(run[key]);
                  return <td key={key}>{pct === null ? "No data" : `${pct}%`}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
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
            <Card className="p-5">
              <h3 className="mb-3 text-[15px] font-semibold">How accuracy changed over time</h3>
              {runs.length < 2 ? (
                <p className="text-sm text-muted">{TREND_HINT}</p>
              ) : (
                <Trend newest={runs[0]!} runs={runs} />
              )}
            </Card>
            {runs[0] && <Mistakes latest={runs[0]} previous={runs[1]} />}
          </>
        )}
      </Loadable>
    </section>
  );
}
