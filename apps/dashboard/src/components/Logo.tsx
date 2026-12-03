export function Logo({ size = 34, wordSize = 21 }: { size?: number; wordSize?: number }) {
  return (
    <span className="flex items-center gap-2.5 text-ink">
      <svg width={size} height={size} viewBox="0 0 120 120" aria-hidden="true">
        <path
          d="M60 8 L105 34 L105 86 L60 112 L15 86 L15 34 Z"
          fill="none"
          stroke="var(--ink)"
          strokeWidth="9"
          strokeLinejoin="round"
        />
        <path
          d="M36 42 H84 M36 78 H84"
          fill="none"
          stroke="var(--ink)"
          strokeWidth="10"
          strokeLinecap="round"
        />
        <path
          d="M84 42 L36 78"
          fill="none"
          stroke="var(--orange)"
          strokeWidth="10"
          strokeLinecap="round"
        />
        <circle
          cx="60"
          cy="60"
          r="8"
          fill="var(--surface)"
          stroke="var(--orange)"
          strokeWidth="5"
        />
      </svg>
      <span
        className="font-display font-bold tracking-[0.03em] whitespace-nowrap"
        style={{ fontSize: wordSize }}
      >
        Zyrox Hexa
      </span>
    </span>
  );
}
