# PR 4 plan: `feat/real-escalate-aiops` (about 230 source lines, one PR)

## Goal
Make "Send to a person" work for real (one `person` review item per message, reason masked, audited) and make `GET /aiops/health` answer from data we already hold, saying "not measured" where there is no source.

## Spec
- `docs/03-api-contract.md`: Inbox row `POST /messages/{id}/escalate [G,A] {reason}` (admin, agent); Overview row `GET /aiops/health`.
- `docs/04-data-model.md`: `review_items` (migration 0024; `unique (tenant_id, inbound_message_id)`, `source_kind` is `'email'`, `trace_id not null`, `reason_code`, `reason_text`).
- Rules: CLAUDE.md 1, 5, 8; ADR-0017 (ai-ops), ADR-0024 (redaction), ADR-0026 (review items).
- Patterns to copy: `src/zyrox/classify/corrections.py` (reason masked with `redact(...).text`, audit in the same transaction), `src/zyrox/settings/service.py` (no-op writes no audit), `apps/api/message_routes.py` (`post_correction`, `Corrector`, `require_csrf`), `apps/api/ops_routes.py` (`ai:read`).

## Design check
No ADR needed. No new table, column, service or dependency (the unique key already makes escalate idempotent; `reason_code` is free text, so `sent_by_person` needs no migration). Only one API-shape change: `AiHealth` fields become nullable (response widening, no store change).

## Interfaces
### Escalate
`POST /api/v1/messages/{id}/escalate`, body `s.ReasonRequest {reason: str}` (unchanged), CSRF required, permission `messages:escalate` (already in `permissions.py`: admin, agent; supervisor and reviewer get 403 `forbidden`). Response 204 unchanged, so the typed client and the Inbox dialog need no change.
- New `src/zyrox/review/escalate.py`:
  `def escalate(session, tenant_id: UUID, user_id: UUID, message_id: UUID, reason: str) -> Literal["created","exists","missing","bad_reason"]`
  (export from `zyrox.review.__init__`).
- Steps inside one `tenant_session` transaction:
  1. `why = reason.strip()`; empty or over 500 chars gives `bad_reason` (422 `reason_required`, "Say why, in 1 to 500 characters.").
  2. Select `trace_id` from `inbound_messages where id = :m and state = 'ready'`; none gives `missing` (404 `not_found`, "No such message.", same text as the other message routes; bad UUID also 404).
  3. `insert into review_items (tenant_id, inbound_message_id, reason_code, reason_text, trace_id) values (..., 'sent_by_person', 'Sent by a person: ' || redact(why).text, <message trace_id>) on conflict (tenant_id, inbound_message_id) do nothing returning id`.
  4. If a row came back: insert one `audit_events` row (`actor_kind='user'`, `actor_user_id`, `action='message.escalated'`, `result='ok'`, `subject_type='message'`, `subject_id=message_id`, `trace_id=<message trace>`, `detail={"review_item_id": "<uuid>"}`); return `created`. If nothing came back (item already there, from the AI or an earlier escalate, in any status): write nothing, return `exists`.
- Route returns 204 for both `created` and `exists`. The raw reason is never stored, logged or put in audit `detail`; the route and service do not log it.

### AI health
`GET /api/v1/aiops/health`, permission `ai:read` (admin only, same as `/ai-ops`; any other role gets 403), `response_model=s.AiHealth`. Move it out of `stubs.py` into `apps/api/ops_routes.py` (about 40 lines, window = last 24 hours, same `tenant_session`). Make every field nullable in `schemas.AiHealth`:
`gold_accuracy_pct: float|None` (latest `eval_runs.accuracy` x 100, 1 decimal), `avg_email_reply_s: float|None` (no source: always null), `guardrail_blocks_today: int|None` (no source: null), `model_version: str|None` (`model` of the newest `llm_calls` row), `drift: Literal[...]|None` (no source: null), `gpu_cost_today: Money|None`, `gpu_budget_today: Money|None` (no source: null).
A null means "not measured"; the API never invents a 0. Reuse the query helpers from `ai_health` (extract a small `_latest_eval` / `_latest_model` function rather than copying SQL).
Then run `make openapi` (updates `apps/dashboard/src/api/schema.ts`).

