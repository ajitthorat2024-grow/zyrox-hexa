"use client";

import { Suspense, type ReactNode } from "react";

import { Shell } from "@/components/Shell";
import { Skeleton } from "@/components/ui/basics";

export default function AppLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <Shell>
      <Suspense fallback={<Skeleton rows={6} />}>{children}</Suspense>
    </Shell>
  );
}
