"use client";

import { Card, EmptyState, cx } from "@/components/ui/basics";
import { useSampleMode } from "@/lib/sample";
import { journeyNext, journeySteps } from "@/mocks/seed-ai-health";

/**
 * The improvement story is not recorded anywhere real yet, so it is demo-only. In real mode the
 * tab says so instead of inventing steps or scores.
 */
export function JourneyPanel() {
  const sample = useSampleMode();
  if (!sample) {
    return (
      <Card aria-label="Improvement journey">
        <EmptyState title="Not measured yet">
          The step-by-step story of how the AI improved will show here.
        </EmptyState>
      </Card>
    );
  }
  return (
    <Card aria-label="Improvement journey" className="p-5 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-display text-xl font-bold">How we improved the AI so far</h2>
          <p className="mt-1 text-sm text-muted">
            We have not re-trained the model’s weights yet. Accuracy came from better prompts,
            better test data, fixes and human corrections.
          </p>
        </div>
        <ul data-testid="journey-legend" className="flex flex-wrap gap-4 text-xs text-ink-2">
          <Key className="bg-green-text">Done</Key>
          <Key className="bg-orange">Eval checkpoint</Key>
          <Key className="border border-dashed border-line-strong">Next</Key>
        </ul>
      </div>
      <ol className="mt-6 grid gap-5 lg:grid-cols-7 lg:gap-2">
        {journeySteps.map((item, index) => {
          const checkpoint = item.state === "checkpoint";
          const step = journeySteps.slice(0, index + 1).filter((x) => x.state === "done").length;
          const node = checkpoint ? (/^Prompt (v\d+)/.exec(item.title)?.[1] ?? "") : String(step);
          return (
            <li
              key={item.title}
              data-testid="journey-step"
              data-state={item.state}
              className="flex gap-3 lg:flex-col lg:items-center lg:text-center"
            >
              <span
                aria-hidden="true"
                className={cx(
                  "flex size-9 shrink-0 items-center justify-center rounded-full text-xs font-bold text-white",
                  checkpoint ? "bg-orange-text" : "bg-green-text",
                )}
              >
                {node}
              </span>
              <div>
                <p className="text-sm font-bold">
                  {item.title}
                  <span className="sr-only">{checkpoint ? " Eval checkpoint" : " Done"}</span>
                </p>
                <p className="mt-1 text-xs text-muted">{item.text}</p>
                {item.scores && (
                  <p
                    data-testid="journey-scores"
                    className="mt-2 inline-flex flex-col rounded-box border border-line bg-surface-2 px-2 py-1 text-left font-mono text-[11px]"
                  >
                    {item.scores.map((score) => (
                      <span key={score}>{score}</span>
                    ))}
                  </p>
                )}
              </div>
            </li>
          );
        })}
      </ol>
      <ul className="mt-6 grid gap-3 lg:grid-cols-3">
        {journeyNext.map((card, index) => (
          <li
            key={card.lead}
            data-testid="journey-next"
            className="flex gap-3 rounded-box bg-blue-pale p-4 text-sm text-blue-text"
          >
            <span
              aria-hidden="true"
              className="flex size-6 shrink-0 items-center justify-center rounded-full bg-blue-text text-xs font-bold text-white"
            >
              {index + 1}
            </span>
            <p>
              <strong>{card.lead}</strong> {card.text}
            </p>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Key({ className, children }: { className: string; children: string }) {
  return (
    <li className="flex items-center gap-1.5">
      <span aria-hidden="true" className={cx("size-2.5 rounded-full", className)} />
      {children}
    </li>
  );
}
