"use client";

import { TriangleAlert } from "lucide-react";

import type { Schemas } from "@/api/client";
import { Card, Chip, DataTable, EmptyState, cx } from "@/components/ui/basics";
import { formatRunDate } from "@/lib/format";
import { useSampleMode } from "@/lib/sample";

import { MIN_CORRECTIONS, UNSEEN_TARGET, overfitting, releaseGates, scoreText } from "./gates";
import {
  Chart,
  LOOKS,
  Marker,
  SERIES,
  TREND_HINT,
  latestPerVersion,
  percentOf,
  type VersionRun,
} from "./version-chart";

type Run = Schemas["EvalRun"];
type Mistake = Run["top_mistakes"][number];

const DEFINITIONS = [
  {
    key: "held_out",
    title: "Unseen",
    text: "Emails kept aside. Like a surprise exam. Best sign of real-world accuracy.",
    border: "border-green-text",
  },
  {
    key: "synthetic",
    title: "Practice",
    text: "Emails we look at while improving prompts. Like practice papers.",
    border: "border-blue",
  },
  {
    key: "human",
    title: "Corrections",
    text: "Real emails where a person fixed the AI's answer.",
    border: "border-orange-text",
  },
] as const;

function OverfittingCard({ runs, versions }: { runs: Run[]; versions: VersionRun[] }) {
  const warning = overfitting(runs);
  if (!warning) return null;
  const upTo = versions.filter((v) => v.prompt_version <= warning.version).slice(-3);
  const arrows = (key: "synthetic" | "held_out") =>
    upTo.map((v) => percentOf(v[key]) ?? "?").join(" → ");
  return (
    <div className="flex gap-3 rounded-card border border-amber-text bg-amber-pale p-4 text-[14px] text-amber-text">
      <TriangleAlert aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
      <p>
        <strong>Overfitting warning.</strong> Practice score went up ({arrows("synthetic")}) but
        unseen score went down ({arrows("held_out")}). The prompt may be learning our practice
        emails instead of real email patterns. Unseen is the score we trust.
      </p>
    </div>
  );
}

