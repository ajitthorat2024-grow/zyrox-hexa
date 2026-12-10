"use client";

/** Browser only (loaded with ssr: false): starts the mock server before any request is made. */

import { setupWorker } from "msw/browser";
import { useEffect, useState, type ReactNode } from "react";

import { handlers } from "@/mocks/handlers";

import { MOCK_MODE } from "./Providers";

/** In "auth" mode these go to the real API: sign-in, the Inbox, Spam and the approval count. */
const realPaths = /\/api\/v1\/(auth\/|me$|messages|topics$|spam|review-items\/count)/;
const active =
  MOCK_MODE === "auth" ? handlers.filter((h) => !realPaths.test(String(h.info.path))) : handlers;

let started: Promise<unknown> | null = null;

export default function MockGate({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    started ??= setupWorker(...active).start({ onUnhandledFrame: "bypass", quiet: true });
    void started.then(() => setReady(true));
  }, []);
  return ready ? <>{children}</> : null;
}
