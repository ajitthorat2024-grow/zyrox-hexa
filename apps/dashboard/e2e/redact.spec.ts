import { expect, test } from "@playwright/test";

import { maskPii } from "../src/lib/redact";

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
