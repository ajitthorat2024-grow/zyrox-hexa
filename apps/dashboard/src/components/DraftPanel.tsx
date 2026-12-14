"use client";

import { useQuery } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import { Chip } from "@/components/ui/basics";
import { useRedact } from "@/lib/redact-context";

const UNAVAILABLE = "The customer system could not be reached, so the draft cannot be shown now.";

/** The AI's draft for one email, read only: why, how sure, which facts, which checks. Never sent. */
export function DraftPanel({ id }: { id: string }) {
  const { mask } = useRedact();
  const draft = useQuery({
    queryKey: ["draft", id],
    queryFn: () => unwrap(api.GET("/api/v1/messages/{id}/draft", { params: { path: { id } } })),
  });
  const d = draft.data;
  if (!d || d.state === "none") return null;
  return (
    <section
      aria-labelledby="draft-heading"
      className="rounded-box border border-line-strong p-3.5 wrap-anywhere"
    >
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <h3
          id="draft-heading"
          className="text-[11.5px] font-bold tracking-[0.06em] text-muted uppercase"
        >
          Draft reply
        </h3>
        {d.review_status === "pending" && <Chip tone="waiting">Needs approval</Chip>}
      </div>
      <p className="text-[13px] font-semibold text-muted">Draft only. Nothing is sent.</p>
      {d.state === "person" && <p className="mt-2 font-semibold">A person will answer this</p>}
      <p className="mt-2">{d.reason_text}</p>
      {d.confidence !== null && (
        <p className="mt-1 text-muted">Confidence {Math.round(d.confidence * 100)}%</p>
      )}
      {d.unavailable && <p className="mt-3 text-muted">{UNAVAILABLE}</p>}
      {d.state === "draft" && !d.unavailable && (
        <>
          <dl className="mt-3 grid grid-cols-[110px_1fr] gap-2">
            {d.facts.map((fact) => (
              <div key={fact.label} className="contents">
                <dt className="text-muted">{fact.label}</dt>
                <dd>
                  <span className="font-semibold">{mask(fact.value ?? "")}</span>
                  <span className="block font-mono text-xs text-muted">{fact.source}</span>
                </dd>
              </div>
            ))}
          </dl>
          {d.body && (
            <p className="mt-3 rounded-box border border-green-border bg-green-wash p-3 leading-relaxed whitespace-pre-line">
              {mask(d.body)}
            </p>
          )}
        </>
      )}
      {d.checks.length > 0 && (
        <ul className="mt-3 grid gap-1" aria-label="Checks">
          {d.checks.map((check) => (
            <li key={check.gate} className="flex flex-wrap items-baseline gap-2">
              <span className="font-mono text-xs text-muted">{check.gate}</span>
              <span>{check.name}</span>
              <span className="ml-auto font-semibold">{check.passed ? "Passed" : "Failed"}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
