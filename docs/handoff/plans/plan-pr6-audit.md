# PR 6 plan: real audit list and CSV export (`feat/real-audit-list-export`)

Status: planned. No migration, no ADR needed (reads and one insert on the existing `audit_events`; behaviour already decided in decisions-log 2026-12-20 "Audit export").

## Goal
Replace the two 501 stubs `GET /api/v1/audit-events` and `GET /api/v1/audit-events/export.csv` with real, tenant-scoped, ids-only routes; the export is itself audited.

## Spec
- `docs/03-api-contract.md` Audit (S7): `GET /audit-events?channel=&result=&from=&to=&q=&cursor=` [S,A]; export [S,A] "streamed CSV, audited"; lists are `{items,next_cursor}`; errors RFC 9457.
- `docs/01-product-spec.md` S7: append-only; export Admin/Supervisor and itself audited.
- `docs/decisions-log.md` 2026-12-20 Audit export row (columns, 31 days, 100,000 rows, formula escaping, `audit.exported`).
- `docs/04-data-model.md` + migration 0001: `audit_events(id bigint identity, tenant_id, at timestamptz, actor_kind, actor_user_id, action, gate, result, subject_type, subject_id, trace_id, detail jsonb)`. The time column is `at` (not `created_at`). Index `audit_events_tenant_at_idx (tenant_id, at desc)` and `(tenant_id, trace_id)` already exist, so NO migration. RLS `tenant_isolation`; app role has `revoke update, delete, truncate` (append-only).
- Pattern: `src/zyrox/team/service.py` (keyset cursor, url-safe base64, `decode_cursor` returns None on a bad one) and `apps/api/team_routes.py` (limit clamp 1..100, 400 `bad_cursor`, `tenant_session`, `require_permission`).
- Permissions: `audit:read` and `audit:export` already exist for admin and supervisor only. Nothing to add. Agent, reviewer, ml_lead get 403 `forbidden`.

## Design check
No new table, service, store, dependency or default. New package `src/zyrox/audit_log/` (name avoids clashing with `common/audit.py`), new `apps/api/audit_routes.py`; remove the two `_stub` lines and `_AUDIT_FILTERS` from `apps/api/stubs.py` (leave a "real: audit_routes.py" comment, as other routes do). No ADR.

## Interfaces
Schemas (`apps/api/schemas.py`, `AuditEvent` already there, unchanged): `{id:str, at:datetime(UTC), channel:"email"|"chat", customer:str, topic:str, result:"auto_replied"|"approved"|"blocked", result_text:str, trace_id:str}`.

`src/zyrox/audit_log/service.py`
- `@dataclass(frozen=True) Filters: channel|None, result|None, start_utc: datetime, end_utc: datetime (exclusive), q: str|None`
- `ist_range(from_date: date|None, to_date: date|None) -> tuple[datetime, datetime|None]`: IST day boundaries: start = `from 00:00 +05:30` as UTC, end = `(to + 1 day) 00:00 +05:30` as UTC (exclusive). Both optional for the list.
- `encode_cursor(row) -> str` / `decode_cursor(c) -> tuple[datetime, int] | None`: base64 of `"<at isoformat>|<id>"`; None when malformed.
- `list_events(session, filters, after, limit) -> list[EventRow]`: order `at desc, id desc`; keyset `(at, id) < (:at, :id)`; limit+1 fetched by the route.
- `count_events(session, filters) -> tuple[int, int]` returns `(count capped at MAX_ROWS+1, max_id)`.
- `stream_csv(engine, tenant_id, filters, max_id) -> Iterator[str]`: opens its own `tenant_session`, server-side cursor (`execution_options(stream_results=True, yield_per=1000)`), yields header then rows in the same order, bounded by `id <= max_id`.
- `escape_cell(value) -> str`: if the string starts with `=`, `+`, `-`, `@`, tab or CR, prefix `'`.
- `record_export(session, tenant_id, user_id, filters_summary, row_count, trace_id) -> None`.
- constants `MAX_ROWS = 100_000`, `MAX_DAYS = 31`.

