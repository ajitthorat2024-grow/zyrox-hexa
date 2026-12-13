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
import { LIVE_REFETCH_MS } from "@/lib/query";
import { useSession } from "@/lib/session";

import { AccuracyChecks } from "./accuracy";

const percent = (value: number | null | undefined) =>
  value === null || value === undefined ? "No data yet" : `${Math.round(value * 100)}%`;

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
