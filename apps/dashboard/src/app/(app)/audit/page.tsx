"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";

import { api, unwrap, type Schemas } from "@/api/client";
import {
  Button,
  Card,
  cx,
  DataTable,
  EmptyState,
  Field,
  inputClass,
  Loadable,
  PageHeader,
  Timeline,
} from "@/components/ui/basics";
import { useToast } from "@/components/ui/overlays";
import { formatPreciseTime } from "@/lib/format";
import { useSession } from "@/lib/session";
import { useUrlState } from "@/lib/url";

const RESULT_COLOR: Record<Schemas["AuditEvent"]["result"], string> = {
  auto_replied: "text-green-text",
  approved: "text-orange-deep",
  blocked: "text-red-text",
};

const DAYS: Record<string, number> = { today: 0, "7d": 6, "30d": 29 };

/** A day of the range, as an IST calendar date: `fromDate` is its first, `toDate` its last (today). */
function istDate(daysAgo: number) {
  const day = new Date(Date.now() - daysAgo * 86_400_000);
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(day);
}
const fromDate = (range: string) => istDate(DAYS[range] ?? 0);

function offset(ms: number) {
  if (ms >= 60_000) return `+${Math.round(ms / 60_000)} min`;
  return `+${(ms / 1000).toFixed(1)} s`;
}

function duration(ms: number) {
  return ms >= 60_000 ? `${Math.round(ms / 60_000)} min` : `${(ms / 1000).toFixed(1)} s`;
}

function Trace({ id }: { id: string }) {
  const trace = useQuery({
    queryKey: ["trace", id],
    queryFn: () =>
      unwrap(api.GET("/api/v1/traces/{trace_id}", { params: { path: { trace_id: id } } })),
  });
  return (
    <Loadable query={trace} rows={8}>
      {(t) => (
        <div className="p-[22px]">
          <h2 className="font-display text-xl font-bold">
            Trace{" "}
            <span className="font-body text-sm font-medium text-muted">
              · {t.customer} · {t.topic}
            </span>
          </h2>
          <p className="mt-1 mb-4 font-mono text-xs text-muted">
            trace {t.trace_id} · total {duration(t.total_ms)}
          </p>
          <Timeline
            steps={t.steps.map((step, index) => ({
              name: step.name,
              detail: step.detail,
              status: step.status,
              at: index === 0 ? formatPreciseTime(t.started_at) : offset(step.offset_ms),
            }))}
          />
          <p className="mt-1 rounded-box bg-surface-2 px-3.5 py-3 text-[13px] leading-relaxed text-ink-2">
            Model <strong className="font-mono">{t.model_version}</strong> · policy rules{" "}
            {t.policy_version} · stored encrypted with key{" "}
            <span className="font-mono">{t.kms_key_alias}</span>
          </p>
        </div>
      )}
    </Loadable>
  );
}