### Dashboard
- No dashboard change is required: the Overview card and AI Health page read `/ai-ops`, and the Inbox dialog already posts the escalate body. Leave `seed.aiHealth` and the `/aiops/health` mock as they are (a fully populated value still fits the widened type).
- Do not start calling `/aiops/health` from the UI (e2e `real-stubs-d1.spec.ts` asserts it is never called; keep it passing).

## Acceptance tests
Integration (`tests/integration/test_escalate_api.py`, `test_aiops_health_api.py`) and isolation (`tests/isolation/test_escalate_isolation.py`):
1. Agent escalates a ready message: 204; one `review_items` row with `reason_code='sent_by_person'`, `status='pending'`, `trace_id` equal to the message's; it appears in `GET /review-items` and in the pending count.
2. Escalating the same message twice gives exactly one item and exactly one `message.escalated` audit row; the second call is 204.
3. Escalating a message the AI already queued leaves that item unchanged (reason and id untouched) and writes no audit row.
4. A reason containing an email address and a phone number is stored masked (`a***@b***...`, digits starred); the raw values appear nowhere in `review_items`, `audit_events.detail` or captured logs (caplog).
5. Empty, blank or 501-character reason gives 422 `reason_required`; no row is written.
6. Unknown id, malformed id and a message of another tenant give 404 `not_found`; tenant B's message is never touched.
7. Supervisor and reviewer get 403; no session gives 401; a missing CSRF header gives 403 `csrf`.
8. Audit row and review item commit together (force a failure on the audit insert: no item remains).
9. Isolation: tenant A cannot read or see tenant B's escalated item through the API or an RLS session.
10. `GET /aiops/health` as admin with no data: 200, all fields null (nothing is `0`, `""` or a fake value).
11. With one `eval_runs` row (accuracy 0.8) and an `llm_calls` row: `gold_accuracy_pct == 80.0` and `model_version` is that row's model; fields with no source stay null.
12. Rows older than 24 hours and rows of another tenant are ignored.
13. Non-admin roles get 403; anonymous gets 401.
14. Update the two existing tests that assert 501 (`tests/integration/test_stats_api.py` near line 453 and `tests/unit/test_api_health.py` line 15) to the new behaviour; `GET /aiops/health` is no longer in the 501 stub list (check any stub-list test too).
15. OpenAPI: `AiHealth` fields are nullable; escalate keeps its 204.
16. Playwright: the existing Inbox escalate and Overview AI-health specs still pass unchanged.

## Steps
1. `src/zyrox/review/escalate.py` and export (about 55 lines).
2. Real route `post_escalate` in `apps/api/message_routes.py`; delete the stub line in `stubs.py` (about 30 lines).
3. `AiHealth` nullable in `schemas.py`; real `/aiops/health` in `ops_routes.py`; delete stub; add the removal comment in `stubs.py` (about 70 lines).
4. `make openapi`; fix the two old 501 tests (about 10 lines).
5. QA tests as listed (not counted in source lines).

## Risks and open questions (defaults for the decisions log, 2026-12-21, "taken by default; revisit")
1. Who may escalate: spec says admin and agent (`messages:escalate`). Default: keep exactly that (stricter; supervisor can assign but not escalate).
2. Escalate when an item already exists (AI-queued or decided): default is to keep it, return 204, change nothing, audit nothing (least data changed). The person's reason is dropped in that case. Alternative (a 409) would break the UI's success message.
3. Reason code `sent_by_person` and text `Sent by a person: <masked reason>`: matches the mock; free text, no migration.
4. Reason stored in `reason_text` (masked) and shown in Needs approval to every signed-in role: default accepted, since it is masked and capped at 500 characters. Not copied to audit `detail`. This is a privacy-adjacent default, so Ajit may want to confirm it in the PR.
5. Reply state for an escalated message with no `draft_replies` row: the coder must check that `GET /messages/{id}/draft` returns state `person` (not 404) for such an item; if it 404s, fix inside this PR only if under 20 lines, otherwise log it as a follow-up for PR 5.
6. Health fields with no source (`avg_email_reply_s`, `guardrail_blocks_today`, `drift`, GPU cost and budget): default null, shown as "not measured". Do not build proxies (for example the p95 of model calls is not the email reply time).
7. `gold_accuracy_pct` source: latest saved evaluation, any source including `backfill`. Default as stated; `/ai-ops` already does the same.
8. Role for `/aiops/health`: `ai:read` (admin only), matching `/ai-ops`. No STOP items (no pricing, client promise or new data).
