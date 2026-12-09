"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { api, unwrap, type Schemas } from "@/api/client";
import { useSpamStats } from "@/components/Shell";
import {
  Button,
  Card,
  Chip,
  DataTable,
  EmptyState,
  FilterChips,
  Loadable,
  PageHeader,
  type Tone,
} from "@/components/ui/basics";
import { Modal, ModalActions } from "@/components/ui/overlays";
import { formatNumber } from "@/lib/format";
import { useAction } from "@/lib/query";
import { useRedact } from "@/lib/redact-context";
import { useSession } from "@/lib/session";
import { useUrlState } from "@/lib/url";

type Reason = Schemas["SpamItem"]["reason"];

const REASONS: Record<Reason, { label: string; tone: Tone }> = {
  spam: { label: "Spam", tone: "danger" },
  phishing: { label: "Phishing link", tone: "danger" },
  virus: { label: "Virus in file", tone: "danger" },
  auto_reply: { label: "Auto-reply", tone: "neutral" },
  bounce: { label: "Bounce", tone: "neutral" },
  newsletter: { label: "Newsletter", tone: "topic" },
};

function Block({
  item,
  onBlock,
  onClose,
}: {
  item: Schemas["SpamItem"];
  onBlock: (scope: "address" | "domain") => void;
  onClose: () => void;
}) {
  const [scope, setScope] = useState<"address" | "domain">("address");
  const domain = item.from_email.slice(item.from_email.indexOf("@"));
  return (
    <Modal
      open
      onClose={onClose}
      title="Block sender"
      description="New mail from a blocked sender is stopped before the AI reads it."
    >
      <fieldset className="flex flex-col gap-1">
        <legend className="sr-only">What to block</legend>
        {(["address", "domain"] as const).map((value) => (
          <label key={value} className="flex min-h-11 items-center gap-2.5">
            <input
              type="radio"
              name="scope"
              className="size-[18px] accent-orange-text"
              checked={scope === value}
              onChange={() => setScope(value)}
            />
            <span className="font-mono text-[13px] break-all">
              {value === "address" ? item.from_email : `Everyone at ${domain}`}
            </span>
          </label>
        ))}
      </fieldset>
      <ModalActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="danger" onClick={() => onBlock(scope)}>
          Block sender
        </Button>
      </ModalActions>
    </Modal>
  );
}

export default function SpamPage() {
  const { can } = useSession();
  const { mask } = useRedact();
  const { params, set } = useUrlState();
  const reason = params.get("reason") as Reason | null;
  const [blocking, setBlocking] = useState<Schemas["SpamItem"] | null>(null);
  const stats = useSpamStats();
  const list = useInfiniteQuery({
    queryKey: ["spam", reason],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/spam", {
          params: { query: { reason: reason ?? undefined, cursor: pageParam, limit: 50 } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const items = list.data?.pages.flatMap((p) => p.items) ?? [];

  const release = useAction(
    (id: string) => unwrap(api.POST("/api/v1/spam/{id}/release", { params: { path: { id } } })),
    {
      success: "Released. It goes back through the AI like any new email.",
      removes: { key: ["spam"], id: (id) => id },
      refresh: [["spam"], ["spam-stats"], ["messages"]],
    },
  );
  const block = useAction(
    ({ id, scope }: { id: string; scope: "address" | "domain" }) =>
      unwrap(
        api.POST("/api/v1/spam/{id}/block-sender", { params: { path: { id } }, body: { scope } }),
      ),
    {
      success: "Sender blocked.",
      removes: { key: ["spam"], id: ({ id }) => id },
      refresh: [["spam"], ["spam-stats"]],
    },
  );

  const tiles: [string, number | undefined][] = [
    ["Stopped today", stats.data?.stopped_today],
    ["Real mail released this week", stats.data?.released_7d],
    ["Viruses caught in files", stats.data?.viruses_today],
  ];

  return (
    <>
      <PageHeader
        title="Spam and auto-mail"
        intro="These were stopped before reaching the AI. Glance through and release anything that is a real customer."
      />
      <div className="grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-4">
        {tiles.map(([label, value]) => (
          <div key={label} className="rounded-card border border-line bg-surface px-5 py-4">
            <p className="text-xs font-semibold tracking-[0.1em] text-muted uppercase">{label}</p>
            <p className="mt-1.5 font-display text-[32px] font-bold">
              {value === undefined ? "…" : formatNumber(value)}
            </p>
          </div>
        ))}
      </div>
      <FilterChips<Reason | "all">
        label="Filter by reason"
        value={reason ?? "all"}
        onChange={(value) => set({ reason: value === "all" ? null : value })}
        options={[
          { value: "all", label: "All" },
          ...(Object.keys(REASONS) as Reason[]).map((value) => ({
            value,
            label: REASONS[value].label,
          })),
        ]}
      />
      <Card aria-label="Stopped messages">
        <Loadable
          query={list}
          rows={7}
          isEmpty={() => items.length === 0}
          empty={
            <EmptyState title="Nothing stopped here">Spam is deleted after 30 days.</EmptyState>
          }
        >
          {() => (
            <DataTable
              label="Stopped messages"
              minWidth={860}
              columns={[
                "Sender",
                "Subject",
                "Why stopped",
                "Spam score",
                <span key="a" className="block text-right">
                  Action
                </span>,
              ]}
            >
              {items.map((item) => (
                <tr key={item.id}>
                  <td className="font-mono text-[13px]">{mask(item.from_email)}</td>
                  <td className="max-w-[280px]">{mask(item.subject)}</td>
                  <td>
                    <Chip tone={REASONS[item.reason].tone}>{REASONS[item.reason].label}</Chip>
                    <Link
                      href={`/audit?trace=${item.trace_id}`}
                      aria-label={`Trace for mail from ${item.from_email}`}
                      className="ml-2 text-[13px]"
                    >
                      Trace
                    </Link>
                  </td>
                  <td className="font-mono">{item.score ?? "n/a"}</td>
                  <td className="whitespace-nowrap">
                    <span className="flex justify-end gap-1.5">
                      {/* Mail with a virus can never be released. */}
                      {can("spam:release") && item.reason !== "virus" && (
                        <Button small onClick={() => release.mutate(item.id)}>
                          Not spam, release
                        </Button>
                      )}
                      {can("spam:block") && (
                        <Button small variant="danger" onClick={() => setBlocking(item)}>
                          Block sender
                        </Button>
                      )}
                    </span>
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
      <p className="text-[13px] text-muted">
        Released mail goes back through the AI like any new email. Spam is deleted after 30 days.
      </p>
      {blocking && (
        <Block
          item={blocking}
          onClose={() => setBlocking(null)}
          onBlock={(scope) => {
            block.mutate({ id: blocking.id, scope });
            setBlocking(null);
          }}
        />
      )}
    </>
  );
}