function Log() {
  const { can } = useSession();
  const { params, set } = useUrlState();
  const toast = useToast();
  const range = params.get("range") ?? "today";
  const filters = {
    channel: (params.get("channel") as Schemas["AuditEvent"]["channel"] | null) ?? undefined,
    result: (params.get("result") as Schemas["AuditEvent"]["result"] | null) ?? undefined,
    q: params.get("q") ?? undefined,
    from: fromDate(range),
    to: istDate(0),
  };
  const list = useInfiniteQuery({
    queryKey: ["audit", filters],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/audit-events", {
          params: { query: { ...filters, cursor: pageParam, limit: 50 } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const items = list.data?.pages.flatMap((p) => p.items) ?? [];
  const selected = params.get("trace") ?? items[0]?.trace_id;

  const exportCsv = async () => {
    try {
      const csv = await unwrap(
        api.GET("/api/v1/audit-events/export.csv", { params: { query: filters }, parseAs: "text" }),
      );
      const url = URL.createObjectURL(new Blob([csv as unknown as string], { type: "text/csv" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = `zyrox-audit-${filters.from}-${filters.to}.csv`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      toast((error as Error).message, "error");
    }
  };

  const select = (label: string, key: string, options: [string, string][]) => (
    <Field label={label}>
      <select
        className={inputClass}
        value={params.get(key) ?? options[0]![0]}
        onChange={(e) => set({ [key]: e.target.value, trace: null })}
      >
        {options.map(([value, text]) => (
          <option key={value} value={value}>
            {text}
          </option>
        ))}
      </select>
    </Field>
  );

  return (
    <>
      <div className="flex flex-wrap items-end gap-3">
        {select("Channel", "channel", [
          ["", "Email and chat"],
          ["email", "Email"],
          ["chat", "Chat"],
        ])}
        {select("Result", "result", [
          ["", "All results"],
          ["auto_replied", "Auto-replied"],
          ["approved", "Approved by a person"],
          ["blocked", "Blocked"],
        ])}
        {select("Date", "range", [
          ["today", "Today"],
          ["7d", "Last 7 days"],
          ["30d", "Last 30 days"],
        ])}
        <Field label="Customer or trace ID">
          <input
            type="search"
            className={inputClass}
            defaultValue={filters.q}
            onChange={(e) => set({ q: e.target.value || null, trace: null }, "replace")}
          />
        </Field>
        {can("audit:export") && (
          <Button className="ml-auto" onClick={() => void exportCsv()}>
            <Download size={16} aria-hidden="true" />
            Export CSV
          </Button>
        )}
      </div>
      <div className="flex flex-wrap items-start gap-4">
        <Card className="flex-[3_1_520px]">
          <Loadable
            query={list}
            rows={7}
            isEmpty={() => items.length === 0}
            empty={<EmptyState title="No records match these filters" />}
          >
            {() => (
              <DataTable
                label="Audit log"
                minWidth={600}
                columns={["Time (IST)", "Channel", "Customer", "Topic", "Result"]}
              >
                {items.map((event) => (
                  <tr
                    key={event.id}
                    className={cx(event.trace_id === selected && "bg-orange-wash")}
                  >
                    <td
                      className={cx(
                        "border-l-4",
                        event.trace_id === selected ? "border-l-orange" : "border-l-transparent",
                      )}
                    >
                      <button
                        type="button"
                        aria-pressed={event.trace_id === selected}
                        aria-label={`Show trace for ${event.customer} at ${formatPreciseTime(event.at)}`}
                        onClick={() => set({ trace: event.trace_id })}
                        className="min-h-11 font-mono text-[13px] underline decoration-line-strong"
                      >
                        {formatPreciseTime(event.at)}
                      </button>
                    </td>
                    <td>{event.channel === "email" ? "Email" : "Chat"}</td>
                    <td className="font-medium">{event.customer}</td>
                    <td>{event.topic}</td>
                    <td className={cx("font-semibold", RESULT_COLOR[event.result])}>
                      {event.result_text}
                    </td>
                  </tr>
                ))}
              </DataTable>
            )}
          </Loadable>
          {list.hasNextPage && (
            <div className="p-3 text-center">
              <Button small onClick={() => void list.fetchNextPage()}>
                Load more
              </Button>
            </div>
          )}
        </Card>
        <Card className="flex-[2_1_340px]" aria-label="Trace">
          {selected ? (
            <Trace id={selected} />
          ) : (
            <EmptyState title="Choose a row to see its trace" />
          )}
        </Card>
      </div>
    </>
  );
}

export default function AuditPage() {
  const { can } = useSession();
  const { params } = useUrlState();
  const trace = params.get("trace");
  return (
    <>
      <PageHeader
        title={
          <>
            Every email and chat, <span className="text-orange-text">on record</span>
          </>
        }
        intro="Click any row to see each step the AI took, how long it took and what it read."
      />
      {can("audit:read") ? (
        <Log />
      ) : (
        // Agents may open one trace from a message or chat, but not the whole log.
        <Card aria-label="Trace">
          {trace ? (
            <Trace id={trace} />
          ) : (
            <EmptyState title="Only admins and supervisors can see the audit log">
              Open a trace from a message or chat instead.
            </EmptyState>
          )}
        </Card>
      )}
    </>
  );
}
