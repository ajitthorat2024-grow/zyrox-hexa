"use client";

import { createContext, useContext } from "react";

import type { Schemas } from "@/api/client";

const SessionContext = createContext<Schemas["Me"] | null>(null);

export const SessionProvider = SessionContext.Provider;

export function useSession() {
  const me = useContext(SessionContext);
  if (!me) throw new Error("useSession needs a signed-in screen");
  /** For hiding actions only. The API checks permissions itself. */
  const can = (permission: string) => me.permissions.includes(permission);
  return { ...me, can };
}
