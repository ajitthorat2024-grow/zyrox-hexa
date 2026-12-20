"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { api, unwrap, type Schemas } from "@/api/client";
import { BarChart } from "@/components/ui/BarChart";
import {
  Avatar,
  Card,
  Chip,
  EmptyState,
  H2,
  Loadable,
  PageHeader,
  Segmented,
  StatTile,
} from "@/components/ui/basics";
import { formatLongDay, formatNumber, greeting, initials } from "@/lib/format";
import { useSession } from "@/lib/session";
import { useUrlState } from "@/lib/url";

const RANGES = [
  { value: "today", label: "Today", since: "vs yesterday" },
  { value: "7d", label: "7 days", since: "vs last week" },
  { value: "30d", label: "30 days", since: "vs last month" },
] as const;

const STATS_CACHE_MS = 60_000;

function Tiles({ stats, since }: { stats: Schemas["OverviewStats"]; since: string }) {
  const delta = stats.emails_delta_pct;
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(210px,1fr))] gap-4">
      <StatTile
        label="Emails received"
        value={formatNumber(stats.emails_received)}
        note={`${delta >= 0 ? "+" : ""}${delta}% ${since}`}
        tone="good-note"
      />
      <StatTile
        label="Chats answered"
        value={formatNumber(stats.chats_answered)}
        note={`First words in ${(stats.chat_first_words_ms_avg / 1000).toFixed(1)} s on average`}
      />
      <StatTile
        label="Answered by AI"
        value={`${stats.ai_answered_pct}%`}
        note={
          stats.ai_answered_pct === 0
            ? "no replies sent yet"
            : "From approved documents and customer records"
        }
        tone="success"
      />
      <StatTile
        label="Waiting for you"
        value={formatNumber(stats.waiting_for_approval)}
        note="Open approval queue →"
        href="/approvals"
      />
    </div>
  );
}

function Outcomes({ data }: { data: Schemas["OutcomeStats"] }) {
  const total = data.ai_answered + data.sent_to_person + data.blocked || 1;
  const rows = [
    {
      label: "Answered by AI",
      value: data.ai_answered,
      color: "bg-green",
      note: "Facts checked against the customer record before sending",
    },
    {
      label: "Sent to a person",
      value: data.sent_to_person,
      color: "bg-orange",
      note: "Low confidence, big refund, legal words or angry tone",
    },
    {
      label: "Spam and auto-mail blocked",
      value: data.blocked,
      color: "bg-neutral-dot",
      note: "Never reached the AI",
    },
  ];
  return (
    <ul className="flex flex-col gap-4">
      {rows.map((row) => (
        <li key={row.label}>
          <div className="mb-1.5 flex justify-between gap-2">
            <span className="font-semibold">{row.label}</span>
            <span className="font-mono text-ink-2">{formatNumber(row.value)}</span>
          </div>
          <div aria-hidden="true" className="h-2.5 overflow-hidden rounded-full bg-line-soft">
            <div
              className={`h-full rounded-full ${row.color}`}
              style={{ width: `${(row.value / total) * 100}%` }}
            />
          </div>
          <p className="mt-1.5 text-[12.5px] text-muted">{row.note}</p>
        </li>
      ))}
    </ul>
  );
}

function percent(share: number | null | undefined) {
  return share == null ? "No data yet" : `${Math.round(share * 100)}%`;
}