function ChartCard({ runs, live }: { runs: Run[]; live: number | null }) {
  const versions = latestPerVersion(runs);
  const newest = runs[0];
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h3 className="text-[15px] font-semibold">Accuracy by prompt version</h3>
        {versions.length >= 2 && (
          <ul
            data-testid="chart-legend"
            aria-hidden="true"
            className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-muted"
          >
            {SERIES.map(({ key, title }) => (
              <li key={key} className="flex items-center gap-1.5">
                <svg width={30} height={12} viewBox="0 0 34 12">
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
            <li className="flex items-center gap-1.5">
              <svg width={30} height={12} viewBox="0 0 34 12">
                <line
                  x1={0}
                  x2={34}
                  y1={6}
                  y2={6}
                  strokeWidth={1.5}
                  strokeDasharray="8 4"
                  className="stroke-ink-2"
                />
              </svg>
              Target {UNSEEN_TARGET}%
            </li>
          </ul>
        )}
      </div>
      {versions.length < 2 || !newest ? (
        <p className="mt-3 text-sm text-muted">{TREND_HINT}</p>
      ) : (
        <>
          <div className="mt-3">
            <Chart versions={versions} live={live} tested={newest.prompt_version ?? null} />
          </div>
          <p className="mt-2 text-[13px] text-muted">
            Y-axis starts at 50% so small changes are visible. Newest check used unseen n=
            {newest.held_out.total}, practice n={newest.synthetic.total}, corrections n=
            {newest.human.total}.
          </p>
          <div className="mt-4 grid gap-3 sm:grid-cols-3">
            {DEFINITIONS.map((d) => (
              <div key={d.key} className={cx("border-l-[3px] pl-3 text-[13px]", d.border)}>
                <p className="font-semibold">{d.title}</p>
                <p className="text-muted">{d.text}</p>
              </div>
            ))}
          </div>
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
        </>
      )}
    </Card>
  );
}

function summaryOf(shown: Mistake[]): string | null {
  if (shown.length === 0) return null;
  const total = shown.reduce((n, m) => n + m.count, 0);
  const byAnswer = new Map<string, number>();
  for (const m of shown) byAnswer.set(m.predicted, (byAnswer.get(m.predicted) ?? 0) + m.count);
  const [answer, count] = [...byAnswer.entries()].sort((a, b) => b[1] - a[1])[0]!;
  const topics = shown
    .filter((m) => m.predicted === answer)
    .sort((a, b) => b.count - a.count)
    .slice(0, 2)
    .map((m) => `${m.label} (${m.count})`);
  return (
    `${count} of the ${total} mistakes listed are the AI wrongly saying “${answer}”, ` +
    `mostly for ${topics.join(" and ")} emails.`
  );
}

function ChangeCell({ mistake, live }: { mistake: Mistake; live: Run | undefined }) {
  if (!live) return <span className="text-muted">–</span>;
  const before = live.top_mistakes.find(
    (m) => m.label === mistake.label && m.predicted === mistake.predicted,
  );
  if (!before) return <Chip>new</Chip>;
  const change = mistake.count - before.count;
  if (change === 0) return <span className="text-muted">no change</span>;
  // More mistakes than the live version is worse (red); fewer is better (green).
  return change > 0 ? (
    <span className="font-semibold text-red-text">{`▲ ${change}`}</span>
  ) : (
    <span className="font-semibold text-green-text">{`▼ ${-change}`}</span>
  );
}

function ConfusedCard({ tested, live }: { tested: Run; live: Run | undefined }) {
  const shown = tested.top_mistakes.slice(0, 5);
  const summary = summaryOf(shown);
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-[16px] font-semibold">Where the AI gets confused</h3>
        <span className="text-[12px] text-muted">
          last check{tested.prompt_version == null ? "" : `, v${tested.prompt_version}`}
        </span>
      </div>
      {summary === null ? (
        <p className="mt-2 text-sm text-muted">No mistakes in the last check</p>
      ) : (
        <>
          <p data-testid="mistakes-summary" className="mt-2 text-[13px]">
            <strong>Summary:</strong> {summary}
          </p>
          <div className="mt-2">
            <DataTable
              label="Top mistakes"
              columns={[
                "Real topic",
                "AI said",
                "Times",
                live?.prompt_version == null ? "vs live" : `vs v${live.prompt_version}`,
              ]}
              minWidth={380}
            >
              {shown.map((m) => (
                <tr key={`${m.label}>${m.predicted}`}>
                  <td>{m.label}</td>
                  <td>{m.predicted}</td>
                  <td>{m.count}</td>
                  <td>
                    <ChangeCell mistake={m} live={live} />
                  </td>
                </tr>
              ))}
            </DataTable>
          </div>
        </>
      )}
    </Card>
  );
}

/** The result of one saved check: Hold or Ready for the tested version, Promoted for the live one. */
function resultOf(run: Run, index: number, count: number, tested: Run, live: Run | undefined) {
  if (live && run.id === live.id) return { tone: "success", text: "Promoted · LIVE" } as const;
  if (index === 0) {
    const gates = releaseGates(tested, live);
    const failed = gates.find((g) => g.state === "fail");
    if (failed) {
      const why =
        failed.id === "unseen"
          ? "unseen below target"
          : failed.id === "no_drop"
            ? "unseen dropped"
            : `fewer than ${MIN_CORRECTIONS} corrections`;
      return { tone: "waiting", text: `Hold · ${why}` } as const;
    }
    return gates.some((g) => g.state === "unknown")
      ? ({ tone: "waiting", text: "Hold · not fully measured" } as const)
      : ({ tone: "topic", text: "Ready to go live" } as const);
  }
  if (index === count - 1) return { tone: "neutral", text: "Baseline" } as const;
  return { tone: "neutral", text: "Earlier version" } as const;
}

function scoreCell(score: Run["held_out"]) {
  if (score.total === 0) return <span className="text-muted">Not measured yet</span>;
  return `${percentOf(score)}% (${score.correct}/${score.total})`;
}

function RecentRuns({ runs, live }: { runs: Run[]; live: Run | undefined }) {
  const sample = useSampleMode();
  const shown = runs.slice(0, 10);
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-[16px] font-semibold">Recent eval runs</h3>
        <span className="text-[12px] text-muted">
          every run is stored with date, model and prompt
        </span>
      </div>
      <div className="mt-2">
        <DataTable
          label="Recent eval runs"
          columns={["Date (IST)", "Prompt", "Model", "Unseen", "Practice", "Corrections", "Result"]}
          minWidth={760}
        >
          {shown.map((run, index) => {
            const result = resultOf(run, index, shown.length, runs[0]!, live);
            return (
              <tr key={run.id}>
                <td className="whitespace-nowrap">
                  <span className="font-mono text-[13px]">{formatRunDate(run.at)}</span>
                  {run.backfilled &&
                    (sample ? (
                      <span
                        data-testid="sample-chip"
                        className="ml-2 rounded-full bg-amber-pale px-2 py-0.5 font-mono text-[10px] font-bold text-amber-text"
                      >
                        SAMPLE DATE
                      </span>
                    ) : (
                      <span className="ml-2">
                        <Chip>Added from earlier results</Chip>
                      </span>
                    ))}
                </td>
                <td>{run.prompt_version == null ? "–" : `v${run.prompt_version}`}</td>
                <td className="font-mono text-[13px]">{run.model ?? "–"}</td>
                <td className="font-mono text-[13px] whitespace-nowrap">
                  {scoreCell(run.held_out)}
                </td>
                <td className="font-mono text-[13px] whitespace-nowrap">
                  {scoreCell(run.synthetic)}
                </td>
                <td className="font-mono text-[13px] whitespace-nowrap">{scoreCell(run.human)}</td>
                <td>
                  <Chip tone={result.tone}>{result.text}</Chip>
                </td>
              </tr>
            );
          })}
        </DataTable>
      </div>
    </Card>
  );
}

export function AccuracyChecks({ runs, live }: { runs: Run[]; live: number | null }) {
  const tested = runs[0];
  // The live run is the newest check of the live version, never the tested run itself.
  const liveRun =
    live === null || !tested
      ? undefined
      : runs.find((r) => r.id !== tested.id && r.prompt_version === live);
  const versions = latestPerVersion(runs);
  return (
    <section aria-label="Accuracy checks" className="mt-4 space-y-4">
      {tested ? (
        <>
          <div className="grid items-start gap-4 lg:grid-cols-[1.5fr_1fr]">
            <ChartCard runs={runs} live={live} />
            <div className="min-w-0 space-y-4">
              <OverfittingCard runs={runs} versions={versions} />
              <ConfusedCard tested={tested} live={liveRun} />
            </div>
          </div>
          <RecentRuns runs={runs} live={liveRun} />
        </>
      ) : (
        <EmptyState title="Not measured yet">No accuracy check has run.</EmptyState>
      )}
    </section>
  );
}
