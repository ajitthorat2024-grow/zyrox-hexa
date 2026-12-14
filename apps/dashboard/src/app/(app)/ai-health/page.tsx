"use client";

import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";

import { api, unwrap } from "@/api/client";
import { Card, Chip, EmptyState, Loadable, PageHeader, Skeleton } from "@/components/ui/basics";
import { LIVE_REFETCH_MS } from "@/lib/query";
import { useSampleMode } from "@/lib/sample";
import { useSession } from "@/lib/session";

import { ModelEvaluation, liveVersion } from "./hero";
import { OpsPanel, PrivacyPanel } from "./ops";
import { Tabs, type TabDef } from "./tabs";

type TabId = "evaluation" | "journey" | "ops" | "privacy";

const TABS: TabDef<TabId>[] = [
  { id: "evaluation", label: "1 · Evaluation" },
  { id: "journey", label: "2 · Improvement journey" },
  { id: "ops", label: "3 · AI & ML Ops" },
  { id: "privacy", label: "4 · Privacy (PII)" },
];

/** Written straight to the address bar, so quick key presses cannot be undone by a slow route change. */
function selectTab(id: TabId) {
  const next = new URLSearchParams(window.location.search);
  next.set("tab", id);
  window.history.pushState(null, "", `?${next.toString()}`);
}

const isTab = (value: string | null): value is TabId => TABS.some((tab) => tab.id === value);

export default function AiHealthPage() {
  const { can } = useSession();
  const sample = useSampleMode();
  const params = useSearchParams();
  const health = useQuery({
    queryKey: ["ai-ops"],
    queryFn: () => unwrap(api.GET("/api/v1/ai-ops")),
    refetchInterval: LIVE_REFETCH_MS,
    enabled: can("ai:read"),
  });
  const evals = useQuery({
    queryKey: ["ai-health-evals"],
    queryFn: () => unwrap(api.GET("/api/v1/ai-health/evals", { params: { query: { limit: 20 } } })),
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
  const requested = params.get("tab");
  const active: TabId = isTab(requested) ? requested : "evaluation";

  const calls = health.data?.recent_calls;
  const live = calls ? liveVersion(calls) : null;
  const runs = evals.data?.runs ?? [];
  const testedRun = runs[0];
  const testedVersion = testedRun?.prompt_version ?? null;
  const model = testedRun?.model ?? calls?.[0]?.model ?? null;
  // The live version is not known until the model calls have loaded, so wait for them (or their error).
  const liveReady = health.data !== undefined || health.error !== null;

  return (
    <>
      <PageHeader
        title="AI Health"
        intro="How well the AI is answering, how it got here, and how the machine behind it is running."
      >
        <div className="flex flex-wrap items-center gap-2">
          {live !== null && <Chip tone="success">{`LIVE: prompt v${live}`}</Chip>}
          {testedVersion !== null && testedVersion !== live && (
            <Chip tone="topic">{`TESTED: prompt v${testedVersion} (not live yet)`}</Chip>
          )}
          {model && <Chip>{`Model ${model}${sample ? " · Ollama · local GPU" : ""}`}</Chip>}
        </div>
      </PageHeader>
      <Tabs tabs={TABS} active={active} onChange={selectTab}>
        {active === "evaluation" &&
          (!liveReady ? (
            <Skeleton rows={4} />
          ) : (
            <Loadable query={evals} rows={4}>
              {({ runs: all }) => <ModelEvaluation runs={all} live={live} />}
            </Loadable>
          ))}
        {active === "journey" && (
          <Card aria-label="Improvement journey">
            <EmptyState title="Not measured yet">
              The step-by-step story of how the AI improved will show here.
            </EmptyState>
          </Card>
        )}
        {active === "ops" && <OpsPanel query={health} />}
        {active === "privacy" && <PrivacyPanel query={health} />}
      </Tabs>
    </>
  );
}
