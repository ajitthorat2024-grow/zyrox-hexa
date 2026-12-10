"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { api, unwrap } from "@/api/client";
import { Card, Loadable, PageHeader, StatTile } from "@/components/ui/basics";
import { formatNumber } from "@/lib/format";
import { LIVE_REFETCH_MS } from "@/lib/query";

export default function DigestPage() {
  const digest = useQuery({
    queryKey: ["messages", "digest"],
    queryFn: () => unwrap(api.GET("/api/v1/messages/digest")),
    refetchInterval: LIVE_REFETCH_MS,
  });
  return (
    <>
      <PageHeader
        title="Daily digest"
        intro="What reached you in the last 24 hours, sorted by what it asks of you."
      />
      <Loadable query={digest} rows={3}>
        {(d) => (
          <>
            <Card className="p-[22px]">
              <p className="font-display text-2xl font-bold" data-testid="digest-headline">
                {d.needs_you === 1
                  ? "1 email needs you today"
                  : `${formatNumber(d.needs_you)} emails need you today`}
              </p>
              {d.needs_you > 0 && (
                <p className="mt-2">
                  <Link href="/inbox?show=needs_you">Open them in the Inbox</Link>
                </p>
              )}
            </Card>
            <div className="grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-4">
              <StatTile label="For information" value={formatNumber(d.info_only)} />
              <StatTile label="Promotional" value={formatNumber(d.promotional)} />
              <StatTile label="Not sorted yet" value={formatNumber(d.unsorted)} />
            </div>
          </>
        )}
      </Loadable>
    </>
  );
}
