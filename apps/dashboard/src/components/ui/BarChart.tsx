"use client";

import { useState } from "react";

/** Single-series vertical bars, with a hover/focus readout and a table alternative. */
export function BarChart({
  label,
  unit,
  data,
}: {
  label: string;
  unit: string;
  data: { label: string; value: number }[];
}) {
  const [active, setActive] = useState<number | null>(null);
  // A round axis top that splits into three equal steps (four ticks).
  const peak = Math.max(1, ...data.map((point) => point.value));
  const magnitude = 10 ** Math.floor(Math.log10(peak / 3));
  const step =
    [1, 2, 2.5, 3, 5, 10].map((n) => n * magnitude).find((n) => n * 3 >= peak) ?? 10 * magnitude;
  const top = step * 3;
  const point = active === null ? undefined : data[active];

  return (
    <figure className="m-0">
      <div className="grid grid-cols-[36px_1fr] gap-2">
        <div
          aria-hidden="true"
          className="flex h-[200px] flex-col justify-between text-right font-mono text-[11px] text-muted"
        >
          {[3, 2, 1, 0].map((tick) => (
            <span key={tick} className="h-0 leading-[0]">
              {Math.round(step * tick)}
            </span>
          ))}
        </div>
        <div
          className="relative flex h-[200px] items-end gap-0.5 border-b border-line-strong sm:gap-1.5"
          style={{
            backgroundImage: "linear-gradient(var(--line-soft) 1px, transparent 1px)",
            backgroundSize: "100% 66.66px",
          }}
          onMouseLeave={() => setActive(null)}
        >
          {data.map((item, index) => (
            <button
              key={item.label}
              type="button"
              aria-label={`${item.label}:00, ${item.value} ${unit}`}
              onMouseEnter={() => setActive(index)}
              onFocus={() => setActive(index)}
              onBlur={() => setActive(null)}
              className="group flex h-full min-w-0 flex-1 items-end justify-center"
            >
              <span
                className="block w-full rounded-t-[4px] bg-orange group-hover:bg-orange-text group-focus-visible:bg-orange-text"
                style={{ height: `${(item.value / top) * 100}%` }}
              />
            </button>
          ))}
          {point && active !== null && (
            <p
              aria-hidden="true"
              className="pointer-events-none absolute top-0 -translate-x-1/2 rounded-box bg-ink px-2.5 py-1 font-mono text-xs whitespace-nowrap text-white"
              style={{
                left: `clamp(70px, ${((active + 0.5) / data.length) * 100}%, calc(100% - 70px))`,
              }}
            >
              {point.label}:00 · {point.value} {unit}
            </p>
          )}
        </div>
        <span />
        <div
          aria-hidden="true"
          className="flex gap-0.5 font-mono text-[11px] text-muted sm:gap-1.5"
        >
          {data.map((item) => (
            <span key={item.label} className="min-w-0 flex-1 text-center">
              {item.label}
            </span>
          ))}
        </div>
      </div>
      <details className="mt-3 text-[13px]">
        <summary className="min-h-6 text-muted">Show as table</summary>
        <table className="mt-2 w-full max-w-xs text-left">
          <caption className="sr-only">{label}</caption>
          <thead>
            <tr>
              <th scope="col">Hour (IST)</th>
              <th scope="col" className="capitalize">
                {unit}
              </th>
            </tr>
          </thead>
          <tbody>
            {data.map((item) => (
              <tr key={item.label} className="border-t border-line-soft">
                <td className="font-mono">{item.label}:00</td>
                <td className="font-mono">{item.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