function Health({ ops }: { ops: Schemas["AiOps"] }) {
  const rows: [string, React.ReactNode][] = [
    ["Mails classified in 24 hours", formatNumber(ops.classified_24h)],
    ["Handled without a person", percent(ops.auto_share)],
    ["Reply accuracy (test set)", percent(ops.eval_accuracy)],
    [
      "Slowest 1 in 20 model calls",
      ops.latency_p95_ms == null ? "No data yet" : `${(ops.latency_p95_ms / 1000).toFixed(1)} s`,
    ],
    ["Model calls that failed", percent(ops.error_rate)],
  ];
  return (
    <dl className="mt-3.5 grid grid-cols-[1fr_auto] gap-3">
      {rows.map(([term, value]) => (
        <div key={term} className="contents">
          <dt className="text-ink-2">{term}</dt>
          <dd className="font-semibold">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export default function OverviewPage() {
  const { user, can } = useSession();
  const { params, set } = useUrlState();
  const range = RANGES.find((r) => r.value === params.get("range")) ?? RANGES[0];
  const query = { range: range.value };

  const stats = useQuery({
    queryKey: ["stats", range.value],
    queryFn: () => unwrap(api.GET("/api/v1/stats/overview", { params: { query } })),
    staleTime: STATS_CACHE_MS,
  });
  const hourly = useQuery({
    queryKey: ["hourly"],
    queryFn: () => unwrap(api.GET("/api/v1/stats/hourly", { params: { query: {} } })),
    staleTime: STATS_CACHE_MS,
  });
  const outcomes = useQuery({
    queryKey: ["outcomes", range.value],
    queryFn: () => unwrap(api.GET("/api/v1/stats/outcomes", { params: { query } })),
    staleTime: STATS_CACHE_MS,
  });
  const urgent = useQuery({
    queryKey: ["reviews", "urgent"],
    queryFn: () => unwrap(api.GET("/api/v1/review-items", { params: { query: { limit: 3 } } })),
  });
  const health = useQuery({
    queryKey: ["ai-ops"],
    queryFn: () => unwrap(api.GET("/api/v1/ai-ops")),
    staleTime: STATS_CACHE_MS,
    enabled: can("ai:read"),
  });

  const now = new Date();
  const busiest = hourly.data?.hours.reduce((a, b) => (b.messages > a.messages ? b : a), {
    hour: 0,
    messages: 0,
  });
  const peak = busiest?.messages ? String(busiest.hour).padStart(2, "0") : null;
  const isNew = stats.data && stats.data.emails_received === 0 && stats.data.chats_answered === 0;
  const header = (
    <PageHeader
      title={`${greeting(now)}, ${user.name.split(" ")[0]}`}
      intro={`Here is everything MailDesk AI handled ${range.value === "today" ? "today" : `in the last ${range.label}`}, ${formatLongDay(now)}.`}
    >
      <Segmented
        label="Time range"
        options={[...RANGES]}
        value={range.value}
        onChange={(value) => set({ range: value === "today" ? null : value })}
      />
    </PageHeader>
  );

  if (isNew) {
    return (
      <>
        {header}
        <Card>
          <EmptyState title="Connect a mailbox to get started">
            <Link href="/connectors">Open Connectors</Link>
          </EmptyState>
        </Card>
      </>
    );
  }

  return (
    <>
      {header}
      <Loadable query={stats}>{(data) => <Tiles stats={data} since={range.since} />}</Loadable>

      <div className="flex flex-wrap gap-4">
        <Card className="flex-[2_1_520px] p-[22px]" aria-labelledby="h-hour">
          <div className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
            <H2 id="h-hour">Messages handled by hour</H2>
            <span className="text-[13px] text-muted">
              Email and chat together, today{peak && ` · peak ${peak}:00`}
            </span>
          </div>
          <Loadable
            query={hourly}
            isEmpty={(d) => !d.hours.length}
            empty={<EmptyState title="No messages yet today" />}
          >
            {(data) => (
              <BarChart
                label="Messages handled by hour"
                unit="messages"
                data={data.hours.map((h) => ({
                  label: String(h.hour).padStart(2, "0"),
                  value: h.messages,
                }))}
              />
            )}
          </Loadable>
        </Card>
        <Card className="flex flex-[1_1_300px] flex-col gap-4 p-[22px]" aria-labelledby="h-out">
          <H2 id="h-out">What happened to them</H2>
          <Loadable query={outcomes}>{(data) => <Outcomes data={data} />}</Loadable>
        </Card>
      </div>

      <div className="flex flex-wrap gap-4">
        <Card className="flex-[3_1_460px] p-[22px]" aria-labelledby="h-now">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <H2 id="h-now">Needs you now</H2>
            <Link href="/approvals" className="font-semibold">
              See all {stats.data?.waiting_for_approval}
            </Link>
          </div>
          <Loadable
            query={urgent}
            isEmpty={(d) => !d.items.length}
            empty={<EmptyState title="Nothing is waiting for you" />}
          >
            {(data) => (
              <ul className="mt-3">
                {data.items.map((item) => (
                  <li key={item.id} className="border-t border-line-soft">
                    <Link
                      href={`/approvals?item=${item.id}`}
                      className="flex flex-wrap items-center gap-3.5 py-3.5 text-ink no-underline"
                    >
                      <Avatar name={item.customer_name} text={initials(item.customer_name)} />
                      <span className="min-w-0 flex-[1_1_180px]">
                        <span className="block font-semibold">
                          {item.customer_name}{" "}
                          <span className="font-normal text-muted">
                            · {item.channel === "email" ? "Email" : "Chat"}
                          </span>
                        </span>
                        <span className="block truncate text-[13.5px] text-ink-2">
                          {item.subject}
                        </span>
                      </span>
                      <Chip tone="waiting">{item.reason_text}</Chip>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </Loadable>
        </Card>
        {can("ai:read") && (
          <Card className="flex-[2_1_320px] p-[22px]" aria-labelledby="h-ai">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <H2 id="h-ai">AI health</H2>
              <Link href="/ai-health" className="font-semibold">
                Open AI health
              </Link>
            </div>
            <Loadable query={health}>{(data) => <Health ops={data} />}</Loadable>
          </Card>
        )}
      </div>
    </>
  );
}
