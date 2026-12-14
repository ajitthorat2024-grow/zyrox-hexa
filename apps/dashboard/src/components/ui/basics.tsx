import { Check, TriangleAlert } from "lucide-react";
import Link from "next/link";
import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from "react";

export const cx = (...classes: (string | false | null | undefined)[]) =>
  classes.filter(Boolean).join(" ");

const BUTTON = {
  primary: "bg-ink text-white border-ink",
  accent: "bg-orange-text text-white border-orange-text",
  secondary: "bg-surface text-ink border-line-strong",
  "danger-outline": "bg-surface text-red-text border-red-border",
  danger: "bg-red-pale text-red-text border-red-pale",
} as const;

export type ButtonVariant = keyof typeof BUTTON;

export const buttonClass = (variant: ButtonVariant = "secondary", small = false) =>
  cx(
    "inline-flex items-center justify-center gap-2 rounded-box border font-semibold no-underline",
    "disabled:opacity-60",
    small ? "min-h-[38px] px-3.5 text-[13px]" : "min-h-11 px-4 text-sm",
    BUTTON[variant],
  );

export function Button({
  variant,
  small,
  className,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant; small?: boolean }) {
  return <button type="button" {...props} className={cx(buttonClass(variant, small), className)} />;
}

const TONE = {
  topic: "bg-blue-pale text-blue-text",
  success: "bg-green-pale text-green-text",
  waiting: "bg-amber-pale text-amber-text",
  danger: "bg-red-pale text-red-text",
  neutral: "bg-line-soft text-ink-2",
  accent: "bg-orange-pale text-orange-deep",
} as const;

export type Tone = keyof typeof TONE;

export function Chip({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span
      className={cx(
        "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold whitespace-nowrap",
        TONE[tone],
      )}
    >
      {children}
    </span>
  );
}

export function Card({ className, ...props }: HTMLAttributes<HTMLElement>) {
  return (
    <section
      {...props}
      className={cx("min-w-0 rounded-card border border-line bg-surface", className)}
    />
  );
}

export function PageHeader({
  title,
  intro,
  children,
}: {
  title: ReactNode;
  intro: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="font-display text-[30px] leading-tight font-bold tracking-[-0.02em]">
          {title}
        </h1>
        <p className="mt-1.5 text-[15px] text-muted">{intro}</p>
      </div>
      {children}
    </div>
  );
}

export const H2 = ({ id, children }: { id?: string; children: ReactNode }) => (
  <h2 id={id} className="font-display text-lg font-bold">
    {children}
  </h2>
);

export const CapsHeading = ({ children }: { children: ReactNode }) => (
  <h3 className="mb-2.5 text-xs font-semibold tracking-[0.1em] text-muted uppercase">{children}</h3>
);

export function StatTile({
  label,
  value,
  note,
  tone = "default",
  href,
}: {
  label: string;
  value: ReactNode;
  note?: ReactNode;
  tone?: "default" | "success" | "good-note";
  href?: string;
}) {
  const body = (
    <>
      <p
        className={cx(
          "text-xs font-semibold tracking-[0.1em] uppercase",
          href ? "text-orange-deep" : "text-muted",
        )}
      >
        {label}
      </p>
      <p
        className={cx(
          "mt-2 mb-1 font-display text-[38px] leading-tight font-bold tracking-[-0.02em]",
          tone === "success" && "text-green-text",
          href && "text-orange-text",
        )}
      >
        {value}
      </p>
      {note && (
        <p
          className={cx(
            "text-[13px]",
            href && "font-semibold text-orange-deep",
            !href && tone === "good-note" && "font-semibold text-green-text",
            !href && tone !== "good-note" && "text-muted",
          )}
        >
          {note}
        </p>
      )}
    </>
  );
  const shape = "block rounded-card border px-[22px] py-5";
  if (!href) return <div className={cx(shape, "border-line bg-surface")}>{body}</div>;
  return (
    <Link
      href={href}
      className={cx(shape, "border-orange-border bg-orange-tint text-ink no-underline")}
    >
      {body}
    </Link>
  );
}

