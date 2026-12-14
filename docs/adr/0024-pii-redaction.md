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
- Names are hidden on a best-effort basis and the UI says so ("Numbers and ids masked, names best-effort", decisions log Q5). Per-class counts on AI Health are shown to admins (Q6).
- No Luhn or Verhoeff check: recall comes first, so 9 or more digit ids (AWB, UTR, long order ids) are masked as today. PIN codes are masked only with a cue or inside an address line.
- The email format keeps the first letters of the local part and of the first domain label, so a company domain stays visible (same as before this ADR).
- A long number with decimals such as `1234567890.50` is masked as a phone number (over-masking; known limit, D4).
- Hyphen- or space-grouped ids with 9 or more digits in total (invoice, ticket, AWB numbers) and IPv4 addresses with 3-digit octets are masked. Separators accepted are space, NBSP, tab, hyphen and dot; a newline is accepted only inside a cued Aadhaar.
- Heuristic names may over-mask a product or place name. The classifier needs intent, not names.
- A new prompt with an `email` field and no `untrusted` list must fail a unit test (PR c).

## Names, addresses and PIN codes (RED-AUDIT PR b)

Heuristics only: no NER, no new dependency. The cue word stays; only the personal part becomes `[NAME]` or `[ADDRESS]` (counts keys `name`, `address`). Structured classes are masked first; tokens are never masked again.

