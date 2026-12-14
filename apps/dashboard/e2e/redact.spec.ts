import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { expect, test } from "@playwright/test";

import { maskPii } from "../src/lib/redact";

// Same invented samples the backend engine is tested with (tests/fixtures/pii_samples.json), so
// the screen masker and src/zyrox/guardrails/redact.py cannot drift apart (RED-AUDIT PR e).
type Item = { class: string; value: string; expected: string };
type Sample = { id: string; text: string; pii: Item[] };
const samples = JSON.parse(
  readFileSync(
    fileURLToPath(new URL("../../../tests/fixtures/pii_samples.json", import.meta.url)),
    "utf8",
  ),
) as { positives: Sample[]; negatives: Sample[] };
// Names and addresses stay backend-only (they need the heuristics in redact.py).
const SCREEN_CLASSES = ["email", "upi", "phone", "card", "aadhaar", "pan", "ifsc", "account"];
// The backend masks with "*", the screen with a dot; tokens like [PAN] are the same on both.
const onScreen = (backendMask: string): string => backendMask.replaceAll("*", "\u2022");

test.describe("maskPii", () => {
  test("masks email addresses but keeps the domain's shape", () => {
    expect(maskPii("write to asha.rao@example.co.in now")).toBe("write to a•••@e•••.co.in now");
  });

  test("masks a card number to its last four, with or without separators", () => {
    expect(maskPii("card 4111 1111 1111 1111 expires")).toBe("card ••••••••••••1111 expires");
    expect(maskPii("4111-1111-1111-1111")).toBe("••••••••••••1111");
    expect(maskPii("4111111111111111")).toBe("••••••••••••1111");
  });

  test("masks phone and account numbers to the last two or four digits", () => {
    expect(maskPii("call +91 98000 00042 please")).toBe("call ••••••••••42 please");
    expect(maskPii("account 123456789012")).toBe("account ••••••••••12");
  });

  test("leaves order numbers, dates and prices alone", () => {
    const text = "Order 4410 of 01/12/2026 cost Rs 42,990 ref 2026-12-09 id 123456";
    expect(maskPii(text)).toBe(text);
  });

  test("handles several items and empty text", () => {
    expect(maskPii("")).toBe("");
    expect(maskPii("a@b.test 9876543210")).toBe("a•••@b•••.test ••••••••10");
  });
});

test.describe("maskPii on the shared backend samples", () => {
  for (const sample of samples.positives) {
    const items = sample.pii.filter((item) => SCREEN_CLASSES.includes(item.class));
    if (items.length === 0) continue;
    test(`${sample.id}: no raw personal data is left, masks match the backend`, () => {
      const out = maskPii(sample.text);
      for (const item of items) {
        expect(out, `${item.class} ${item.value}`).not.toContain(item.value);
        expect(out, `${item.class} ${item.value}`).toContain(onScreen(item.expected));
      }
    });
  }

  for (const sample of samples.negatives) {
    test(`${sample.id}: text without personal data is not changed`, () => {
      expect(maskPii(sample.text)).toBe(sample.text);
    });
  }

  test("the four id classes become whole tokens, nothing is kept", () => {
    expect(maskPii("PAN ABCDE1234F")).toBe("PAN [PAN]");
    expect(maskPii("pay invented.name@okaxis now")).toBe("pay [UPI] now");
    expect(maskPii("IFSC ABCD0123456")).toBe("IFSC [IFSC]");
    expect(maskPii("Aadhaar 2345 6789 0123")).toBe("Aadhaar [AADHAAR]");
  });
});
