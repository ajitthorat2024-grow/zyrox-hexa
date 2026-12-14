/** Times are stored in UTC and shown in IST; money is a decimal string with a currency. */

const IST = "Asia/Kolkata";

function formatter(options: Intl.DateTimeFormatOptions, locale = "en-IN") {
  return new Intl.DateTimeFormat(locale, { timeZone: IST, ...options });
}

const time = formatter({ hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const preciseTime = formatter({
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
const shortDay = formatter({ day: "numeric", month: "short" }, "en-GB");
const longDay = formatter({ weekday: "long", day: "numeric", month: "long" }, "en-GB");
const hourOnly = formatter({ hour: "2-digit", hourCycle: "h23" }, "en-GB");

export const formatTime = (iso: string) => time.format(new Date(iso));
export const formatPreciseTime = (iso: string) => preciseTime.format(new Date(iso));
export const formatShortDate = (iso: string) => shortDay.format(new Date(iso));
export const formatLongDay = (date: Date) => longDay.format(date).replace(",", "");

export function greeting(date: Date): string {
  const hour = Number(hourOnly.format(date));
  if (hour < 12) return "Good morning";
  return hour < 17 ? "Good afternoon" : "Good evening";
}

export const formatNumber = (value: number) => value.toLocaleString("en-IN");

export function formatMoney(money: { amount: string; currency?: string }): string {
  const amount = Number(money.amount);
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: money.currency ?? "INR",
    maximumFractionDigits: Number.isInteger(amount) ? 0 : 2,
    minimumFractionDigits: Number.isInteger(amount) ? 0 : 2,
  }).format(amount);
}

export function formatAge(seconds: number): string {
  if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))} min`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h`;
  return `${Math.floor(seconds / 86400)} d`;
}

export const initials = (name: string) =>
  name
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part.charAt(0).toUpperCase())
    .join("");

const dayParts = new Intl.DateTimeFormat("en-US", {
  timeZone: IST,
  day: "numeric",
  month: "short",
  year: "numeric",
});

/** "14 Dec 2026, 21:21" in IST, the same in every browser language. */
export function formatRunDate(iso: string): string {
  const date = new Date(iso);
  const p = Object.fromEntries(dayParts.formatToParts(date).map((x) => [x.type, x.value]));
  return `${p.day} ${p.month} ${p.year}, ${time.format(date)}`;
}
