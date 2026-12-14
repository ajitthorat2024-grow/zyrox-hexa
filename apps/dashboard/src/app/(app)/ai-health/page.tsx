"use client";

import { useQuery } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import {
  Card,
  Chip,
  DataTable,
  EmptyState,
  Loadable,
  PageHeader,
  StatTile,
} from "@/components/ui/basics";
import { formatNumber, formatTime } from "@/lib/format";
import { PII_WORDING, piiClassName } from "@/lib/pii";
import { LIVE_REFETCH_MS } from "@/lib/query";
import { useSession } from "@/lib/session";

import { AccuracyChecks } from "./accuracy";
import { ModelEvaluation } from "./hero";

const percent = (value: number | null | undefined) =>
  value === null || value === undefined ? "No data yet" : `${Math.round(value * 100)}%`;

function PiiRedacted({ total, byClass }: { total: number; byClass: Record<string, number> }) {
  const rows = Object.entries(byClass)
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1]);
  return (
    <Card aria-label="PII redacted" className="mt-6 px-[22px] py-5">
      <p className="text-xs font-semibold tracking-[0.1em] text-muted uppercase">PII redacted</p>
      {total === 0 ? (
        <p className="mt-2 mb-1 text-[15px] font-semibold">Nothing hidden yet</p>
      ) : (
        <>
          <p className="mt-2 mb-1 font-display text-[38px] leading-tight font-bold tracking-[-0.02em]">
            {formatNumber(total)}
          </p>
          <p className="text-[13px] text-muted">items hidden from the AI in the last 24 hours</p>
        </>
      )}
      <p className="mt-1 text-[13px] text-muted">{PII_WORDING}</p>
      {rows.length > 0 && (
        <ul className="mt-3 grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-x-6 gap-y-1">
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

export default function AiHealthPage() {
  const { can } = useSession();
  const health = useQuery({
    queryKey: ["ai-ops"],
    queryFn: () => unwrap(api.GET("/api/v1/ai-ops")),
    refetchInterval: LIVE_REFETCH_MS,
    enabled: can("ai:read"),
  });
  if (!can("ai:read")) {
    return (
      <>
        <PageHeader title="AI Health" intro="For admins." />
        <EmptyState title="Only admins can see this page" />
      </>
    );
  }
  return (
    <>
      <PageHeader
        title="AI Health"
        intro="How the AI has behaved in the last 24 hours. Numbers only: no email text is kept here."
      />
      <Loadable query={health} rows={4}>
        {(h) => (
          <>
            <div className="grid grid-cols-[repeat(auto-fit,minmax(190px,1fr))] gap-4">
              <StatTile label="Emails read" value={formatNumber(h.classified_24h)} />
              <StatTile label="Settled without a person" value={percent(h.auto_share)} />
              <StatTile
                label="Slowest 5% of calls"
                value={
                  h.latency_p95_ms == null
                    ? "No data yet"
                    : `${(h.latency_p95_ms / 1000).toFixed(1)} s`
                }
              />
              <StatTile label="Failed model calls" value={percent(h.error_rate)} />
              <StatTile
                label="Last accuracy check"
                value={percent(h.eval_accuracy)}
                note={
                  h.eval_labelled
                    ? `${h.eval_labelled} labelled emails`
                    : "Label emails in the Inbox"
                }
              />
            </div>
            <PiiRedacted total={h.pii_redacted_24h} byClass={h.pii_by_class_24h} />
            <ModelEvaluation calls={h.recent_calls} />
            <AccuracyChecks />
            <Card aria-label="Model call history" className="mt-6">
              {h.recent_calls.length === 0 ? (
                <EmptyState title="No model calls yet" />
              ) : (
                <DataTable
                  label="Recent model calls"
                  columns={["When", "Step", "Mailbox", "Time", "Tokens", "Agreed", "Result"]}
                >
                  {h.recent_calls.map((c, index) => (
                    <tr key={index}>
                      <td>{formatTime(c.at)}</td>
                      <td>
                        {c.prompt} v{c.prompt_version}
                      </td>
                      <td>{c.mailbox_type}</td>
                      <td>{(c.latency_ms / 1000).toFixed(1)} s</td>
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
          </>
        )}
      </Loadable>
    </>
  );
}
