"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { api, unwrap, type Schemas } from "@/api/client";
import {
  Avatar,
  Button,
  Card,
  Chip,
  cx,
  EmptyState,
  inputClass,
  ListRow,
  Loadable,
  PageHeader,
  type Tone,
} from "@/components/ui/basics";
import { formatPreciseTime, formatTime, initials } from "@/lib/format";
import { LIVE_REFETCH_MS, useAction } from "@/lib/query";
import { useSession } from "@/lib/session";
import { useUrlState } from "@/lib/url";

const STATUS: Record<Schemas["Conversation"]["status"], { label: string; tone: Tone }> = {
  ai: { label: "AI answering", tone: "topic" },
  waiting_person: { label: "Asking for a person", tone: "waiting" },
  agent: { label: "With agent", tone: "accent" },
  resolved: { label: "Resolved", tone: "success" },
};

const BUBBLE = {
  customer: "self-start border border-line bg-surface text-ink",
  ai: "self-end bg-ink text-white",
  agent: "self-end bg-orange-text text-white",
};

function ChatBubble({ message }: { message: Schemas["ChatMessage"] }) {
  const mine = message.role !== "customer";
  return (
    <li className={cx("flex flex-col gap-1", mine ? "items-end" : "items-start")}>
      <span className="text-[11.5px] text-muted">
        {message.author} · {formatPreciseTime(message.at)}
      </span>
      <p
        className={cx(
          "max-w-[78%] rounded-2xl px-3.5 py-2.5 leading-normal whitespace-pre-line",
          BUBBLE[message.role],
        )}
      >
        {message.text}
      </p>
      {message.sources.map((source) => (
        <span key={source} className="text-[11.5px] font-semibold text-blue-text">
          {source}
        </span>
      ))}
    </li>
  );
}

function Conversation({ id }: { id: string }) {
  const { user, can } = useSession();
  const [text, setText] = useState("");
  const chat = useQuery({
    queryKey: ["conversation", id],
    queryFn: () => unwrap(api.GET("/api/v1/conversations/{id}", { params: { path: { id } } })),
    refetchInterval: LIVE_REFETCH_MS,
  });
  const refresh = [["conversation", id], ["conversations"], ["conversation-stats"]];
  const path = { params: { path: { id } } };
  const takeover = useAction(() => unwrap(api.POST("/api/v1/conversations/{id}/takeover", path)), {
    success: "You are in this chat. The AI has stopped answering.",
    refresh,
  });
  const handBack = useAction(() => unwrap(api.POST("/api/v1/conversations/{id}/release", path)), {
    success: "Handed back to the AI.",
    refresh,
  });
  const resolve = useAction(() => unwrap(api.POST("/api/v1/conversations/{id}/resolve", path)), {
    success: "Chat marked as resolved.",
    refresh,
  });
  const send = useAction(
    (reply: string) =>
      unwrap(api.POST("/api/v1/conversations/{id}/messages", { ...path, body: { text: reply } })),
    { refresh, onSuccess: () => setText("") },
  );

  return (
    <Loadable query={chat} rows={8}>
      {(c) => {
        const mine = c.assigned_agent === user.name;
        const submit = (event: FormEvent) => {
          event.preventDefault();
          if (mine && text.trim()) send.mutate(text.trim());
        };
        return (
          <div className="flex flex-wrap items-stretch gap-4">
            <Card className="flex flex-[2_1_420px] flex-col" aria-label="Conversation">
              <div className="flex flex-wrap items-center gap-2.5 border-b border-line-soft px-5 py-4">
                <div className="min-w-[160px] flex-1">
                  <h2 className="text-base font-bold">{c.customer_name}</h2>
                  <p className="text-[13px] text-muted">Website chat · signed in with email code</p>
                </div>
                {can("chats:handle") && c.status !== "resolved" && !c.assigned_agent && (
                  <Button
                    variant="primary"
                    disabled={takeover.isPending}
                    onClick={() => takeover.mutate()}
                  >
                    Take over chat
                  </Button>
                )}
                {mine && (
                  <>
                    <Chip tone="accent">You are in this chat</Chip>
                    <Button small onClick={() => handBack.mutate()}>
                      Hand back to AI
                    </Button>
                    <Button small onClick={() => resolve.mutate()}>
                      Resolve
                    </Button>
                  </>
                )}
                {c.assigned_agent && !mine && <Chip tone="accent">With {c.assigned_agent}</Chip>}
              </div>
              <ol
                className="flex flex-1 flex-col gap-3 bg-surface-3 p-5"
                aria-live="polite"
                aria-label="Messages"
              >
                {c.messages.map((message) => (
                  <ChatBubble key={message.id} message={message} />
                ))}
              </ol>
              <form
                onSubmit={submit}
                className="flex gap-2.5 border-t border-line-soft px-5 py-3.5"
              >
                <label htmlFor="reply" className="sr-only">
                  Message
                </label>
                <input
                  id="reply"
                  className={inputClass}
                  disabled={!mine}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  placeholder={
                    mine
                      ? `Type your reply to ${c.customer_name}`
                      : "Take over the chat to reply yourself"
                  }
                />
                <Button
                  type="submit"
                  variant="accent"
                  disabled={!mine || !text.trim() || send.isPending}
                >
                  Send
                </Button>
              </form>
            </Card>
            <Card className="flex flex-[1_1_220px] flex-col gap-3.5 p-[18px]" aria-label="Customer">
              <h2 className="text-xs font-semibold tracking-[0.1em] text-muted uppercase">
                Customer record
              </h2>
              <div>
                <p className="text-base font-bold">{c.customer_name}</p>
                <p className="text-[13px] break-all text-muted">{c.customer.email}</p>
              </div>
              <dl className="grid grid-cols-[1fr_auto] gap-2 text-[13.5px]">
                <dt className="text-muted">Customer since</dt>
                <dd className="font-semibold">{c.customer.customer_since}</dd>
                <dt className="text-muted">Orders</dt>
                <dd className="font-semibold">{c.customer.orders}</dd>
                <dt className="text-muted">Open order</dt>
                <dd className="font-mono font-semibold">{c.customer.open_order ?? "none"}</dd>
                <dt className="text-muted">Mood</dt>
                <dd className="font-semibold">{c.customer.mood}</dd>
              </dl>
              <p className="text-[12.5px] text-muted">
                Read-only from your customer database. MailDesk AI never changes it.
              </p>
              <Link href={`/audit?trace=${c.trace_id}`} className="font-semibold">
                See trace for this chat
              </Link>
            </Card>
          </div>
        );
      }}
    </Loadable>
  );
}

