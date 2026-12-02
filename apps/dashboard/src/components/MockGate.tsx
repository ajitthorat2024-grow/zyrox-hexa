"use client";

/** Browser only (loaded with ssr: false): starts the mock server before any request is made. */

import { setupWorker } from "msw/browser";
import { useEffect, useState, type ReactNode } from "react";

import { handlers } from "@/mocks/handlers";

let started: Promise<unknown> | null = null;

export default function MockGate({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    started ??= setupWorker(...handlers).start({ onUnhandledFrame: "bypass", quiet: true });
    void started.then(() => setReady(true));
  }, []);
  return ready ? <>{children}</> : null;
}
