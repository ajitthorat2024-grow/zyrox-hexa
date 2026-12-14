/** The product name as plain text. There is no logo mark. */
export function Logo({ wordSize = 21 }: { wordSize?: number }) {
  return (
    <span
      className="font-display text-ink font-bold tracking-[0.03em] whitespace-nowrap"
      style={{ fontSize: wordSize }}
    >
      MailDesk AI
    </span>
  );
}
