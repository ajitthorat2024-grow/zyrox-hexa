"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useState, type ReactNode } from "react";

import { ToastProvider } from "@/components/ui/overlays";

export const MOCKING = process.env.NEXT_PUBLIC_API_MOCKING === "on";

const MockGate = dynamic(() => import("./MockGate"), {
  ssr: false,
  loading: () => (
    <p className="p-8 text-muted" role="status">
      Starting demo data…
    </p>
  ),
});

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { retry: false, staleTime: 30_000, refetchOnWindowFocus: false },
        },
      }),
  );
  const app = (
    <QueryClientProvider client={client}>
      <ToastProvider>{children}</ToastProvider>
    </QueryClientProvider>
  );
  return MOCKING ? <MockGate>{app}</MockGate> : app;
}
