# ADR-0024: One redaction engine, enforced at the LLM client

Status: accepted. Ajit confirmed the four open questions on 2026-12-14 (see `docs/decisions-log.md`). Date: 2026-12-14. Builds on ADR-0013 (`mask_pii`, G3), ADR-0017 (`llm_calls` holds numbers only), ADR-0022 (precedent for extending a table with counts), ADR-0010 (90-day purge) and ADR-0012 (no real mail in the repo).

## Context
CLAUDE.md rule 5 says mask personal data before the LLM. Today only three callers mask, only digit runs and emails are covered, and nothing counts what was hidden. A new caller can forget to mask.

## Decision
1. **One engine.** `zyrox.guardrails.redact.redact(text, *, known_names=())` returns the masked text and per-class counts (email, phone, card, aadhaar, pan, upi, ifsc, account, name, address). Patterns live in `zyrox.guardrails.pii_patterns`. `mask_pii()` stays as a wrapper, importable from `zyrox.guardrails`, `zyrox.guardrails.pii` and `zyrox.guardrails.redact`.
2. **Formats.** Email `a***@b***.example.test` and phone or account digit runs (stars plus the last 2) and cards (last 4) are unchanged. Aadhaar, PAN, UPI and IFSC become whole tokens `[AADHAAR]`, `[PAN]`, `[UPI]`, `[IFSC]` with nothing kept (Aadhaar no longer keeps its last 2 digits). Aadhaar needs a cue word; an account number needs a cue (A/c, account number). A handle without a dot (`name@okaxis`) is UPI; with a dot it is an email. Order numbers under 9 digits, amounts, dates and times are never changed. Redacting is idempotent. All patterns run in linear time.
3. **Enforced at the door.** The LLM client redacts every prompt field a prompt file lists as `untrusted` before rendering. Prompt text does not change, so prompt versions are not bumped. Callers still mask the embedder input. (PR c.)
4. **Count.** `llm_calls` gains `pii_redacted int not null default 0` and `pii_by_class jsonb not null default '{}'`: counts only, tenant RLS already on the table, removed by the 90-day purge. AI Health reads the 24 hour sum from `GET /api/v1/ai-ops`. Counts are per model call. (PR d.)
5. **Names.** Heuristics now: cue words (greeting, "my name is", "mera naam", signature line), the sender display name and the matched customer name, whole word, case-insensitive. Recall target 0.80 on our samples. An NER model would be a new dependency and needs its own ADR; it is considered only if recall disappoints. Names are masked everywhere, including assist drafts for the personal mailbox, so a draft may say `[NAME]` where a greeting belongs. (PR b.)
6. **Stored text.** `classifications.reason` and the staff-typed `corrections.reason` go through `redact()` on write. (PR c.)
7. **Later exporters.** Langfuse and OpenTelemetry exporters, when added, take the redacted prompt only.

## Consequences
- No new table, service or data store; one new migration with two additive columns on `llm_calls` (PR d).
- Names are hidden on a best-effort basis and the UI says so (wording pending Ajit, decisions log Q5). Per-class counts on AI Health also wait for Ajit (Q6).
- No Luhn or Verhoeff check: recall comes first, so 9 or more digit ids (AWB, UTR, long order ids) are masked as today. PIN codes are masked only with a cue or inside an address line.
- The email format keeps the first letters of the local part and of the first domain label, so a company domain stays visible (same as before this ADR).
- A long number with decimals such as `1234567890.50` is masked as a phone number (over-masking; known limit, D4).
- Hyphen- or space-grouped ids with 9 or more digits in total (invoice, ticket, AWB numbers) and IPv4 addresses with 3-digit octets are masked. Separators accepted are space, NBSP, tab, hyphen and dot; a newline is accepted only inside a cued Aadhaar.
- Heuristic names may over-mask a product or place name. The classifier needs intent, not names.
- A new prompt with an `email` field and no `untrusted` list must fail a unit test (PR c).
