"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useState, type ReactNode } from "react";

import { ToastProvider } from "@/components/ui/overlays";
import { RedactProvider } from "@/lib/redact-context";

/**
 * "on": everything is sample data, with no server (demo and the screen tests).
 * "auth": sign in is real (the API and database must be running); the other screens still show
 *   sample data until their part of the backend is built.
 * "off": everything is real.
 */
export const MOCK_MODE = process.env.NEXT_PUBLIC_API_MOCKING ?? "off";
export const MOCKING = MOCK_MODE === "on" || MOCK_MODE === "auth";
/** Sign in is also pretend: any password and any code work. */
export const DEMO = MOCK_MODE === "on";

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
      <ToastProvider>
        <RedactProvider>{children}</RedactProvider>
      </ToastProvider>
    </QueryClientProvider>
  );
  return MOCKING ? <MockGate>{app}</MockGate> : app;
}
