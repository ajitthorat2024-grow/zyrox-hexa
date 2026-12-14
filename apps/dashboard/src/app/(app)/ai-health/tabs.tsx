"use client";

import type { KeyboardEvent, ReactNode } from "react";

import { cx } from "@/components/ui/basics";

export type TabDef<T extends string> = { id: T; label: string };

/** A tab list that follows the ARIA pattern: arrows, Home and End move and select. */
export function Tabs<T extends string>({
  tabs,
  active,
  onChange,
  children,
}: {
  tabs: TabDef<T>[];
  active: T;
  onChange: (id: T) => void;
  children: ReactNode;
}) {
  const go = (index: number) => {
    const next = tabs[(index + tabs.length) % tabs.length]!;
    onChange(next.id);
    document.getElementById(`tab-${next.id}`)?.focus();
  };
  const onKeyDown = (event: KeyboardEvent, index: number) => {
    const target =
      event.key === "ArrowRight"
        ? index + 1
        : event.key === "ArrowLeft"
          ? index - 1
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? tabs.length - 1
              : null;
    if (target === null) return;
    event.preventDefault();
    go(target);
  };
  return (
    <>
      <div
        role="tablist"
        aria-label="AI Health sections"
        className="mt-5 flex gap-1 overflow-x-auto border-b border-line"
      >
        {tabs.map((tab, index) => {
          const selected = tab.id === active;
          return (
            <button
              key={tab.id}
              id={`tab-${tab.id}`}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={`panel-${tab.id}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => onChange(tab.id)}
              onKeyDown={(event) => onKeyDown(event, index)}
              className={cx(
                "-mb-px min-h-11 border-b-2 px-4 text-sm font-semibold whitespace-nowrap",
                selected
                  ? "border-orange-text text-orange-text"
                  : "border-transparent text-ink-2 hover:text-ink",
              )}
            >
              {tab.label}
            </button>
          );
        })}
      </div>
      <div
        key={active}
        id={`panel-${active}`}
        role="tabpanel"
        aria-labelledby={`tab-${active}`}
        tabIndex={0}
        className="mt-5"
      >
        {children}
      </div>
    </>
  );
}
