"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

import { maskPii } from "@/lib/redact";

const KEY = "zyrox.redact";

type Redact = { on: boolean; toggle: () => void; mask: (text: string) => string };

const Context = createContext<Redact>({ on: false, toggle: () => {}, mask: (text) => text });

/** The "Redact PII" switch. Kept in this browser only, off by default. */
export function RedactProvider({ children }: { children: ReactNode }) {
  const [on, setOn] = useState(false);
  useEffect(() => {
    // Read after mount so the server and first browser render match.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setOn(window.localStorage.getItem(KEY) === "1");
  }, []);
  const toggle = useCallback(() => {
    setOn((current) => {
      window.localStorage.setItem(KEY, current ? "0" : "1");
      return !current;
    });
  }, []);
  const mask = useCallback((text: string) => (on ? maskPii(text) : text), [on]);
  return <Context.Provider value={{ on, toggle, mask }}>{children}</Context.Provider>;
}

export const useRedact = () => useContext(Context);
