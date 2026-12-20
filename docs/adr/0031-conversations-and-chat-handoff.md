# ADR-0031: Conversations, chat messages, sessions and agent handoff

Status: Accepted — recommended option, pre-approved by Ajit 2026-12-20; revisit on review. Date: 2026-12-20. Builds on `docs/04-data-model.md` (S6 lists `conversations` and `chat_messages`), Developer Guide 9.14, `docs/03-api-contract.md` (Chats), ADR-0010 (retention), ADR-0024 (PII). Needed by the Chats screen in real mode and by M6.

## Context
S6 Chats (list, detail, stats, takeover, reply, release, resolve) is still 501. The tables are in the frozen list but have no columns, and no chat code exists (`src/zyrox/chat/` is empty). The website widget and WebSocket gateway are M6 and were set aside. The screen can be made real first, showing an honest empty state, and the agent actions can be built and tested before customers can chat.

## Decision
1. **`conversations`** (RLS, `unique (tenant_id, id)`, optimistic `version int`): `id`, `tenant_id`, `channel_account_id` (the chat site or own-bot account, composite FK), `visitor_ref text` (an opaque random id, never an email or name), `customer_ref text null` (a customer record id from the customer source, ids only, ADR-0023), `status` (`ai | waiting_person | agent | resolved`), `assigned_to uuid null`, `handoff_reason text null` (code), `last_at timestamptz`, `created_at`, `resolved_at null`. Index `(tenant_id, status, last_at desc)`.
2. **`chat_messages`** (RLS, composite FK to `conversations` `on delete cascade`): `id`, `tenant_id`, `conversation_id`, `role` (`customer | ai | agent`), `author_user_id null`, `text`, `sources jsonb` (document ids and versions only), `trace_id`, `created_at`. Index `(tenant_id, conversation_id, created_at)`.
3. **Names are not stored; message text is.** `customer_name` in the list is `Visitor` plus the last four characters of `visitor_ref` until a customer record is matched; then it is read live from the customer source and never saved (ADR-0023 rule). `last_text` is read from the newest `chat_messages` row at query time, masked with the ADR-0024 masking before it leaves the API when the dashboard's redact option is on, as in the Inbox. **Privacy note:** `chat_messages.text` is stored raw (the agent needs to read it and the audit trail needs it). Only `last_text` in the list is masked, and only when the redact option is on. It follows the same `retention_days` as mail (item 9). Messages typed by an agent also go through the ADR-0024 masking before any use in an LLM prompt (summaries, suggestions), as customer text does.
4. **Valkey sessions.** The AI's short memory (last turns, tool results, the visitor token) lives in Valkey under `chat:{tenant}:{conversation}` with a 30-minute idle TTL and no personal fields beyond masked turn text. The database is the record; Valkey is only working memory and can be lost without data loss.
5. **Stats.** `GET /conversations/stats` is two counts on `conversations`: `live` (status `ai` or `agent`, last activity in the past 30 minutes) and `waiting_person`. No rollup table.
6. **Takeover and release.** `POST /conversations/{id}/takeover`: update where `version = :v` and `status in ('ai','waiting_person')`; else 409 `already_handled`. It sets `agent`, `assigned_to`, bumps `version`, and the AI stops answering that conversation. `release` hands it back (`ai`), only by the assignee or an admin. `resolve` sets `resolved`. Each writes an audit event with ids.
7. **Agent reply.** `POST /conversations/{id}/messages` is allowed only for the assigned agent while `status = 'agent'`; it stores the message and writes an `effect_outbox` row of kind `chat_message` in the same transaction (rule 3), delivered by the dispatcher over the chat channel. Before M5.3 exists the route stores the message and returns 202 with `delivered:false`; nothing else is sent.
8. **Handoff trigger.** Set by the chat agent loop (M6) or by the customer's "talk to a person" request: `status = 'waiting_person'`, `handoff_reason` code, and an `audit_events` row. The kill switch (decisions log, 2026-12-20) forces new chats to `waiting_person`.
9. **Retention.** `conversations` older than `retention_days` since `last_at` are deleted by the daily retention job (messages cascade). Counts only go in the retention audit row.
10. **PII in logs.** Message text, visitor and customer values are never logged or put in traces; ids and counts only. Test fixtures use reserved example domains.
11. **Roles.** Read: any signed-in role (as the Inbox). Takeover, reply, release, resolve: admin and agent roles (`[G,A]` in the contract).

## Options considered
- **Keep the whole conversation in Valkey.** Fast, but loses the audit trail and the trace link, and a restart drops it. Lost.
- **Reuse `inbound_messages` for chat.** Mixes two lifecycles (spam, classify, retention) and breaks the Inbox counts. Lost.
- **Two tables plus Valkey working memory (chosen),** as the frozen design lists.

## Consequences
- Two new tables, one migration, and isolation tests for both. No new service: Valkey and the outbox are already in the design.
- Size: about 380 lines for tables plus read APIs (list, detail, stats, with an empty state in real mode); about 350 for the agent actions with the 409 race test; the widget, gateway and agent loop are M6 and stay optional.
- Watch: concurrency on takeover (two agents) needs a real two-session test; `chat_message` outbox delivery stays inactive until M5.3 and M6.
