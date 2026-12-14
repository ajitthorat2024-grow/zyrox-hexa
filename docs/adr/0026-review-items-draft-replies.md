# ADR-0026: Review items, draft replies and reply templates

Status: accepted. Ajit accepted it on 2026-12-14. Date: 2026-12-14. Builds on ADR-0023 (ids only at rest, ownership G6a), ADR-0024 (masking at the LLM client), ADR-0010 (retention cascade) and ADR-0025 (policy). Plan: `.claude/reports/m5-limited-plan.md`.

## Context
`docs/04-data-model.md` describes `review_items` and `draft_replies`, but they do not exist yet, and two parts of that description cannot be built now: there are no chat tables (`conversation_id`) and no release manifests (`manifest_id`). The data model also stores the filled reply body, which would keep customer names and amounts at rest and clash with ADR-0023. Scope now: refund status and delivery status drafts, nothing is sent.

## Decision
1. **Tables** (migration 0024, number checked by the coder): `review_items` and `draft_replies` as in `docs/04-data-model.md`, with these changes. No `conversation_id`; `source_kind` stays and only `email` is allowed. `draft_replies.manifest_id` is dropped and replaced by `policy_version`, `template_id`, `template_version`, nullable `prompt_version` and `model`. Composite foreign keys `(tenant_id, inbound_message_id)` to `inbound_messages (tenant_id, id)` with `on delete cascade`, so retention deletes them and a row cannot cross tenants. `review_items` and `draft_replies` are each unique on `(tenant_id, inbound_message_id)`. Row-level security by tenant on both.
2. **No customer values at rest** (Ajit, 2026-12-14). `draft_replies.body_template` holds the wording with slot tokens (`{{customer_name}}`, `{{refund_amount}}`, ...). `facts` holds `[{label, slot, source_table, source_ref, field}]`: ids and field names, no values. The Inbox fills the slots from a live lookup (5-minute in-process cache) each time the message is opened and runs G6b again on the filled text. If the customer system is down it says so and shows no body. No filled text is stored anywhere. `edited_body` is not created in this scope.
3. **Reply templates** are versioned files `prompts/replies/<template_id>.yaml` with `id`, `version`, `intent`, `slots`, `approved_by`, `approved_on` and `body`. A template with `approved_by` or `approved_on` empty does not load, and the case goes to a person (`template_not_approved`). Literal text in a template has no digits or currency signs: every number, date, id, name and amount comes from a slot. A unit test lints this. The wording is client-facing. It was approved by Ajit on 2026-12-14 (recorded in `docs/decisions-log.md`); `approved_by` and `approved_on` are set in each file.
4. **Intent map** (Ajit, 2026-12-14). `REFUND_STATUS` gives a refund draft. `ORDER_STATUS` gives a delivery draft that states the order status text only, never a date (the record has no delivery date). `DELIVERY_ISSUE` (late, missing, damaged) always goes to a person: a review item with mode `person`. Other intents (for example `REFUND_REQUEST`) create no review item.
5. **Draft only.** No `effect_outbox` row, no import of `zyrox.effects` or any send client from `zyrox.compose` or `zyrox.policy`. A test proves it.
6. **Trace.** The review item's `trace_id` comes from `inbound_messages.trace_id`; `record_system_event` gains an optional `trace_id` argument.
7. **Contract change (additive).** `GET /messages/{id}` `reply` becomes `{state:"draft|none", body|null, sent_at:null, unavailable:bool, why:{mode, reason_code, reason_text, confidence, policy_version}, facts:[{label, source}], checks:[{gate,name,passed}], review_status}`. `GET /review-items/count` counts real pending items. `sent` is never returned in this scope. `docs/03-api-contract.md` and the generated client are updated in the same PR.
8. **Job.** A new job kind `compose` on the existing queue, enqueued after the customer link is stored, with `dedupe_key = message_id`. LLM polish of the wording is off and is a later optional PR.

## Options considered
- **Store the filled body encrypted** (as `docs/04-data-model.md` says). Easier to show, but keeps names and amounts at rest and needs a retention and access decision. Lost for now; Ajit chose slots only.
- **Store the filled body in plain text.** Breaks the no-personal-data-at-rest direction. Lost.
- **Slots plus live fill (chosen).** Costs one live lookup per view, and shows "unavailable" if the client system is down.

## Consequences
- Two new tables, one migration. No new service, data store or dependency.
- Easier: nothing personal sits in our tables, and retention is a cascade. Harder: the Inbox depends on the customer system being up to show a body.
- A draft shown later can differ from what the worker checked if the record changed; G6b runs again at view time and the checks list shows the latest result.
- Safe defaults to review (logged in `docs/decisions-log.md`): only `approved` and `processing` refunds are answered; complaints are sensitive; English; greeting uses the name on the record; drafts visible to any signed-in role of the tenant (POC, revisit before the first real client).
- Isolation tests in `tests/isolation/` for `review_items` and `draft_replies`.