Event mapping (kept in one table in the service, no joins to mail tables, never reads detail keys outside a whitelist):
- Only decision events appear in the LIST: action in `{compose.decided, send.blocked, message.classified, review.approved (future, harmless), customer.linked excluded}`; coder confirms real action names by grep. `result`: `send.blocked` or stored result `blocked` -> `blocked`; `compose.decided` with `detail.mode='auto_send'` -> `auto_replied`; `review.approved` -> `approved`; events that map to none are left out of the list.
- `channel`: `detail.channel` if in {email,chat}, else `subject_type` `inbound_message` -> email, `conversation` -> chat.
- `customer`: `detail.customer_ref` (an id) if present, else empty string; never a name or address.
- `topic`: `detail.topic` (a code) else empty.
- `result_text`: fixed phrases from the mapped result and actor role only: "Auto-replied", "Approved by a person", "Blocked" (no staff names).
- `trace_id`: stored value, else empty string.
- `q`: exact match on `trace_id` or on `detail->>'customer_ref'` (equals, case-sensitive, no LIKE so no wildcard injection); max 100 chars else 422.

Routes (`apps/api/audit_routes.py`, `prefix=/api/v1`, tag `audit`)
- `GET /audit-events` [`audit:read`]: query `channel, result, from, to, q, cursor, limit` (limit default 50, clamp 1..100). `from`/`to` are IST dates, inclusive, `from > to` -> 422 `bad_range`. Response `Page[AuditEvent]`. Bad cursor -> 400 `bad_cursor`. Unknown channel/result -> 422 (Literal types). Header `X-Trace-Id`.
- `GET /audit-events/export.csv` [`audit:export`]: same filters, `from` and `to` REQUIRED; span > 31 days -> 422 `range_too_long`; more than 100,000 matching rows -> 422 `too_many_rows` ("narrow the filters"). 200 `text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="audit-<from>-<to>.csv"`, `Cache-Control: no-store`, `X-Trace-Id`. `StreamingResponse` of `stream_csv`.
- CSV columns, in order: `event_id, time_utc, time_ist, channel, customer_ref, topic, result, actor_kind, actor_id, subject_type, subject_id, trace_id, manifest_id, policy_version` (decisions-log; `manifest_id` and `policy_version` from detail keys of those names, blank if absent). Export covers all actions (not only decision events) so the file is a full ledger; `channel/topic/customer_ref` blank when not applicable; `result` is the raw stored code. No `detail` dump, no reason text.
- Order: verify limit and range, count (cap), write `audit.exported`, commit, then stream. Audit row: `actor_kind='user'`, `actor_user_id`, `action='audit.exported'`, `result='ok'`, `subject_type='audit_export'`, `subject_id=<trace_id>`, `trace_id`, `detail={from,to,channel,result,q_used:bool,row_count,max_event_id}`. The free-text `q` is never stored (it may be typed by a person); only whether it was used. The row itself is excluded from its own file by the `id <= max_id` bound taken before the insert.

Dashboard (`apps/dashboard/src/app/(app)/audit/page.tsx`): small change only. Send `to` (today IST) next to `from` in `filters` so the export passes the required range; keep "Last 30 days" within 31 days. Surface a 422 message via the existing toast. MSW handlers already exist; update mock export to the new column set and add `to` filtering. Regenerate `apps/dashboard/src/api/schema.ts` with `make openapi`.

