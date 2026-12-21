"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { api, ApiError, unwrap, type Schemas } from "@/api/client";
import { usePendingCount } from "@/components/Shell";
import {
  Button,
  Card,
  CheckChips,
  Chip,
  EmptyState,
  FactsBox,
  Field,
  inputClass,
  ListRow,
  Loadable,
  PageHeader,
} from "@/components/ui/basics";
import { Modal, ModalActions } from "@/components/ui/overlays";
import { formatAge } from "@/lib/format";
import { useAction } from "@/lib/query";
import { useRedact } from "@/lib/redact-context";
import { useSession } from "@/lib/session";
import { useUrlState } from "@/lib/url";

const channelName = (channel: Schemas["ReviewItem"]["channel"]) =>
  channel === "email" ? "Email" : "Chat";

const REFRESH = [["reviews"], ["review-count"]];

const without = <T,>(record: Record<string, T>, key: string): Record<string, T> =>
  Object.fromEntries(Object.entries(record).filter(([id]) => id !== key));

type Dialog = { kind: "reject" | "assign"; item: Schemas["ReviewItemDetail"] } | null;

function Reject({
  item,
  onSubmit,
  onClose,
}: {
  item: Schemas["ReviewItemDetail"];
  onSubmit: (reason: string) => void;
  onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  return (
    <Modal
      open
      onClose={onClose}
      title="Reject draft"
      description={`${item.customer_name}: ${item.subject}`}
    >
      <Field label="Why? (required)">
        <textarea
          className={`${inputClass} py-2`}
          rows={3}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
      </Field>
      <ModalActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="danger" disabled={!reason.trim()} onClick={() => onSubmit(reason.trim())}>
          Reject draft
        </Button>
      </ModalActions>
    </Modal>
  );
}

function Assign({
  onSubmit,
  onClose,
}: {
  onSubmit: (userId: string, name: string) => void;
  onClose: () => void;
}) {
  const users = useQuery({ queryKey: ["users"], queryFn: () => unwrap(api.GET("/api/v1/users")) });
  const [userId, setUserId] = useState("");
  return (
    <Modal open onClose={onClose} title="Assign to team">
      <Loadable query={users}>
        {(data) => (
          <Field label="Person">
            <select
              className={inputClass}
              value={userId}
              onChange={(e) => setUserId(e.target.value)}
            >
              <option value="">Choose a person</option>
              {data.items.map((user) => (
                <option key={user.id} value={user.id}>
                  {user.name}
                </option>
              ))}
            </select>
          </Field>
        )}
      </Loadable>
      <ModalActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button
          variant="primary"
          disabled={!userId}
          onClick={() =>
            onSubmit(userId, users.data?.items.find((u) => u.id === userId)?.name ?? "")
          }
        >
          Assign
        </Button>
      </ModalActions>
    </Modal>
  );
}

export default function ApprovalsPage() {
  const { can } = useSession();
  const { mask } = useRedact();
  const { params, set } = useUrlState();
  const pending = usePendingCount();
  const [dialog, setDialog] = useState<Dialog>(null);
  // Edited drafts are kept per item, so a refused approval does not lose the text.
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [unmatched, setUnmatched] = useState<Record<string, string[]>>({});
  const editor = useRef<HTMLTextAreaElement>(null);

  const list = useInfiniteQuery({
    queryKey: ["reviews", "queue"],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/api/v1/review-items", {
          params: { query: { status: "pending", cursor: pageParam, limit: 50 } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const items = list.data?.pages.flatMap((p) => p.items) ?? [];
  const selectedId = params.get("item") ?? items[0]?.id;
  const detail = useQuery({
    queryKey: ["review", selectedId],
    enabled: !!selectedId,
    queryFn: () =>
      unwrap(api.GET("/api/v1/review-items/{id}", { params: { path: { id: selectedId! } } })),
  });
  const item = detail.data;
  // Only a draft that can be shown may be approved or edited here.
  const hasDraft = (candidate: Schemas["ReviewItemDetail"]) =>
    candidate.draft.state === "draft" &&
    !candidate.draft.unavailable &&
    candidate.draft.body !== null;
  const editing = item ? edits[item.id] !== undefined : false;

  const select = (id: string | null, mode: "push" | "replace" = "push") => set({ item: id }, mode);
  /** After a decision, move on to the next item in the queue. */
  const advance = (id: string) => {
    const index = items.findIndex((i) => i.id === id);
    select((items[index + 1] ?? items[index - 1])?.id ?? null, "replace");
  };

  const approve = useAction(
    ({ target, body }: { target: Schemas["ReviewItemDetail"]; body?: string }) =>
      unwrap(
        api.POST("/api/v1/review-items/{id}/approve", {
          params: { path: { id: target.id } },
          body: { version: target.version, body },
        }),
      ),
    {
      success: "Approved and sent. The reply is encrypted and on its way.",
      removes: { key: ["reviews", "queue"], id: ({ target }) => target.id },
      refresh: REFRESH,
      onError: (error, { target }) => {
        if (error instanceof ApiError && error.code === "grounding_failed") {
          setUnmatched((current) => ({ ...current, [target.id]: error.unmatched }));
          select(target.id, "replace");
        }
      },
    },
  );
  const reject = useAction(
    ({ target, reason }: { target: Schemas["ReviewItemDetail"]; reason: string }) =>
      unwrap(
        api.POST("/api/v1/review-items/{id}/reject", {
          params: { path: { id: target.id } },
          body: { version: target.version, reason },
        }),
      ),
    {
      success: "Draft rejected. It moved to the team queue for a manual reply.",
      removes: { key: ["reviews", "queue"], id: ({ target }) => target.id },
      refresh: REFRESH,
    },
  );
  const assign = useAction(
    ({ target, userId }: { target: Schemas["ReviewItemDetail"]; userId: string; name: string }) =>
      unwrap(
        api.POST("/api/v1/review-items/{id}/assign", {
          params: { path: { id: target.id } },
          body: { version: target.version, user_id: userId },
        }),
      ),
    { success: ({ name }) => `Assigned to ${name}.`, refresh: [...REFRESH, ["review"]] },
  );

  const doApprove = () => {
    if (!item || !hasDraft(item) || !can("approvals:decide")) return;
    setUnmatched((current) => ({ ...current, [item.id]: [] }));
    approve.mutate({ target: item, body: edits[item.id] });
    advance(item.id);
  };
  const doEdit = () => {
    if (!item || !hasDraft(item) || !can("approvals:decide")) return;
    setEdits((current) => ({ ...current, [item.id]: current[item.id] ?? item.draft.body ?? "" }));
    requestAnimationFrame(() => editor.current?.focus());
  };
  const doReject = () => {
    if (item && can("approvals:decide")) setDialog({ kind: "reject", item });
  };
  const move = (by: 1 | -1) => {
    const index = items.findIndex((i) => i.id === selectedId);
    const next = items[index + by];
    if (next) select(next.id, "replace");
  };

  // Keyboard shortcuts: A approve, E edit, R reject, J next, K previous.
  const shortcuts: Record<string, () => void> = {
    a: doApprove,
    e: doEdit,
    r: doReject,
    j: () => move(1),
    k: () => move(-1),
  };
  const shortcutRef = useRef(shortcuts);
  useEffect(() => {
    shortcutRef.current = shortcuts;
  });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      if (event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
      if (target.closest("input, textarea, select, [role=dialog]")) return;
      const action = shortcutRef.current[event.key.toLowerCase()];
      if (!action) return;
      event.preventDefault();
      action();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const oldest = items[0];

  return (
    <>
      <PageHeader
        title="Needs your approval"
        intro="Only these messages wait for a person. The AI wrote a draft for each and says why it stopped."
      >
        {pending.data && !list.isError && (
          <span className="rounded-full border border-line bg-surface px-3.5 py-2 font-semibold">
            {pending.data.pending} waiting{oldest && ` · oldest ${formatAge(oldest.age_s)}`}
          </span>
        )}
      </PageHeader>
      <p className="-mt-2 text-[13px] text-muted max-md:hidden">
        Keys: <kbd>A</kbd> approve · <kbd>E</kbd> edit · <kbd>R</kbd> reject · <kbd>J</kbd> next ·{" "}
        <kbd>K</kbd> previous
      </p>
      <div className="flex flex-wrap items-start gap-4">
        <Card className="flex-[2_1_340px] overflow-hidden" aria-label="Queue">
          <Loadable
            query={list}
            rows={6}
            isEmpty={() => items.length === 0}
            empty={<EmptyState title="All caught up">Nothing is waiting for approval.</EmptyState>}
          >
            {() => (
              <>
                {items.map((row) => (
                  <ListRow
                    key={row.id}
                    selected={row.id === selectedId}
                    onSelect={() => select(row.id)}
                  >
                    <span className="flex min-w-0 flex-1 flex-col gap-1.5">
                      <span className="flex items-baseline gap-2">
                        <span className="font-semibold">{mask(row.customer_name)}</span>
                        <span className="text-xs text-muted">{channelName(row.channel)}</span>
                        <span className="ml-auto font-mono text-xs text-muted">
                          {formatAge(row.age_s)}
                        </span>
                      </span>
                      <span className="truncate">{mask(row.subject)}</span>
                      <span>
                        <Chip tone="waiting">{row.reason_text}</Chip>
                      </span>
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

        <Card className="flex-[3_1_460px]" aria-label="Selected message">
          {!selectedId || (list.data && items.length === 0) ? (
            <EmptyState title="Nothing selected" />
          ) : (
            <Loadable query={detail} rows={9}>
              {(current) => (
                <div className="flex flex-col gap-4 p-[22px]">
                  <div className="flex flex-wrap items-start gap-3">
                    <div className="min-w-[220px] flex-1">
                      <p className="text-[13px] text-muted">
                        {mask(current.customer_name)} · {mask(current.message.from_email)} ·{" "}
                        {channelName(current.channel)}
                      </p>
                      <h2 className="mt-1 font-display text-xl leading-snug font-bold">
                        {mask(current.subject)}
                      </h2>
                    </div>
                    <Chip tone="waiting">Stopped: {current.reason_text}</Chip>
                  </div>
                  <p className="rounded-box bg-surface-2 p-3.5 text-[14.5px] leading-relaxed text-ink-2">
                    {current.message.body_text}
                  </p>

                  <div>
                    <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
                      <h3 className="text-xs font-semibold tracking-[0.1em] text-muted uppercase">
                        AI draft reply
                      </h3>
                      <span className="text-xs text-muted">You can edit before sending</span>
                    </div>
                    {editing ? (
                      <textarea
                        ref={editor}
                        aria-label="Edit draft reply"
                        rows={8}
                        className="w-full rounded-box border-2 border-orange-border bg-surface p-3.5 text-[14.5px] leading-relaxed"
                        value={edits[current.id]}
                        onChange={(e) =>
                          setEdits((all) => ({ ...all, [current.id]: e.target.value }))
                        }
                      />
                    ) : hasDraft(current) ? (
                      <p className="rounded-box border-2 border-orange-border p-3.5 text-[14.5px] leading-relaxed whitespace-pre-line">
                        {current.draft.body}
                      </p>
                    ) : (
                      <p
                        role="status"
                        className="rounded-box border-2 border-orange-border p-3.5 text-[14.5px] leading-relaxed break-words"
                      >
                        {current.draft.unavailable
                          ? "The draft cannot be shown right now (the customer system could not be reached or the record changed). Open the message in the Inbox or try again."
                          : "No draft was written. Reply yourself."}
                      </p>
                    )}
                    {!!unmatched[current.id]?.length && (
                      <div
                        role="alert"
                        className="mt-2 rounded-box bg-red-pale p-3.5 text-red-text"
                      >
                        <p className="font-semibold">
                          Not sent. These are not in the customer record or approved documents:
                        </p>
                        <ul className="mt-1 list-disc pl-5 font-mono text-[13px]">
                          {unmatched[current.id]!.map((fact) => (
                            <li key={fact}>{fact}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>

                  <div className="flex flex-wrap gap-3">
                    <FactsBox
                      title="Facts used from customer records"
                      items={current.facts.flatMap((f) => (f.value === null ? [] : [f.value]))}
                    />
                    <FactsBox
                      title="Approved documents quoted"
                      items={current.documents.map((d) =>
                        [`${d.doc} ${d.version}`, d.section].filter(Boolean).join(" · "),
                      )}
                    />
                  </div>
                  <CheckChips checks={current.checks} />

                  {can("approvals:decide") || can("approvals:assign") ? (
                    <div className="flex flex-wrap gap-2.5">
                      {can("approvals:decide") && (
                        <>
                          <Button
                            variant="primary"
                            disabled={!hasDraft(current)}
                            onClick={doApprove}
                          >
                            Approve and send
                          </Button>
                          {editing ? (
                            <Button
                              onClick={() => {
                                setEdits((all) => without(all, current.id));
                                setUnmatched((all) => without(all, current.id));
                              }}
                            >
                              Discard edit
                            </Button>
                          ) : (
                            <Button disabled={!hasDraft(current)} onClick={doEdit}>
                              Edit draft
                            </Button>
                          )}
                        </>
                      )}
                      <Button onClick={() => setDialog({ kind: "assign", item: current })}>
                        Assign to team
                      </Button>
                      {can("approvals:decide") && (
                        <Button variant="danger-outline" onClick={doReject}>
                          Reject draft
                        </Button>
                      )}
                    </div>
                  ) : (
                    <p className="text-muted">Your role can read this queue but not act on it.</p>
                  )}
                  <p className="text-[13px] text-ink-2">
                    {current.confidence === null
                      ? "AI confidence not measured"
                      : `AI confidence ${current.confidence.toFixed(2)}`}{" "}
                    ·{" "}
                    <Link href={`/audit?trace=${current.trace_id}`} className="underline">
                      See full trace
                    </Link>
                  </p>
                  <p className="text-[12.5px] text-muted">
                    Your choice is saved to the audit log and teaches the AI for next time.
                  </p>
                </div>
              )}
            </Loadable>
          )}
        </Card>
      </div>

      {dialog?.kind === "reject" && (
        <Reject
          item={dialog.item}
          onClose={() => setDialog(null)}
          onSubmit={(reason) => {
            reject.mutate({ target: dialog.item, reason });
            advance(dialog.item.id);
            setDialog(null);
          }}
        />
      )}
      {dialog?.kind === "assign" && (
        <Assign
          onClose={() => setDialog(null)}
          onSubmit={(userId, name) => {
            assign.mutate({ target: dialog.item, userId, name });
            setDialog(null);
          }}
        />
      )}
    </>
  );
}