- **Names.** A name is 1 to 4 words (hyphen and apostrophe inside a word are part of it: Mary-Ann, D'Souza) on the same line after a cue: Dear/Hi/Hello/Hey/Namaste/Namaskar, "my name is", "mera naam", `name:` / `naam:` fields, Mr/Mrs/Ms/Miss/Shri/Smt/Sri/Dr/Prof, a sign-off line ("Regards,", "Thanks,", "Dhanyavad," on the same line or after up to 3 blank lines), and the Hinglish `<Name> ji`. Devanagari has no capitals, so after "मेरा नाम", "श्री", "श्रीमती", "नमस्ते" up to 3 words are taken and cut at a stop word (है ने को का ...). After a greeting, "my name is", "mera naam" or `name:` a lower-case name is masked too (up to 3 words, cut at a function word such as "and"); after a sign-off a lower-case name counts only on a later line, and after Mr/Dr only capitalised names count. Role and business words (customer, sir, team, support, please, order, refund, invoice, city and office words ...) are never names; a capitalised stop word inside the name ("Zyrox Support Desk") cancels it. `known_names` (sender display name, matched customer) are masked anywhere: whole word, any case, any whitespace between parts, longest first, regex characters literal.
- **Addresses.** After a label (`address:`, `delivery address -`, `ship to:`, `pata:`, `पता:`; a colon or a spaced dash is required, so "please address the cheque" is safe) or from a start cue (flat, house, plot, room, shop, building, bldg) followed by an id with a digit and no `%`, and then a second address token (a comma, an address word such as road/nagar/colony/sector/street/lane, or a PIN within the next three words); "Room 5 is free" is left alone. A label may be followed by a line break (the next up to 3 short lines are taken). "please/will/can ... address:" is not a label. The span ends at a line break, the end of the text, or a full stop before a space (not after opp, nr, no, h, rd, st, bldg, apt, sec). It goes on to the next line (up to 6 lines, never over a blank line) when the line ends with a comma, or when the next line is short (60 characters) with an address word or a PIN and the address has no PIN yet. One address counts once.
- **PIN.** Six digits (ASCII or Devanagari), written whole or as 3 + 3 with one space or hyphen, within 12 non-digit characters after pin / pincode / पिन; a bare six-digit number is never touched. A PIN inside an address is part of that one address.

Measured on `tests/fixtures/pii_samples.json`: name 24 of 24 (100%), address 16 of 16 (100%), all 97 values (85 positive samples) and 0 of 35 negative samples changed. The fixture was written next to the rules, so real mail will score lower.

Known limits: a name with no cue ("the parcel for Kabir Sethi") is not caught unless it is in `known_names`; a capitalised brand or product after a greeting ("Dear Zyrox", "Mr Coffee") can be masked as a name, and a lower-case word after a lower-case name ("hi rahul sent ...") can be masked with it; a lone first name is not masked when only the full name is in `known_names` (pass the parts too); `known_names` entries under 3 characters are ignored; a postal address with no label and no start cue (a bare "5 MG Road, Pune") is not caught; when an address has no comma and no continuation line only its first line (or first 3 lines after a bare label) is masked, so a later line such as "Bangalore" on its own can stay; "Room 5 is free"-style false positives are fewer but not gone ("Room 5, please" is still masked).

More known limits, found in review and not fixed in code:

- A line that ends in a comma continues the address, so request text after an address that is itself comma-ended can be swallowed into the address span, up to the 6-line cap.
- A sign-off right after an address can be swallowed into the address span. The name in it stays hidden, but the sign-off words are replaced by `[ADDRESS]`.
- A possessive after a name is consumed with the name: "Mr Sharma's order" becomes "Mr [NAME] order".
- Lower-case small talk after a greeting can still over-mask a word or two (the small-talk list is short and not complete).
- A capitalised brand or product after a greeting can still be masked as a name.
- A real name immediately followed by a team or role word (support, team, desk, care, service, sales, admin, helpdesk, billing, accounts, customer, valued) cancels the whole match, so that name stays visible unless it is in `known_names`; the sender display name and the matched customer name are passed through `known_names`, which mitigates this.
- After a greeting, a following capitalised word such as "Today" can be masked together with the name (harmless over-masking).

A capitalised stop word after real name words ends the name ("Hello Asha Please check" gives "Hello [NAME] Please check"); only a team or role word (support, team, desk, care, service, sales, admin, helpdesk, billing, accounts, customer, valued) cancels the whole match. After a sign-off, a sentence starter (the, this, I, we, my, our, tomorrow, today, please, thank) is not treated as a name.

## Status of PR c (enforcement at the door)
Done in PR c:
- A prompt file may list `untrusted: [..]`; `prompts.load` returns it as `Prompt.untrusted` and refuses a list that is not strings or names no `{{placeholder}}`. `classify` and `assist` list `email` (prompt versions unchanged: 5 and 2). A unit test fails for any prompt with an `{{email}}` field and no `untrusted` list.
- `LlmClient.complete_json_traced` redacts every listed field before the first attempt, so retries send the same masked text. This is a safety net after the caller's names-aware pass: masking runs in the caller first (with the sender name) and again in the client, and the second pass is idempotent; a listed field missing from the data raises `PromptError` before the model is called.
- `decide` and `write_notes` take `known_names`; the classify and assist handlers pass `inbound_messages.from_name`. The matched customer name is not passed yet: the customer link runs after classify, so no name exists at that point (open for PR e if wanted).
- `classifications.reason` and `corrections.reason` are masked with `redact()` on write; the embedder input is `redact(subject + " " + body)`. `assistant_notes` stay as the model wrote them (by design; the prompt was masked).
- `q` is a redacted access-log parameter (the filter was already attached to `uvicorn.access`).

- One helper, `zyrox.classify.known_names.known_names_from`, turns `from_name` into `known_names` for the classify handler, the assist handler and the eval (`evaluate`), so the eval prompt equals the production prompt.
- A guard test (`tests/unit/test_prompt_placeholders.py`) holds an allow-list of prompt placeholders and fails when a new one appears that is not listed as untrusted or reviewed as safe.
- Embedding drift: `email_embeddings` rows created before PR c were built from unmasked text; new rows are built from masked text. Retraining the fast model later cleans this up.

## Status of PR d (the count and the tiles)
Done in PR d (wording Q5 and per-class counts Q6 confirmed by Ajit, 2026-12-14):
- Migration 0022 adds `llm_calls.pii_redacted` and `pii_by_class` (counts only, old rows read 0 and `{}`). `CallInfo.pii` and `CallStat.pii` carry class name to count; `DbTracer` writes the sum and the classes.
- The client is now the one masking pass. `classify` and `assist` no longer call `redact` before the client; they pass raw (fenced) text plus `known_names` through `timed_json` to `complete_json_traced`, so the count reflects what was really hidden and no raw text reaches the model. This supersedes the "safety net after the caller's pass" note under PR c. The embedder input and the stored reasons are still masked by their own callers and are not counted.
- A call counts once: all attempts of one call share the same masked text, so a JSON retry adds nothing. A borderline mail with 3 sampled runs counts 3 times (the tile says items hidden from the AI, per model request).
- A failed call (model unreachable or invalid output) also carries its count (`LlmUnavailable.pii`, `LlmOutputInvalid.pii`). A job that is retried later masks and counts the same text again, so a flaky model can over-count; the number is a measure of work, not of distinct items.
- `GET /api/v1/ai-ops` adds `pii_redacted_24h` and `pii_by_class_24h` (last 24 hours, this tenant, admins only). `pii_masking` is removed from `DataSettings`. AI Health has a "PII redacted" tile with per-class counts; Settings shows the same wording and total.
- Known limit: calls that never reach the client (the fast ML path, rules) hide nothing and count nothing.

Remains: the 90-day purge check and exporters (Langfuse, OpenTelemetry) taking only the redacted prompt, when they exist (PR e).
