/**
 * Demo masking for personal data in text, mirroring src/zyrox/guardrails/pii_patterns.py:
 * email addresses, UPI ids, PAN, IFSC, Aadhaar, phone, account and card numbers. Only the screen
 * changes; nothing is stored or sent differently. Pure functions, so they can be tested without a
 * browser (e2e/redact.spec.ts, which also runs the backend's shared samples).
 *
 * Names and addresses are NOT masked here: they need the cue-word heuristics in the backend
 * (src/zyrox/guardrails/redact.py), so they stay backend-only.
 *
 * Every pattern is linear time: no nested quantifiers, bounded gaps after a cue word.
 */

const DOT = "•";
// Digits: ASCII and Devanagari (the backend's \d matches both).
const D = "[0-9\\u0966-\\u096f]";
const NOT_D = "[^0-9\\u0966-\\u096f]";
const LOCAL = "A-Za-z0-9._%+_-";

// Local part, "@", then a handle. A handle with a dot is an email; without a dot it is a UPI id.
const EMAIL_OR_UPI = new RegExp(
  `(?<![${LOCAL}])([${LOCAL}])[${LOCAL}]*@([A-Za-z0-9])[A-Za-z0-9-]*((?:\\.[A-Za-z0-9-]+)*)`,
  "g",
);
const PAN = /(?<![A-Za-z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Za-z0-9])/gi;
const IFSC = /(?<![A-Za-z0-9])[A-Z]{4}0[A-Z0-9]{6}(?![A-Za-z0-9])/gi;
// Aadhaar: twelve digits, only after a cue word. The cue stays; only the number is replaced.
const AADHAAR = new RegExp(
  `(aadhaar|aadhar|adhar|adhaar|आधार)(${NOT_D}{0,30}?)` +
    `((?<!${D})${D}{4}[ \\t\\u00a0\\n.-]{0,4}${D}{4}[ \\t\\u00a0\\n.-]{0,4}${D}{4}(?!${D}))`,
  "gi",
);

// A date is never part of a digit run, even if a time or a number follows it with a space.
const DATE =
  `(?:${D}{4}[-/]${D}{1,2}[-/]${D}{1,2}|${D}{1,2}[-/]${D}{1,2}[-/]${D}{4}` +
  `|${D}{1,2}\\.${D}{1,2}\\.${D}{4})(?!${D})`;
// Between digit groups: one space or hyphen always (NBSP and tab count as a space; a spaced hyphen
// is one separator); several spaces or a dot only when both neighbouring groups are short.
const SP = "[ \\t\\u00a0]";
const SEP = `(?:${SP}-${SP}|[ \\t\\u00a0-]|(?<!${D}{6})(?:${SP}+|\\.)(?!${D}{6}))`;
const STEP = `(?![ \\t\\u00a0.-]*${DATE})${SEP}?${D}`;
const NUMBER_RUN = new RegExp(
  `((?<!${D})${DATE})|(\\(${D}{3,5}\\) ?${D}(?:${STEP}){5,}|\\+?${D}(?:${STEP}){8,})`,
  "g",
);

function maskEmailsAndUpi(text: string): string {
  return text.replace(EMAIL_OR_UPI, (_all, first: string, domainFirst: string, rest: string) =>
    rest === "" ? "[UPI]" : `${first}${DOT.repeat(3)}@${domainFirst}${DOT.repeat(3)}${rest}`,
  );
}

function maskIds(text: string): string {
  return text
    .replace(PAN, "[PAN]")
    .replace(IFSC, "[IFSC]")
    .replace(AADHAAR, (_all, cue: string, gap: string) => `${cue}${gap}[AADHAAR]`);
}

function maskNumbers(text: string): string {
  return text.replace(NUMBER_RUN, (all: string, date: string | undefined) => {
    if (date !== undefined) return all;
    const digits = all.replace(new RegExp(NOT_D, "g"), "");
    // Cards (13 to 19 digits) keep the last 4 like a receipt; phones and account numbers keep 2.
    const keep = digits.length >= 13 && digits.length <= 19 ? 4 : 2;
    return DOT.repeat(Math.max(digits.length - keep, 1)) + digits.slice(-keep);
  });
}

export function maskPii(text: string): string {
  return maskNumbers(maskIds(maskEmailsAndUpi(text)));
}