export default function ChatsPage() {
  const { params, set } = useUrlState();
  const stats = useQuery({
    queryKey: ["conversation-stats"],
    queryFn: () => unwrap(api.GET("/api/v1/conversations/stats")),
    refetchInterval: LIVE_REFETCH_MS,
  });
  const list = useInfiniteQuery({
    queryKey: ["conversations"],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/conversations", { params: { query: { cursor: pageParam, limit: 50 } } }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: LIVE_REFETCH_MS,
  });
  const items = list.data?.pages.flatMap((p) => p.items) ?? [];
  const selected = params.get("c") ?? items[0]?.id;

  return (
    <>
      <PageHeader
        title="Chats"
        intro="Live and past chats from your website widget. The AI answers in seconds; you can step in any time."
      >
        {stats.data && (
          <div className="flex flex-wrap gap-2">
            <Chip tone="topic">{stats.data.live} live now</Chip>
            <Chip tone="waiting">{stats.data.waiting_person} asking for a person</Chip>
          </div>
        )}
      </PageHeader>
      <div className="flex flex-wrap items-start gap-4">
        <Card className="flex-[1_1_260px] overflow-hidden" aria-label="Chat sessions">
          <Loadable
            query={list}
            rows={6}
            isEmpty={() => items.length === 0}
            empty={<EmptyState title="No chats yet" />}
          >
            {() => (
              <>
                {items.map((c) => (
                  <ListRow
                    key={c.id}
                    selected={c.id === selected}
                    onSelect={() => set({ c: c.id })}
                  >
                    <Avatar name={c.customer_name} text={initials(c.customer_name)} />
                    <span className="min-w-0 flex-1">
                      <span className="flex items-baseline gap-1.5">
                        <span className="font-semibold">{c.customer_name}</span>
                        <span className="ml-auto font-mono text-xs text-muted">
                          {formatTime(c.last_at)}
                        </span>
                      </span>
                      <span className="mt-0.5 mb-1.5 block truncate text-[13px] text-ink-2">
                        {c.last_text}
                      </span>
                      <Chip tone={STATUS[c.status].tone}>{STATUS[c.status].label}</Chip>
                    </span>
                  </ListRow>
                ))}
                {list.hasNextPage && (
                  <div className="p-3 text-center">
                    <Button small onClick={() => void list.fetchNextPage()}>
                      Load more
                    </Button>
                  </div>
                )}
              </>
            )}
          </Loadable>
        </Card>
        <div className="min-w-0 flex-[3_1_520px]">
          {selected ? (
            <Conversation key={selected} id={selected} />
          ) : (
            <Card>
              <EmptyState title="Choose a chat to see it here" />
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