## Acceptance tests
Backend (`tests/integration/test_audit_routes.py`, `tests/unit/test_audit_log.py`):
1. Admin and supervisor get 200 on list and export; agent, reviewer and ml_lead get 403 on both; no session gets 401.
2. List returns newest first, `limit` clamps to 100, and following `next_cursor` through pages returns every row once with no repeats, even when many rows share one `at` (tie broken by id).
3. A malformed or tampered cursor gives 400 `bad_cursor`; a cursor containing NUL gives 400.
4. Filters: `channel`, `result`, `q` (trace id; customer ref) each narrow correctly; `q` with `%` or `_` matches nothing special; `q` over 100 chars gives 422.
5. IST boundaries: an event at 18:29 UTC on day D (23:59 IST) is inside `to=D`; one at 18:31 UTC (00:01 IST D+1) is outside; `from=D` includes 18:30 UTC of D-1; `from > to` gives 422.
6. List and export JSON/CSV never contain subject, body, address, name or phone: seed an event whose `detail` carries `subject`, `from_addr`, `body`, `name`, and assert none of those strings appear in any response or CSV; `result_text` holds no person name.
7. CSV formula escaping: cells beginning `=`, `+`, `-`, `@`, tab or CR (via customer_ref/topic/subject_id) are emitted with a leading `'`; quotes and commas are correctly quoted; unit test `escape_cell` for each prefix.
8. Export requires `from` and `to`; 32-day span gives 422 `range_too_long`; 31 days is allowed; 100,001 matching rows gives 422 `too_many_rows` and writes no `audit.exported` row (use a lowered `MAX_ROWS` via monkeypatch); exactly the cap is allowed.
9. A successful export writes exactly one `audit.exported` row with actor, filters, `row_count` equal to the CSV data lines, and a `trace_id` equal to the `X-Trace-Id` header; the row is not inside its own file; `q` text is not stored.
10. A refused export (403, 422) writes no `audit.exported` row.
11. Export is streamed: uses a server-side cursor and yields in chunks (test: generator yields the header before all rows are read; a 5,000-row export works with a small `yield_per` without loading all rows).
12. Idempotency: two exports write two rows (each is a real download); a list call writes no audit row.
13. No mail text in logs: with `caplog`, a list and export call log no detail values, only ids and counts.
Isolation (`tests/isolation/test_audit_log_isolation.py`; no new table, so this covers the new read path): tenant A's list and export never contain tenant B's rows (cursor from B's session is useless in A); `audit.exported` is written under the caller's tenant only; the app role still cannot update or delete `audit_events` (existing test kept).
Playwright (`apps/dashboard/tests/e2e/audit.spec.ts`, mock data): log renders with filters; Export CSV downloads a file for admin and supervisor; the button is hidden for agent; an over-range response shows the error toast; trace panel still opens from a row.

## Files and size
- new `src/zyrox/audit_log/__init__.py`, `service.py` (~140 lines)
- new `apps/api/audit_routes.py` (~90); register in `apps/api/main.py` (~2); trim `apps/api/stubs.py` (-10)
- `apps/dashboard/.../audit/page.tsx` (~6), `mocks/handlers.ts` (~15), regenerated `schema.ts` (generated, not counted)
- tests (QA): about 300 lines, separate from the source count.
Source estimate about 250 lines, under 380. No split needed.

## Risks, ambiguities and proposed defaults (log each in decisions-log)
1. `audit_events` has no channel, customer or topic columns; the screen needs them. Default: derive from `subject_type` and whitelisted `detail` keys (`channel`, `customer_ref`, `topic`); blank when missing. Real approvals and chats (M5, M6) will fill these; today most rows will show blanks. Open for the lead: confirm the writers of `compose.decided` and `message.classified` add `customer_ref` (an id) to `detail`; if not, a follow-up one-line change in those writers, not a schema change.
2. Which actions count as "an email or chat decision" for the list. Default: the whitelist above; all actions go into the export. Reversible by editing one mapping table.
3. `result_text` names ("Approved by Neha" in the contract). Default: no names, role phrase only ("Approved by a person"), stricter than the contract and matches ids-only. Contract note to update in `docs/03` addendum.
4. `audit.exported` written before streaming and committed, not in the same transaction as the rows read (the count is only final after streaming, and a dropped connection must not erase the record). The count is taken just before in a read of the same tenant and bounded by `id <= max_id`, so `row_count` equals the file lines. Default accepted; it is stricter (an export is never unrecorded).
5. `from` and `to` required for the export (the 31-day rule needs both); the list allows either missing (unbounded, newest first). Default as stated.
6. Free-text `q` never stored in the audit row (it may be a person's typed text). Default: store `q_used` only. This is a privacy choice, so listed for Ajit to confirm at review, but the default is the stricter option and not a promise to a client.
7. `trace_id` null rows return an empty string (schema says `str`). Default accepted.
8. Index `(tenant_id, at desc)` has no `id` tiebreak column; the keyset sort `(at desc, id desc)` is still correct, only a little slower on massive ties. Watch at 1M/month; any new index would need its own migration and ADR, not part of this PR.
9. `GET /traces/{trace_id}` is still a stub; the Trace panel will keep showing mock data in real mode until its own PR. Not in scope.
10. No item here touches pricing or a client-facing promise. Item 6 touches privacy (stricter default); mark "Ajit to confirm" in the log, not a blocker.
