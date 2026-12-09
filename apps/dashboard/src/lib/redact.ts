/**
 * Demo masking for personal data in text: email addresses, card numbers, phone and account
 * numbers. Only the screen changes; nothing is stored or sent differently. Pure functions, so
 * they can be tested without a browser (e2e/redact.spec.ts).
 */

const EMAIL =
  /([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9])[A-Za-z0-9-]*((?:\.[A-Za-z0-9-]+)+)/g;
// A run of 9 or more digits, allowing single spaces or dashes between them (and a leading +).
const NUMBER = /\+?\d(?:[ -]?\d){8,}/g;
const DOT = "•";

function maskEmails(text: string): string {
  return text.replace(EMAIL, (_all, first: string, domainFirst: string, rest: string) => {
    return `${first}${DOT.repeat(3)}@${domainFirst}${DOT.repeat(3)}${rest}`;
  });
}

function maskNumbers(text: string): string {
  return text.replace(NUMBER, (run: string) => {
    const digits = run.replace(/\D/g, "");
    // Cards (13 to 19 digits) keep the last 4 like a receipt; phones and account numbers keep 2.
    const keep = digits.length >= 13 && digits.length <= 19 ? 4 : 2;
    return DOT.repeat(Math.max(digits.length - keep, 1)) + digits.slice(-keep);
  });
}

export function maskPii(text: string): string {
  return maskNumbers(maskEmails(text));
}
