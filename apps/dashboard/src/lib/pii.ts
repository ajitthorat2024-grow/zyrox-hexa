/** Plain names for the kinds of personal data the AI never reads (ADR-0024). */
export const PII_CLASS_NAMES: Record<string, string> = {
  email: "Emails",
  phone: "Phones",
  card: "Cards",
  aadhaar: "Aadhaar numbers",
  pan: "PAN numbers",
  upi: "UPI ids",
  account: "Bank accounts",
  ifsc: "IFSC codes",
  name: "Names",
  address: "Addresses",
};

/** What we promise, agreed with the product owner: numbers and ids are masked; names are a best effort. */
export const PII_WORDING = "Numbers and ids masked, names best-effort";

export const piiClassName = (code: string) => PII_CLASS_NAMES[code] ?? "Other";
