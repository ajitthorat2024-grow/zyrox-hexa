import { TriangleAlert } from "lucide-react";

import type { Schemas } from "@/api/client";
import { Card } from "@/components/ui/basics";

import { UNSEEN_TARGET, overfitting, scoreText } from "./gates";

type Run = Schemas["EvalRun"];
type Score = Schemas["EvalScore"];
type Kind = "held_out" | "synthetic" | "human";

const TREND_HINT = "Run the accuracy check again to see a trend.";

const SERIES: { key: Kind; title: string }[] = [
  { key: "held_out", title: "Unseen" },
  { key: "synthetic", title: "Practice" },
  { key: "human", title: "Corrections" },
];

// One look per line, so the chart never depends on colour alone.
const LOOKS: Record<Kind, { dash?: string; stroke: string; fill: string }> = {
  human: { stroke: "stroke-orange-text", fill: "fill-orange-text" },
  synthetic: { dash: "6 4", stroke: "stroke-blue", fill: "fill-blue" },
  held_out: { dash: "2 3", stroke: "stroke-green-text", fill: "fill-green-text" },
};

const W = 400;
const H = 230;
const LEFT = 40;
const RIGHT = 14;
const TOP = 16;
const BOTTOM = 44;
const FLOOR = 50;

const percentOf = (score: Score): number | null =>
  score.total > 0 ? Math.round((100 * score.correct) / score.total) : null;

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

/** The newest saved check of each prompt version, oldest version first. */
function latestPerVersion(runs: Run[]): (Run & { prompt_version: number })[] {
  const seen = new Map<number, Run & { prompt_version: number }>();
  for (const run of runs) {
    if (run.prompt_version == null || seen.has(run.prompt_version)) continue;
    seen.set(run.prompt_version, { ...run, prompt_version: run.prompt_version });
  }
  return [...seen.values()].sort((a, b) => a.prompt_version - b.prompt_version);
}

function Chart({ versions }: { versions: (Run & { prompt_version: number })[] }) {
  const x = (i: number) => LEFT + (i * (W - LEFT - RIGHT)) / (versions.length - 1);
  const y = (pct: number) =>
    TOP + ((100 - Math.max(pct, FLOOR)) * (H - TOP - BOTTOM)) / (100 - FLOOR);
  const newest = versions[versions.length - 1]!;
  const summary = SERIES.map(({ key, title }) => {
    const score = newest[key];
    return `${title.toLowerCase()} ${score.total > 0 ? scoreText(score) : "no data"}`;
  }).join(", ");
  const label =
    `Accuracy by prompt version, from v${versions[0]!.prompt_version} to v${newest.prompt_version}. ` +
    `Latest: ${summary}. Target ${UNSEEN_TARGET}% on unseen emails.`;
  const step = Math.ceil(versions.length / 6);
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label={label}
      className="block h-auto w-full max-w-[640px]"
    >
      {[50, 75, 100].map((tick) => (
        <g key={tick}>
          <line
            x1={LEFT}
            x2={W - RIGHT}
            y1={y(tick)}
            y2={y(tick)}
            className="stroke-line"
            strokeWidth={1}
          />
          <text x={LEFT - 6} y={y(tick) + 4} textAnchor="end" fontSize={12} className="fill-muted">
            {tick}%
          </text>
        </g>
      ))}
      <line
        data-testid="target-line"
        x1={LEFT}
        x2={W - RIGHT}
        y1={y(UNSEEN_TARGET)}
        y2={y(UNSEEN_TARGET)}
        strokeWidth={1.5}
        strokeDasharray="8 4"
        className="stroke-ink-2"
      />
      <text
        x={W - RIGHT}
        y={y(UNSEEN_TARGET) - 4}
        textAnchor="end"
        fontSize={12}
        className="fill-ink-2"
      >
        Target {UNSEEN_TARGET}%
      </text>
      {SERIES.map(({ key }) => {
        const look = LOOKS[key];
        const points = versions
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
      {versions.map((run, i) =>
        i % step === 0 || i === versions.length - 1 ? (
          <text
            key={run.id}
            x={x(i)}
            y={H - BOTTOM + 18}
            textAnchor="middle"
            fontSize={12}
            className="fill-muted"
          >
            {`v${run.prompt_version}`}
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
        Prompt version, oldest to newest
      </text>
    </svg>
  );
}

export function AccuracyByVersion({ runs }: { runs: Run[] }) {
  const versions = latestPerVersion(runs);
  const warning = overfitting(runs);
  return (
    <Card className="p-5">
      <h3 className="mb-3 text-[15px] font-semibold">Accuracy by prompt version</h3>
      {versions.length < 2 ? (
        <p className="text-sm text-muted">{TREND_HINT}</p>
      ) : (
        <div>
          <Chart versions={versions} />
          <ul
            className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-muted"
            aria-hidden="true"
          >
            {SERIES.map(({ key, title }) => (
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
                {title}
              </li>
            ))}
          </ul>
          {warning && (
            <p className="mt-3 flex gap-2 text-[14px] font-semibold text-amber-text">
              <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span>{warning.message}</span>
            </p>
          )}
          <div className="sr-only">
            <table aria-label="Accuracy over time by prompt version">
              <thead>
                <tr>
                  <th scope="col">Prompt version</th>
                  {SERIES.map(({ key, title }) => (
                    <th key={key} scope="col">
                      {title} score
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {versions.map((run) => (
                  <tr key={run.id}>
                    <th scope="row">{run.prompt_version} </th>
                    {SERIES.map(({ key }) => {
                      const score = run[key];
                      return <td key={key}>{score.total > 0 ? scoreText(score) : "No data"}</td>;
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Card>
  );
}
