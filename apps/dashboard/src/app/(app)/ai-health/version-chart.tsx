import type { Schemas } from "@/api/client";

import { UNSEEN_TARGET, scoreText } from "./gates";

type Run = Schemas["EvalRun"];
type Score = Schemas["EvalScore"];
type Kind = "held_out" | "synthetic" | "human";
export type VersionRun = Run & { prompt_version: number };

export const TREND_HINT = "Run the accuracy check again to see a trend.";

export const SERIES: { key: Kind; title: string }[] = [
  { key: "held_out", title: "Unseen" },
  { key: "synthetic", title: "Practice" },
  { key: "human", title: "Corrections" },
];

// One look per line, so the chart never depends on colour alone.
export const LOOKS: Record<Kind, { dash?: string; stroke: string; fill: string }> = {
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
const TICKS = [50, 60, 70, 80, 90, 100];

export const percentOf = (score: Score): number | null =>
  score.total > 0 ? Math.round((100 * score.correct) / score.total) : null;

export function Marker({ kind, x, y }: { kind: Kind; x: number; y: number }) {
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
export function latestPerVersion(runs: Run[]): VersionRun[] {
  const seen = new Map<number, VersionRun>();
  for (const run of runs) {
    if (run.prompt_version == null || seen.has(run.prompt_version)) continue;
    seen.set(run.prompt_version, { ...run, prompt_version: run.prompt_version });
  }
  return [...seen.values()].sort((a, b) => a.prompt_version - b.prompt_version);
}

export function Chart({
  versions,
  live,
  tested,
}: {
  versions: VersionRun[];
  live: number | null;
  tested: number | null;
}) {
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
  const testedIndex = versions.findIndex((v) => v.prompt_version === tested && tested !== live);
  const half = (W - LEFT - RIGHT) / (versions.length - 1) / 2;
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label={label}
      className="block h-auto w-full max-w-[640px]"
    >
      {testedIndex >= 0 && (
        <rect
          data-testid="tested-highlight"
          x={Math.max(LEFT, x(testedIndex) - half)}
          y={TOP - 6}
          width={Math.min(half * 2, W - RIGHT - Math.max(LEFT, x(testedIndex) - half))}
          height={H - BOTTOM - TOP + 12}
          rx={6}
          className="fill-blue-pale"
        />
      )}
      {TICKS.map((tick) => (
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
        fontSize={11}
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
              <g key={p.i}>
                <Marker kind={key} x={x(p.i)} y={y(p.pct)} />
                <text
                  x={x(p.i)}
                  y={key === "held_out" ? y(p.pct) - 9 : y(p.pct) + 17}
                  textAnchor="middle"
                  fontSize={10}
                  fontWeight={600}
                  className={look.fill}
                >
                  {p.pct}
                </text>
              </g>
            ))}
          </g>
        );
      })}
      {versions.map((run, i) => {
        const v = run.prompt_version;
        const isTested = i === testedIndex;
        if (!(i % step === 0 || i === versions.length - 1 || v === live || isTested)) return null;
        return (
          <text
            key={run.id}
            data-testid={`x-label-v${v}`}
            x={x(i)}
            y={H - BOTTOM + 18}
            textAnchor="middle"
            fontSize={12}
            className={v === live ? "fill-ink font-semibold" : "fill-muted"}
          >
            {isTested ? (
              <>
                <tspan x={x(i)} dy={-9} fontSize={10}>
                  tested, not live
                </tspan>
                <tspan x={x(i)} dy={21}>{`v${v}`}</tspan>
              </>
            ) : v === live ? (
              `v${v} · LIVE`
            ) : (
              `v${v}`
            )}
          </text>
        );
      })}
    </svg>
  );
}
