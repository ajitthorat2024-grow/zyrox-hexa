"use client";

import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { api, unwrap, type Schemas } from "@/api/client";
import {
  Avatar,
  Button,
  buttonClass,
  CapsHeading,
  Card,
  Chip,
  EmptyState,
  Field,
  FilterChips,
  inputClass,
  ListRow,
  Loadable,
  PageHeader,
  type Tone,
} from "@/components/ui/basics";
import { DraftPanel } from "@/components/DraftPanel";
import { Modal, ModalActions, useToast } from "@/components/ui/overlays";
import {
  formatMoney,
  formatNumber,
  formatPreciseTime,
  formatShortDate,
  formatTime,
  initials,
} from "@/lib/format";
import { LIVE_REFETCH_MS, useAction } from "@/lib/query";
import { useRedact } from "@/lib/redact-context";
import { useSession } from "@/lib/session";
import { useUrlState } from "@/lib/url";

const STATUS: Record<Schemas["MessageSummary"]["status"], { label: string; tone: Tone }> = {
  auto_replied: { label: "Auto-replied", tone: "success" },
  waiting_approval: { label: "Needs approval", tone: "waiting" },
  with_person: { label: "Sent to a person", tone: "danger" },
};

const ACTION_WORDS = {
  action_needed: "Yes, action needed",
  info_only: "No, for information",
  promotional: "No, promotional",
} as const;
const confidenceWord = (value: number) => (value >= 0.9 ? "high" : value >= 0.7 ? "medium" : "low");

function CorrectTopic({
  id,
  current,
  topics,
  onClose,
}: {
  id: string;
  current: string;
  topics: string[];
  onClose: () => void;
}) {
  const [topic, setTopic] = useState(current);
  const [reason, setReason] = useState("");
  const changed = topic !== current;
  const correct = useAction(
    () =>
      unwrap(
        api.POST("/api/v1/messages/{id}/corrections", {
          params: { path: { id } },
          body: { field: "topic", new_value: topic, reason: changed ? reason.trim() : "" },
        }),
      ),
    {
      success: changed ? "Topic corrected. Thank you, this trains the AI." : "Thank you, saved.",
      refresh: [["messages"], ["message", id]],
      onSuccess: onClose,
    },
  );
  return (
    <Modal open onClose={onClose} title="Correct the topic">
      <Field label="Topic">
        <select className={inputClass} value={topic} onChange={(e) => setTopic(e.target.value)}>
          {topics.map((name) => (
            <option key={name}>{name}</option>
          ))}
        </select>
      </Field>
      <Field
        label={changed ? "Why is it wrong? (required)" : "Why is it wrong? (not needed to confirm)"}
      >
        <input className={inputClass} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <ModalActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button
          variant="primary"
          disabled={(changed && !reason.trim()) || correct.isPending}
          onClick={() => correct.mutate()}
        >
          {changed ? "Save correction" : "Topic is correct"}
        </Button>
      </ModalActions>
    </Modal>
  );
}

