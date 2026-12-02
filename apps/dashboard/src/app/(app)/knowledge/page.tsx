"use client";

import { useQuery } from "@tanstack/react-query";
import { Upload } from "lucide-react";
import { useState, type ChangeEvent, type FormEvent } from "react";

import { api, unwrap, type Schemas } from "@/api/client";
import {
  Button,
  Card,
  Chip,
  DataTable,
  EmptyState,
  H2,
  inputClass,
  Loadable,
  PageHeader,
  type Tone,
} from "@/components/ui/basics";
import { ConfirmDialog, type Confirmation } from "@/components/ui/overlays";
import { formatNumber } from "@/lib/format";
import { LIVE_REFETCH_MS, useAction } from "@/lib/query";
import { useSession } from "@/lib/session";

const STATUS: Record<Schemas["KbDocument"]["status"], { label: string; tone: Tone }> = {
  indexing: { label: "Being read", tone: "neutral" },
  waiting_approval: { label: "Waiting for approval", tone: "waiting" },
  approved: { label: "Approved", tone: "success" },
  retired: { label: "Retired", tone: "neutral" },
  failed: { label: "Could not read it", tone: "danger" },
};

const REFRESH = [["documents"]];

function AddDocument() {
  const [url, setUrl] = useState("");
  const upload = useAction(
    (file: File) =>
      unwrap(
        api.POST("/api/v1/kb/documents", {
          // The client only calls the serializer when there is a body.
          body: { file: file.name },
          bodySerializer: () => {
            const form = new FormData();
            form.append("file", file);
            return form;
          },
        }),
      ),
    { success: "Uploaded. It can be approved once it has been read.", refresh: REFRESH },
  );
  const link = useAction(() => unwrap(api.POST("/api/v1/kb/documents/link", { body: { url } })), {
    success: "Link added. It can be approved once it has been read.",
    refresh: REFRESH,
    onSuccess: () => setUrl(""),
  });
  const chosen = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file) upload.mutate(file);
    event.target.value = "";
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    link.mutate();
  };
  return (
    <div className="flex flex-col gap-3 rounded-card border-2 border-dashed border-line-strong bg-surface p-5">
      <div className="flex flex-wrap items-center gap-4">
        <span className="grid size-12 flex-none place-items-center rounded-[14px] bg-orange-pale">
          <Upload size={22} aria-hidden="true" />
        </span>
        <div className="min-w-[200px] flex-1">
          <p className="text-[15px] font-semibold">Upload a document</p>
          <p className="mt-0.5 text-[13px] text-muted">
            PDF, Word, Excel or web page link. Scanned files are read with OCR.
          </p>
        </div>
        <label className="inline-flex min-h-11 cursor-pointer items-center rounded-box bg-ink px-4 font-semibold text-white focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-blue">
          Choose file
          <input
            type="file"
            className="sr-only"
            accept=".pdf,.doc,.docx,.xls,.xlsx"
            onChange={chosen}
          />
        </label>
      </div>
      <form onSubmit={submit} className="flex flex-wrap gap-2">
        <input
          type="url"
          aria-label="Web page link"
          placeholder="https://example.com/help/returns"
          className={`${inputClass} flex-[1_1_220px]`}
          value={url}
          onChange={(e) => setUrl(e.target.value)}
        />
        <Button type="submit" disabled={!url || link.isPending}>
          Add web page
        </Button>
      </form>
    </div>
  );
}

