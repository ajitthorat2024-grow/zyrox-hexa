# ADR-0032: Effect outbox, dispatcher, send caps and kill switch

Status: Accepted — recommended option, pre-approved by Ajit 2026-12-20; revisit on review. Date: 2026-12-20. Builds on ADR-0012 (draft-only mailboxes, `send_guard.dispatch`), CLAUDE.md rules 3, 7 and 8, Developer Guide 9.12, `docs/04-data-model.md` (`tenant_settings`). Needed by M5.3, and by the chat reply in ADR-0031.

## Context
`effect_outbox` is in the frozen table list but does not exist yet. Today `send_guard.dispatch` refuses every send on a `draft_only` mailbox. M5.3 must add the outbox, a dispatcher that checks the kill switch and caps before every send, and idempotency so a double approve sends once.

## Decision
1. **`effect_outbox`** (RLS by tenant): `id`, `tenant_id`, `kind` (`email_reply | chat_message`), `idempotency_key text` (unique per tenant), `payload jsonb` (ids and template slots only: review item id, draft id, account id; no filled customer values and no mail body), `status` (`pending | sending | sent | failed | blocked | dead`), `attempts int`, `next_attempt_at`, `trace_id`, `manifest_id`, `created_at`, `sent_at null`. Written in the same transaction as the decision (approve). Duplicate key returns the existing row.
2. **Dispatcher** (in `apps/worker`): claims rows with `for update skip locked`, and before every send runs, in this order: kill switch, `send_mode` of the account (`send_guard.dispatch`, unchanged), hourly cap, daily cap. Any refusal sets `blocked` and keeps or creates the review item; nothing is dropped. Failures back off (1, 5, 30 minutes), after 5 tries `dead` with a review item. Locally every send goes to Mailpit.
3. **Kill switch storage.** The existing `tenant_settings.auto_reply_paused` column (migration 0001). The dispatcher reads it from the database for each send batch and per send (no cache longer than 1 second), so "within 5 seconds" holds. `GET/PUT /settings/kill-switch`: admins only (`settings:manage`), a UI confirmation when turning auto-replies back on (pausing is one click, the safe direction), audited with the actor, old and new value (the number of waiting sends is added to the audit row when the dispatcher arrives, in a later PR). No second admin needed (it is the fast way to stop, and the UI rules ask only for a confirmation). While paused, would-be auto sends become Needs approval items (`reason_code kill_switch`), chats stop being answered by the AI and go to `waiting_person`.
4. **Caps.** `tenant_settings.max_auto_replies_per_hour` (default 600, `docs/04`) and a daily cap of 10 times the hourly value, both enforced from a count of `sent` rows. Caps apply to all sends, including human-approved ones; an admin can raise them in settings. Both rules (daily = 10 x hourly; caps cover human-approved sends) are recorded in `docs/decisions-log.md` (20 Dec, 'Ajit to confirm', taken by default, revisit).
5. **Mode.** `draft_only` accounts still never send (ADR-0012). Nothing in this ADR changes the Gmail scope.
6. **Audit.** `send.queued`, `send.sent`, `send.blocked`, `send.failed` with ids, reason code, `trace_id`, `manifest_id`. No mail text.

## Options considered
- **A message broker (SQS/Kafka).** New service. Lost: Postgres with SKIP LOCKED is already the queue.
- **Kill switch in Valkey only.** Faster, but loses the record and fails open if Valkey is down. Lost: database is the source, Valkey is not used.
- **Outbox in Postgres, flag in `tenant_settings` (chosen).**

## Consequences
- One new table, one migration, isolation test, a dispatcher loop and its idempotency, cap and kill switch tests (including "approve twice sends once").
- Size: about 400 lines; split into M5.3a (table, enqueue, idempotency) and M5.3b (dispatcher, caps, kill switch).
- Watch: caps counted from `sent` rows need an index on `(tenant_id, sent_at)`.