function Escalate({ id, onClose }: { id: string; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const escalate = useAction(
    () =>
      unwrap(
        api.POST("/api/v1/messages/{id}/escalate", {
          params: { path: { id } },
          body: { reason: reason.trim() },
        }),
      ),
    {
      success: "Sent to a person. It is now in Needs approval.",
      refresh: [["messages"], ["message", id], ["reviews"], ["review-count"]],
      onSuccess: onClose,
    },
  );
  return (
    <Modal open onClose={onClose} title="Send to a person">
      <Field label="Why does a person need to look?">
        <input className={inputClass} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <ModalActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button
          variant="primary"
          disabled={!reason.trim() || escalate.isPending}
          onClick={() => escalate.mutate()}
        >
          Send to a person
        </Button>
      </ModalActions>
    </Modal>
  );
}

const MATCH_WORDS: Record<string, string> = {
  email: "Matched by email",
  order_id: "Matched by order number",
  phone: "Matched by phone number",
};

/** Who the sender is in the client's own records. Fetched live; the API never stores it. */
function CustomerPanel({ customer }: { customer: Schemas["CustomerMatch"] | null }) {
  const { mask } = useRedact();
  const verified = customer?.owner_verified === true;
  const refund = customer?.refund;
  return (
    <section
      aria-labelledby="customer-heading"
      className="rounded-box border border-line-strong p-3.5"
    >
      <h3
        id="customer-heading"
        className="mb-2 text-[11.5px] font-bold tracking-[0.06em] text-muted uppercase"
      >
        Customer
      </h3>
      {!customer ? (
        <p className="text-muted">Not looked up yet.</p>
      ) : (
        <div className="grid gap-1.5 wrap-anywhere">
          <p className="font-semibold">{verified ? mask(customer.display) : customer.display}</p>
          {verified && (
            <p className="text-muted">{MATCH_WORDS[customer.match_method] ?? "Matched"}</p>
          )}
          {verified && refund && (
            <dl className="mt-1 grid grid-cols-[110px_1fr] gap-2">
              <dt className="text-muted">Refund</dt>
              <dd className="font-mono text-[13px]">{refund.refund_id}</dd>
              <dt className="text-muted">Amount</dt>
              <dd className="font-semibold">
                {formatMoney({ amount: refund.amount, currency: refund.currency })}
              </dd>
              <dt className="text-muted">Status</dt>
              <dd>
                {refund.status}
                {refund.expected_by ? ` · expected by ${formatShortDate(refund.expected_by)}` : ""}
              </dd>
            </dl>
          )}
          {verified && !refund && <p className="text-muted">No refund on record.</p>}
        </div>
      )}
    </section>
  );
}

function Attachments({ items }: { items: Schemas["Attachment"][] }) {
  const toast = useToast();
  const open = async (id: string) => {
    try {
      const link = await unwrap(
        api.GET("/api/v1/attachments/{id}/url", { params: { path: { id } } }),
      );
      window.open(link.url, "_blank", "noopener");
    } catch (error) {
      toast((error as Error).message, "error");
    }
  };
  return (
    <ul className="flex flex-wrap gap-2" aria-label="Attachments">
      {items.map((file) => (
        <li key={file.id}>
          <Button small disabled={file.scan !== "clean"} onClick={() => void open(file.id)}>
            {file.name}
            {file.scan === "pending" && " (virus scan running)"}
            {file.scan === "infected" && " (blocked: virus)"}
          </Button>
        </li>
      ))}
    </ul>
  );
}

/** The person's name; the address only when the mail came without one. */
function senderName(m: { from_name: string; from_email: string }) {
  return m.from_name.trim() || m.from_email;
}

function Detail({ id }: { id: string }) {
  const { can } = useSession();
  const { mask } = useRedact();
  const [dialog, setDialog] = useState<"topic" | "escalate" | null>(null);
  const message = useQuery({
    queryKey: ["message", id],
    queryFn: () => unwrap(api.GET("/api/v1/messages/{id}", { params: { path: { id } } })),
  });
  // A correction may only pick from the topics of the mailbox the email arrived in.
  const kind = message.data?.mailbox_type ?? "company";
  const topicNames = useQuery({
    queryKey: ["topics", kind],
    queryFn: () => unwrap(api.GET("/api/v1/topics", { params: { query: { mailbox_type: kind } } })),
    enabled: message.isSuccess,
  });
  const topics = topicNames.data ?? [];
  const confirm = useAction(
    (topic: string) =>
      unwrap(
        api.POST("/api/v1/messages/{id}/corrections", {
          params: { path: { id } },
          body: { field: "topic", new_value: topic, reason: "" },
        }),
      ),
    {
      success: "Thank you, saved.",
      refresh: [["messages"], ["message", id]],
    },
  );

  return (
    <Loadable query={message} rows={8}>
      {(m) => (
        <div className="flex flex-col gap-4 p-[22px]">
          <div className="sticky top-0 z-10 -mx-[22px] -mt-[22px] border-b border-line-strong bg-surface px-[22px] py-3.5">
            <p className="text-[13px] text-muted">
              <span title={mask(m.from_email)} data-testid="sender">
                {mask(senderName(m))}
              </span>{" "}
              · {formatTime(m.received_at)}
            </p>
            <h2 className="mt-1 font-display text-xl leading-snug font-bold">{mask(m.subject)}</h2>
            {can("messages:correct") && (
              <div
                className="mt-2.5 flex flex-wrap items-center gap-2.5"
                data-testid="label-actions"
              >
                <Button
                  disabled={!m.classification || confirm.isPending}
                  onClick={() => setDialog("topic")}
                >
                  Change topic
                </Button>
                <Button
                  variant="primary"
                  disabled={!m.classification || confirm.isPending}
                  onClick={() => confirm.mutate(m.classification?.topic ?? "")}
                >
                  Topic is correct
                </Button>
              </div>
            )}
          </div>
          <p className="rounded-box bg-surface-2 p-3.5 text-[14.5px] leading-relaxed text-ink-2">
            {mask(m.body_text)}
          </p>
          {m.attachments.length > 0 && <Attachments items={m.attachments} />}
          {m.assist && (
            <div className="rounded-box border border-line-strong p-3.5" data-testid="assist">
              <CapsHeading>Needs you</CapsHeading>
              <p className="leading-relaxed whitespace-pre-line">{mask(m.assist.summary)}</p>
              <p className="mt-2 text-[14px] text-ink-2">
                <strong>Why it matters:</strong> {mask(m.assist.why_it_matters)}
              </p>
              {m.assist.due_date && (
                <p className="mt-1 text-[14px] text-ink-2">
                  <strong>Due:</strong> {m.assist.due_date}
                </p>
              )}
              <p className="mt-3 text-[13px] font-bold text-muted">
                Suggested reply · a draft, never sent
              </p>
              <p className="mt-1 rounded-box bg-surface-2 p-3 leading-relaxed whitespace-pre-line">
                {mask(m.assist.draft_reply)}
              </p>
            </div>
          )}
          <div>
            <CapsHeading>What the AI understood</CapsHeading>
            {m.classification ? (
              <dl className="grid grid-cols-[110px_1fr] gap-2">
                <dt className="text-muted">Topic</dt>
                <dd className="font-semibold">
                  {m.classification.topic} · {m.classification.intent}
                </dd>
                <dt className="text-muted">Found in email</dt>
                <dd className="font-mono text-[13px]">
                  {m.classification.entities.map((e) => `${e.type} ${mask(e.value)}`).join(" · ")}
                </dd>
                {m.classification.action_level && (
                  <>
                    <dt className="text-muted">Needs you?</dt>
                    <dd className="font-semibold">{ACTION_WORDS[m.classification.action_level]}</dd>
                  </>
                )}
                <dt className="text-muted">
                  {m.classification.agreement ? "Agreement" : "Confidence"}
                </dt>
                <dd className="font-semibold">
                  {m.classification.agreement
                    ? `${m.classification.agreement} of ${m.classification.runs ?? 3} AI answers agreed`
                    : `${m.classification.confidence.toFixed(2)} (${confidenceWord(m.classification.confidence)})`}
                </dd>
                {m.classification.reason && (
                  <>
                    <dt className="text-muted">Why</dt>
                    <dd>{mask(m.classification.reason)}</dd>
                  </>
                )}
                {m.classification.corrected && (
                  <>
                    <dt className="text-muted">Checked</dt>
                    <dd className="font-semibold">Checked by a person</dd>
                  </>
                )}
                {m.classification.needs_person && (
                  <>
                    <dt className="text-muted">Next</dt>
                    <dd className="font-semibold">A person should check this one</dd>
                  </>
                )}
              </dl>
            ) : m.ai_state === "waiting_for_ai" ? (
              <p className="text-muted">
                Waiting for the AI. It could not be reached, so we will try again soon.
              </p>
            ) : (
              <p className="text-muted">Not read by the AI yet. A person will look at this one.</p>
            )}
          </div>
          <CustomerPanel customer={m.customer} />
          <DraftPanel id={id} />
          {m.reply && (
            <div className="rounded-box border border-green-border bg-green-wash p-3.5">
              <p className="mb-1.5 text-[13px] font-bold text-green-text">
                {m.reply.state === "sent" &&
                  `Reply sent automatically${m.reply.sent_at ? ` · ${formatPreciseTime(m.reply.sent_at)}` : ""}`}
                {m.reply.state === "draft" && "Draft ready · waiting for your approval"}
                {m.reply.state === "none" && "No auto-reply · a person will answer"}
              </p>
              <p className="leading-relaxed whitespace-pre-line">{m.reply.body}</p>
            </div>
          )}
          <div className="flex flex-wrap gap-2.5">
            <Link href={`/audit?trace=${m.trace_id}`} className={buttonClass("primary")}>
              See full trace
            </Link>
            {can("messages:escalate") && m.status !== "with_person" && (
              <Button onClick={() => setDialog("escalate")}>Send to a person</Button>
            )}
          </div>
          {dialog === "topic" && (
            <CorrectTopic
              id={id}
              current={m.classification?.topic ?? ""}
              topics={topics}
              onClose={() => setDialog(null)}
            />
          )}
          {dialog === "escalate" && <Escalate id={id} onClose={() => setDialog(null)} />}
        </div>
      )}
    </Loadable>
  );
}

export default function InboxPage() {
  const { mask } = useRedact();
  const { params, set } = useUrlState();
  const topic = params.get("topic") ?? "All";
  const q = params.get("q") ?? "";
  const needsYou = params.get("show") === "needs_you";

  const counts = useQuery({
    queryKey: ["messages", "counts", needsYou, q],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/messages/topic-counts", {
          params: { query: { needs_you: needsYou || undefined, q: q || undefined } },
        }),
      ),
    refetchInterval: LIVE_REFETCH_MS,
    placeholderData: keepPreviousData,
  });
  const list = useInfiniteQuery({
    queryKey: ["messages", "list", topic, q, needsYou],
    refetchInterval: LIVE_REFETCH_MS,
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/messages", {
          params: {
            query: {
              topic: topic === "All" ? undefined : topic,
              q: q || undefined,
              needs_you: needsYou || undefined,
              cursor: pageParam,
              limit: 50,
            },
          },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });

  // Load the next page when the end of the list scrolls into view.
  const sentinel = useRef<HTMLDivElement>(null);
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = list;
  useEffect(() => {
    const node = sentinel.current;
    if (!node || !hasNextPage) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries[0]?.isIntersecting && !isFetchingNextPage) void fetchNextPage();
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage]);

  const items = list.data?.pages.flatMap((p) => p.items) ?? [];
  const selected = params.get("msg") ?? items[0]?.id;

  return (
    <>
      <PageHeader
        title="Inbox"
        intro="Every email that reached you and passed the spam filter. AI topics and automatic replies are not switched on yet, so every email waits for a person."
      />
      <FilterChips
        label="Show"
        value={needsYou ? "needs_you" : "all"}
        onChange={(value) => set({ show: value === "needs_you" ? "needs_you" : null, msg: null })}
        options={[
          { value: "all", label: "All emails" },
          { value: "needs_you", label: "Needs you" },
        ]}
      />
      <FilterChips
        label="Filter by AI topic"
        value={topic}
        onChange={(value) => set({ topic: value === "All" ? null : value, msg: null })}
        options={Object.entries(counts.data ?? { All: 0 }).map(([name, count]) => ({
          value: name,
          label: name,
          count: formatNumber(count),
        }))}
      />
      {q && (
        <p className="flex flex-wrap items-center gap-2">
          Showing results for <strong>{q}</strong>
          <Button small onClick={() => set({ q: null, msg: null })}>
            Clear search
          </Button>
        </p>
      )}
      <div className="flex flex-wrap items-start gap-4">
        <Card className="flex-[3_1_480px] overflow-hidden" aria-label="Emails">
          <Loadable
            query={list}
            rows={7}
            isEmpty={() => items.length === 0}
            empty={<EmptyState title="No emails here">Try another topic or search.</EmptyState>}
          >
            {() => (
              <>
                {items.map((m) => (
                  <ListRow
                    key={m.id}
                    selected={m.id === selected}
                    onSelect={() => set({ msg: m.id })}
                  >
                    <Avatar name={senderName(m)} text={initials(senderName(m))} />
                    <span className="flex min-w-0 flex-1 flex-col gap-1">
                      <span className="flex items-baseline gap-2">
                        <span className="font-semibold">{mask(senderName(m))}</span>
                        <span className="ml-auto font-mono text-xs text-muted">
                          {formatTime(m.received_at)}
                        </span>
                      </span>
                      <span className="truncate font-medium">{mask(m.subject)}</span>
                      <span className="flex flex-wrap gap-1.5">
                        {m.topic && <Chip tone="topic">{m.topic}</Chip>}
                        {m.ai_state === "waiting_for_ai" ? (
                          <Chip tone="waiting">Waiting for the AI</Chip>
                        ) : (
                          <Chip tone={STATUS[m.status].tone}>{STATUS[m.status].label}</Chip>
                        )}
                        {m.has_attachments && <Chip>Attachment</Chip>}
                      </span>
                    </span>
                  </ListRow>
                ))}
                {hasNextPage && (
                  <div ref={sentinel} className="p-3 text-center">
                    <Button
                      small
                      disabled={isFetchingNextPage}
                      onClick={() => void fetchNextPage()}
                    >
                      Load more
                    </Button>
                  </div>
                )}
              </>
            )}
          </Loadable>
        </Card>
        <Card className="flex-[2_1_360px]" aria-label="Selected email">
          {selected ? (
            <Detail key={selected} id={selected} />
          ) : (
            <EmptyState title="Choose an email to see it here" />
          )}
        </Card>
      </div>
    </>
  );
}
