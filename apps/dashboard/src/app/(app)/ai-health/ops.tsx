"use client";

import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";

import type { Schemas } from "@/api/client";
import { Card, Chip, DataTable, EmptyState, Loadable, cx } from "@/components/ui/basics";
import { formatNumber, formatRunDate, formatTime } from "@/lib/format";
import { PII_WORDING, piiClassName } from "@/lib/pii";
import { useSampleMode } from "@/lib/sample";
import { sampleOps, sampleSteps, type SampleStep } from "@/mocks/seed-ai-health";

import {
  STATUS_WORDS,
  TARGETS,
  stepStatus,
  tileStatus,
  type StepStatus,
  type TileKind,
  type TileStatus,
} from "./ops-status";

type Health = Schemas["AiOps"];
type Call = Health["recent_calls"][number];
type Query = UseQueryResult<Health, Error>;

const NOT_MEASURED = "Not measured yet";
const percent = (value: number | null | undefined) =>
  value === null || value === undefined ? NOT_MEASURED : `${Math.round(value * 100)}%`;
const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`;

const DOT: Record<TileStatus | StepStatus, string> = {
  on: "bg-green",
  ok: "bg-green",
  close: "bg-yellow",
  watch: "bg-yellow",
  off: "bg-red",
  slow: "bg-red",
  none: "",
};
const STEP_WORDS: Record<StepStatus, string> = { ok: "OK", watch: "Watch", slow: "Slow" };

/** The dot is decoration; the words always carry the status. */
function Status({ kind, word }: { kind: TileStatus | StepStatus; word: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-[13px]">
      <span aria-hidden="true" className={cx("size-2 rounded-full", DOT[kind])} /> {word}
    </span>
  );
}

function SampleChip({ children = "SAMPLE" }: { children?: string }) {
  return (
    <span
      data-testid="sample-chip"
      className="rounded-full bg-amber-pale px-2 py-0.5 font-mono text-[10px] font-bold text-amber-text"
    >
      {children}
    </span>
  );
}

function Tile({
  id,
  label,
  chip,
  value,
  lines,
  status,
}: {
  id: string;
  label: string;
  chip?: ReactNode;
  value: string;
  lines: string[];
  status?: ReactNode;
}) {
  return (
    <div data-testid={`ops-tile-${id}`} className="rounded-card border border-line bg-surface p-4">
      <p className="flex flex-wrap items-center gap-2 text-xs font-semibold tracking-[0.1em] text-muted uppercase">
        {label}
        {chip}
      </p>
      <p className="mt-2 mb-1 font-display text-[30px] leading-tight font-bold tracking-[-0.02em]">
        {value}
      </p>
      {lines.map((line) => (
        <p key={line} className="text-[13px] text-muted">
          {line}
        </p>
      ))}
      {status && <p className="mt-2">{status}</p>}
    </div>
  );
}

const median = (values: number[]) => {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor((sorted.length - 1) / 2)] ?? 0;
};
const p95Of = (values: number[]) => {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.ceil(sorted.length * 0.95) - 1)] ?? 0;
};

/** Classify and assist are the two steps the calls list can measure. */
function measuredRow(
  calls: Call[],
  prompt: string,
  name: (version: number) => string,
  targetMs: number,
) {
  const mine = calls.filter((c) => c.prompt === prompt);
  const newest = mine[0];
  if (!newest) return null;
  const latency = mine.map((c) => c.latency_ms);
  const p95 = p95Of(latency);
  const status = stepStatus(p95, targetMs);
  return (
    <tr key={prompt} className="font-semibold">
      <td>{name(newest.prompt_version)}</td>
      <td>{seconds(median(latency))}</td>
      <td>{seconds(p95)}</td>
      <td>{`${targetMs / 1000} s`}</td>
      <td>{`${median(mine.map((c) => c.tokens_in))} / ${median(mine.map((c) => c.tokens_out))}`}</td>
      <td>{mine.reduce((sum, c) => sum + c.retries, 0)}</td>
      <td>
        <Status kind={status} word={STEP_WORDS[status]} />
      </td>
    </tr>
  );
}

const sampleRow = (s: SampleStep) => (
  <tr key={s.name}>
    <td>{s.name}</td>
    <td>{s.p50}</td>
    <td>{s.p95}</td>
    <td>{s.target}</td>
    <td>–</td>
    <td>0</td>
    <td>
      <Status kind={stepStatus(s.p95Ms, s.targetMs)} word="OK" />
    </td>
  </tr>
);

function StepsTable({ calls, sample }: { calls: Call[]; sample: boolean }) {
  const classify = measuredRow(calls, "classify", (v) => `Classify (LLM, v${v})`, 8000);
  const assist = measuredRow(calls, "assist", (v) => `Draft reply (assist v${v})`, 10_000);
  return (
    <Card aria-label="Time and tokens per step" className="min-w-0 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-display text-base font-bold">Time and tokens per step</h3>
        {sample && <SampleChip>SAMPLE EXCEPT CLASSIFY &amp; ASSIST</SampleChip>}
      </div>
      <p className="mt-1 mb-3 text-[13px] text-muted">
        {sample
          ? "p50 = a normal email. p95 = the slowest 5 in 100."
          : "p50 = a normal email. p95 = the slowest few."}
      </p>
      {!classify && !assist ? (
        <p className="text-sm font-semibold">{NOT_MEASURED}</p>
      ) : (
        <DataTable
          label="Time and tokens per step"
          landmark={false}
          columns={["Step", "P50", "P95", "Target P95", "Tokens in / out", "Retries", "Status"]}
        >
          {sample && sampleSteps.before.map(sampleRow)}
          {classify}
          {sample && sampleSteps.between.map(sampleRow)}
          {assist}
          {sample && sampleSteps.after.map(sampleRow)}
        </DataTable>
      )}
    </Card>
  );
}

function GpuPanel({ sample }: { sample: boolean }) {
  const g = sampleOps.gpu;
  const vram = Math.round((g.vramUsedGb / g.vramTotalGb) * 100);
  const bar = (label: string, value: number, color: string) => (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value}
      className="h-2 rounded-full bg-line-soft"
    >
      <div className={cx("h-2 rounded-full", color)} style={{ width: `${value}%` }} />
    </div>
  );
  const row = (label: string, value: string) => (
    <div className="flex justify-between gap-3 text-sm">
      <span>{label}</span>
      <span className="font-mono">{value}</span>
    </div>
  );
  return (
    <Card aria-label="GPU and models" className="p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-display text-base font-bold">GPU and models</h3>
        {sample && <SampleChip />}
      </div>
      {sample ? (
        <div className="mt-3 flex flex-col gap-3">
          {row("Models loaded", g.models)}
          {row("Served by", g.servedBy)}
          {row("GPU memory (VRAM)", `${g.vramUsedGb} / ${g.vramTotalGb} GB`)}
          {bar("GPU memory (VRAM)", vram, "bg-blue")}
          {row("GPU busy", `${g.busyPercent}%`)}
          {bar("GPU busy", g.busyPercent, "bg-green")}
          {row("Emails waiting in queue", String(g.queued))}
          {row("Model up time", g.upTime)}
        </div>
      ) : (
        <p className="mt-3 text-sm font-semibold">{NOT_MEASURED}</p>
      )}
    </Card>
  );
}

export function OpsPanel({ query }: { query: Query }) {
  const sample = useSampleMode();
  return (
    <Loadable query={query} rows={4}>
      {(h) => {
        const retries = h.recent_calls.reduce((sum, c) => sum + c.retries, 0);
        const word = (kind: TileKind, value: number | null | undefined) => {
          const status = tileStatus(kind, value);
          if (status === "none") return undefined;
          return <Status kind={status} word={STATUS_WORDS[status]} />;
        };
        return (
          <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="font-display text-xl font-bold">AI &amp; ML Ops · last 24 hours</h2>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-2">
                <ul data-testid="ops-legend" className="flex gap-4">
                  {(["on", "watch", "off"] as const).map((k) => (
                    <li key={k}>
                      <Status
                        kind={k === "watch" ? "close" : k}
                        word={k === "on" ? "On target" : k === "watch" ? "Watch" : "Off target"}
                      />
                    </li>
                  ))}
                </ul>
                <span data-testid="ops-updated">
                  {`updated ${formatRunDate(new Date(query.dataUpdatedAt).toISOString())} IST`}
                </span>
              </div>
            </div>
            <div
              data-testid="ops-tiles"
              className="grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-3"
            >
              <Tile
                id="emails"
                label="Emails read"
                value={formatNumber(h.classified_24h)}
                lines={["target: all within 5 min"]}
                status={sample && <Status kind="on" word={STATUS_WORDS.on} />}
              />
              <Tile
                id="settled"
                label="Settled without a person"
                value={percent(h.auto_share)}
                lines={[`target ≥ ${TARGETS.settled * 100}%`]}
                status={word("settled", h.auto_share)}
              />
              <Tile
                id="p95"
                label="Slowest 5% (p95)"
                value={h.latency_p95_ms == null ? NOT_MEASURED : seconds(h.latency_p95_ms)}
                lines={[`target ≤ ${TARGETS.p95Ms / 1000} s`]}
                status={word("p95", h.latency_p95_ms)}
              />
              <Tile
                id="failed"
                label="Failed model calls"
                value={percent(h.error_rate)}
                lines={[
                  `target ≤ ${TARGETS.failed * 100}% · ${retries} ${retries === 1 ? "retry" : "retries"}`,
                ]}
                status={word("failed", h.error_rate)}
              />
              <Tile
                id="pii"
                label="PII redacted"
                value={formatNumber(h.pii_redacted_24h)}
                lines={["items hidden from the AI"]}
                status={sample && <Status kind="on" word={`${sampleOps.leaksFound} leaks found`} />}
              />
              <Tile
                id="cost"
                label="Cost per email"
                chip={sample && <SampleChip />}
                value={sample ? `₹${sampleOps.costPerEmail.toFixed(2)}` : NOT_MEASURED}
                lines={[
                  ...(sample ? ["GPU power, no API fees"] : []),
                  `target ≤ ₹${TARGETS.cost.toFixed(2)}`,
                ]}
                status={sample && word("cost", sampleOps.costPerEmail)}
              />
            </div>
            <div className="grid gap-4 lg:grid-cols-[3fr_2fr]">
              <StepsTable calls={h.recent_calls} sample={sample} />
              <GpuPanel sample={sample} />
            </div>
            <Card aria-label="Model call history" className="p-5">
              <h3 className="mb-2 font-display text-base font-bold">Latest AI calls</h3>
              {h.recent_calls.length === 0 ? (
                <EmptyState title="No model calls yet" />
              ) : (
                <DataTable
                  label="Recent model calls"
                  columns={["When", "Step", "Mailbox", "Time", "Tokens", "3-run agreed", "Result"]}
                >
                  {h.recent_calls.map((c, index) => (
                    <tr key={index}>
                      <td>{formatTime(c.at)}</td>
                      <td>
                        {c.prompt} v{c.prompt_version}
                      </td>
                      <td>{c.mailbox_type}</td>
                      <td>{seconds(c.latency_ms)}</td>
                      <td>
                        {c.tokens_in} in, {c.tokens_out} out
                      </td>
                      <td>{c.agreement ?? "–"}</td>
                      <td>
                        <Chip tone={c.result === "ok" ? "success" : "danger"}>
                          {c.result === "ok" ? "OK" : c.result}
                          {c.retries > 0 ? ` · ${c.retries} retry` : ""}
                        </Chip>
                      </td>
                    </tr>
                  ))}
                </DataTable>
              )}
            </Card>
            {sample && (
              <p data-testid="sample-footer" className="text-center text-xs text-muted">
                Labels marked SAMPLE are test figures for this mock-up. All other numbers come from
                the current AI Health page.
              </p>
            )}
          </div>
        );
      }}
    </Loadable>
  );
}

export function PrivacyPanel({ query }: { query: Query }) {
  return (
    <Loadable query={query} rows={3}>
      {(h) => <PiiRedacted total={h.pii_redacted_24h} byClass={h.pii_by_class_24h} />}
    </Loadable>
  );
}

function PiiRedacted({ total, byClass }: { total: number; byClass: Record<string, number> }) {
  const rows = Object.entries(byClass)
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1]);
  return (
    <Card aria-label="PII redacted" className="max-w-xl px-[22px] py-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-display text-base font-bold">Privacy: what was hidden</h2>
        <span className="text-xs text-muted">last 24 h</span>
      </div>
      <p className="mt-1 text-[13px] text-muted">{PII_WORDING}</p>
      {total === 0 ? (
        <p className="mt-3 text-[15px] font-semibold">Nothing hidden yet</p>
      ) : (
        <p className="mt-3 text-[13px] text-muted">
          <span className="font-mono font-semibold text-ink">{formatNumber(total)}</span> items
          hidden from the AI
        </p>
      )}
      {rows.length > 0 && (
        <ul className="mt-2">
          {rows.map(([code, count]) => (
            <li
              key={code}
              className="flex justify-between gap-3 border-t border-line-soft py-2 text-[14px]"
            >
              <span>{piiClassName(code)}</span>
              <span className="font-mono">{formatNumber(count)}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
