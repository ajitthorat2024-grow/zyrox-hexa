# ADR-0013: Classifier and the classify job (M4 PR 2)

Status: accepted. Date: 2026-12-10.

## Decision

- **Tables (migration 0011, both with tenant RLS).** `topics`: a tenant's allowed categories
  (a tenant with none gets seven defaults the first time a message is classified: Refunds, Orders,
  Delivery, Billing, Complaints, Sales, Other). `classifications`: one row per message (unique),
  with topic, intent, entities, confidence, `method` (`rule` | `ml` | `llm`), `needs_person`, a short
  reason, flags, model and prompt version. It cascades with the message, so retention (ADR-0010)
  removes it too. Customer-link columns are left for the customer-lookup PR.
- **Intents** are a fixed list in code (REFUND_STATUS, REFUND_REQUEST, ORDER_STATUS, CANCEL_ORDER,
  ADDRESS_CHANGE, DELIVERY_ISSUE, INVOICE_REQUEST, PAYMENT_ISSUE, COMPLAINT, SALES_ENQUIRY,
  GENERAL_QUESTION, OTHER). Topics are per tenant; editing them comes with the Settings work.
- **Tiers.** (1) Phrase rules, only for topics the tenant has, and only when every phrase that
  fires belongs to one topic: no model call, confidence 0.9. (2) Fast ML: a later PR. (3) The model
  via `zyrox.llm` with prompt `classify` v1.
- **G3 before the model.** Mail text is masked (emails, long digit runs; order numbers and prices
  stay) and fenced as data. A phrase-based injection check runs first: a mail that tries to give the
  AI orders is stored for a person and **never reaches the model**.
- **G4 after the model.** The JSON schema is built per tenant so `topic` and `intent` are enums of
  the allowed values (an invented topic fails validation, retry once, then a person). An order id is
  kept only if it has the right shape and is literally written in the mail. Confidence below 0.6
  keeps the guess but sets `needs_person`.
- **Nothing is dropped.** Mail that cannot be classified safely is stored as topic `Other`,
  `needs_person = true`, with a flag: `no_model` (fake mode: rules still work, no retry storm),
  `model_unavailable` (real model down through all attempts; earlier attempts retry with back-off),
  `model_output_invalid`, `low_confidence`, `prompt_injection_suspected`.
- **Idempotent.** The job skips a message that is not `ready` or already has a classification.
  Network and S3 calls happen outside any database transaction (read, decide, write).
- **Audit and logs.** One `message.classified` system event per message (topic, intent, method,
  confidence, flags: no entities, no text). Logs carry the message id, method, topic and the
  `needs_person` flag only. Tests check that no subject, sender or body appears in either.
- **Inbox.** The list shows the topic and filters by it; `topic-counts` returns a count per topic
  (unclassified mail counts under All only); the detail returns the classification, and the screen
  shows topic, intent, entities, confidence, the reason and "A person should check this one".
  Status stays `with_person` because nothing replies automatically yet; mailboxes are draft-only
  (ADR-0012).

## Not here

Topic correction and the example bank (PR 3), the fast ML tier (PR 4), customer match (PR 5).
Rules are code defaults; per-tenant rule editing is not built. The prompt and rules have been
proven against fake models only: run `scripts.llm_check` once Ollama is installed.