function TestTheAi() {
  const [question, setQuestion] = useState("Can I return shoes after 15 days?");
  const test = useAction(() => unwrap(api.POST("/api/v1/kb/test-query", { body: { question } })));
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (question.trim()) test.mutate();
  };
  return (
    <Card className="flex flex-[2_1_320px] flex-col gap-3.5 p-[22px]" aria-labelledby="h-try">
      <H2 id="h-try">Test the AI</H2>
      <p className="text-[13.5px] text-muted">
        Ask a question the way a customer would. You will see the answer and the exact document part
        it used.
      </p>
      <form onSubmit={submit} className="flex flex-col gap-3">
        <input
          aria-label="Test question"
          className={inputClass}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
        />
        <Button type="submit" variant="primary" disabled={test.isPending || !question.trim()}>
          Ask
        </Button>
      </form>
      <div role="status">
        {test.data?.answer && (
          <div className="flex flex-col gap-2 rounded-box border border-green-border bg-green-wash p-3.5">
            <p className="leading-relaxed">{test.data.answer}</p>
            {test.data.sources.map((s) => (
              <p key={s.section} className="text-[12.5px] font-semibold text-blue-text">
                Source: {s.doc} {s.version} · {s.section} · match {s.score.toFixed(2)}
              </p>
            ))}
          </div>
        )}
        {test.data && !test.data.answer && (
          <p className="rounded-box bg-amber-pale p-3.5 font-semibold text-amber-text">
            No approved answer found
          </p>
        )}
      </div>
    </Card>
  );
}

export default function KnowledgePage() {
  const { can } = useSession();
  const [confirm, setConfirm] = useState<Confirmation | null>(null);
  const list = useQuery({
    queryKey: ["documents"],
    queryFn: () => unwrap(api.GET("/api/v1/kb/documents")),
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => d.status === "indexing") ? LIVE_REFETCH_MS : false,
  });
  const approve = useAction(
    (id: string) =>
      unwrap(api.POST("/api/v1/kb/documents/{id}/approve", { params: { path: { id } } })),
    { success: "Approved. The AI can answer from it now.", refresh: REFRESH },
  );
  const retire = useAction(
    (id: string) =>
      unwrap(api.POST("/api/v1/kb/documents/{id}/retire", { params: { path: { id } } })),
    { success: "Retired. The AI will no longer use it.", refresh: REFRESH },
  );

  return (
    <>
      <PageHeader
        title="Knowledge documents"
        intro="The AI only answers from documents your team has approved. Upload a new version and approve it to change what the AI says."
      />
      <div className="flex flex-wrap items-start gap-4">
        <div className="flex min-w-0 flex-[3_1_520px] flex-col gap-4">
          {can("knowledge:upload") && <AddDocument />}
          <Card aria-label="Documents">
            {list.data?.items.some((d) => d.status === "indexing") && (
              <div className="flex justify-end px-4 pt-3">
                <Button small onClick={() => void list.refetch()}>
                  Refresh
                </Button>
              </div>
            )}
            <Loadable
              query={list}
              rows={6}
              isEmpty={(d) => !d.items.length}
              empty={
                <EmptyState title="No documents yet">Upload your first policy or FAQ.</EmptyState>
              }
            >
              {(data) => (
                <DataTable
                  label="Documents"
                  columns={[
                    "Document",
                    "Version",
                    "Used in replies (30 days)",
                    "Status",
                    <span key="a">Action</span>,
                  ]}
                >
                  {data.items.map((d) => (
                    <tr key={d.id}>
                      <td>
                        <p className="font-semibold">{d.name}</p>
                        <p className="text-[12.5px] text-muted">
                          {[d.kind, d.note, `owner ${d.owner}`].filter(Boolean).join(" · ")}
                        </p>
                      </td>
                      <td className="font-mono text-[13px]">{d.version}</td>
                      <td className="font-mono text-[13px]">{formatNumber(d.used_30d)}</td>
                      <td>
                        <Chip tone={STATUS[d.status].tone}>{STATUS[d.status].label}</Chip>
                      </td>
                      <td className="text-right">
                        {can("knowledge:approve") && d.status === "waiting_approval" && (
                          <Button small variant="accent" onClick={() => approve.mutate(d.id)}>
                            Approve
                          </Button>
                        )}
                        {can("knowledge:approve") && d.status === "approved" && (
                          <Button
                            small
                            onClick={() =>
                              setConfirm({
                                title: `Retire ${d.name} ${d.version}?`,
                                description:
                                  "The AI will stop answering from this document at once.",
                                action: "Retire",
                                variant: "danger",
                                run: () => retire.mutate(d.id),
                              })
                            }
                          >
                            Retire
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </DataTable>
              )}
            </Loadable>
          </Card>
        </div>
        <TestTheAi />
      </div>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
    </>
  );
}