export function FilterChips<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: { value: T; label: string; count?: string }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div className="flex flex-wrap gap-2" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
          className={cx(
            "inline-flex min-h-11 items-center gap-2 rounded-full border px-3.5 text-sm font-semibold",
            option.value === value
              ? "border-ink bg-ink text-white"
              : "border-line-strong bg-surface text-ink",
          )}
        >
          {option.label}
          {option.count !== undefined && (
            <span className="font-mono text-xs font-medium">{option.count}</span>
          )}
        </button>
      ))}
    </div>
  );
}

export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  disabled,
  soft,
}: {
  soft?: boolean;
  label: string;
  options: { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
  disabled?: boolean;
}) {
  return (
    <div
      className="flex w-max max-w-full flex-wrap gap-1 rounded-box border border-line bg-field p-1"
      role="group"
      aria-label={label}
    >
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          disabled={disabled}
          onClick={() => option.value !== value && onChange(option.value)}
          className={cx(
            "min-h-9 rounded-[9px] px-3 text-[13px] font-semibold",
            option.value !== value && "text-ink-2",
            option.value === value && (soft ? "bg-surface text-orange-deep" : "bg-ink text-white"),
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function ListRow({
  selected,
  onSelect,
  children,
}: {
  selected: boolean;
  onSelect: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onSelect}
      className={cx(
        "flex w-full gap-3 border-b border-l-4 border-b-line-soft px-4 py-4 text-left",
        selected ? "border-l-orange bg-orange-wash" : "border-l-transparent bg-surface",
      )}
    >
      {children}
    </button>
  );
}

const AVATARS = ["bg-orange-pale", "bg-blue-pale", "bg-green-pale", "bg-amber-pale", "bg-red-pale"];

export function Avatar({ name, text }: { name: string; text: string }) {
  const sum = [...name].reduce((total, letter) => total + letter.charCodeAt(0), 0);
  return (
    <span
      aria-hidden="true"
      className={cx(
        "grid size-10 flex-none place-items-center rounded-full text-[13px] font-bold text-ink",
        AVATARS[sum % AVATARS.length],
      )}
    >
      {text}
    </span>
  );
}

export function FactsBox({ title, items }: { title: string; items: ReactNode[] }) {
  return (
    <div className="min-w-0 flex-[1_1_220px] rounded-box bg-surface-2 p-3.5">
      <h3 className="mb-2 text-[13px] font-semibold text-ink-2">{title}</h3>
      {items.length ? (
        <ul className="list-disc pl-4 text-[13.5px] leading-[1.7]">
          {items.map((item, index) => (
            <li key={index}>{item}</li>
          ))}
        </ul>
      ) : (
        <p className="text-[13.5px] text-muted">None</p>
      )}
    </div>
  );
}

export function CheckChips({ checks }: { checks: { name: string; passed: boolean }[] }) {
  return (
    <ul className="flex flex-wrap gap-2" aria-label="Safety checks">
      {checks.map((check) => (
        <li key={check.name}>
          <Chip tone={check.passed ? "success" : "danger"}>
            {check.passed ? (
              <Check size={14} aria-hidden="true" />
            ) : (
              <TriangleAlert size={14} aria-hidden="true" />
            )}
            {check.name}
            {!check.passed && " (failed)"}
          </Chip>
        </li>
      ))}
    </ul>
  );
}

const DOT = {
  info: "bg-blue",
  ok: "bg-green",
  ai: "bg-yellow",
  blocked: "bg-red",
  sent: "bg-orange",
} as const;

export function Timeline({
  steps,
}: {
  steps: { name: string; detail: string; at: string; status: keyof typeof DOT }[];
}) {
  return (
    <ol className="flex flex-col">
      {steps.map((step, index) => (
        <li key={index} className="grid grid-cols-[22px_1fr] gap-x-3">
          <span className="flex flex-col items-center" aria-hidden="true">
            <span className={cx("mt-1 size-3 rounded-full", DOT[step.status])} />
            <span className="min-h-[18px] w-0.5 flex-1 bg-line" />
          </span>
          <div className="pb-3.5">
            <p className="text-[14.5px] font-semibold">{step.name}</p>
            <p className="mt-0.5 text-[13px] text-ink-2">{step.detail}</p>
            <p className="mt-0.5 font-mono text-xs text-muted">{step.at}</p>
          </div>
        </li>
      ))}
    </ol>
  );
}

export function DataTable({
  label,
  columns,
  minWidth = 640,
  landmark = true,
  children,
}: {
  label: string;
  columns: ReactNode[];
  minWidth?: number;
  /** False when the table sits inside a card that is already the named region. */
  landmark?: boolean;
  children: ReactNode;
}) {
  return (
    // Focusable so keyboard users can scroll the table on narrow screens.
    <div
      className="relative overflow-x-auto"
      role={landmark ? "region" : undefined}
      aria-label={landmark ? label : undefined}
      tabIndex={0}
    >
      <table
        aria-label={label}
        className="w-full border-collapse text-sm [&_tbody_tr]:border-t [&_tbody_tr]:border-line-soft [&_td]:px-2 [&_td]:py-3 [&_td:first-child]:pl-4 [&_td:last-child]:pr-4"
        style={{ minWidth }}
      >
        <thead>
          <tr className="text-left text-xs tracking-[0.08em] text-muted uppercase">
            {columns.map((column, index) => (
              <th
                key={index}
                scope="col"
                className="px-2 py-3.5 font-semibold first:pl-4 last:pr-4"
              >
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="px-5 py-10 text-center">
      <p className="text-[15px] font-semibold">{title}</p>
      {children && <div className="mt-1.5 text-sm text-muted">{children}</div>}
    </div>
  );
}

export function ErrorState({ error, retry }: { error: Error; retry: () => void }) {
  return (
    <div className="px-5 py-8 text-center" role="alert">
      <p className="text-[15px] font-semibold text-red-text">We could not load this</p>
      <p className="mt-1.5 text-sm text-muted">{error.message}</p>
      <Button small className="mt-3" onClick={retry}>
        Try again
      </Button>
    </div>
  );
}

export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="flex flex-col gap-3 p-5" role="status">
      <span className="sr-only">Loading…</span>
      {Array.from({ length: rows }, (_, index) => (
        <span key={index} className="h-5 animate-pulse rounded-md bg-line-soft" />
      ))}
    </div>
  );
}

/** One place for the loading, error and empty states every list and card needs. */
export function Loadable<T>({
  query,
  rows,
  isEmpty,
  empty,
  children,
}: {
  query: { data: T | undefined; error: Error | null; refetch: () => unknown };
  rows?: number;
  isEmpty?: (data: T) => boolean;
  empty?: ReactNode;
  children: (data: T) => ReactNode;
}) {
  if (query.data === undefined) {
    if (query.error) return <ErrorState error={query.error} retry={() => void query.refetch()} />;
    return <Skeleton rows={rows} />;
  }
  if (isEmpty?.(query.data)) return <>{empty}</>;
  return <>{children(query.data)}</>;
}

export function Toggle({
  label,
  checked,
  onChange,
  disabled,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cx(
        "relative h-11 w-16 flex-none rounded-full disabled:opacity-60",
        checked ? "bg-orange-text" : "bg-neutral-dot",
      )}
    >
      <span
        aria-hidden="true"
        className={cx(
          "absolute top-2 size-7 rounded-full bg-white transition-[left]",
          checked ? "left-8" : "left-1",
        )}
      />
    </button>
  );
}

export const inputClass =
  "min-h-11 w-full min-w-0 rounded-box border border-line-strong bg-surface px-3 text-sm text-ink";

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex min-w-0 flex-col gap-1.5">
      <span className="text-[13px] font-semibold">{label}</span>
      {children}
    </label>
  );
}
