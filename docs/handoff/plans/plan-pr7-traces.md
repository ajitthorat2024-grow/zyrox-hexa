# PR 7 plan: real GET /traces/{trace_id} (branch feat/real-traces)

## Goal
Replace the stub with a read-only trace built from the `audit_events` rows of one trace id, for the signed-in tenant only.

## Spec
- `docs/03-api-contract.md` Audit (S7): `GET /traces/{trace_id}` [S,A,G] returns `{trace_id,total_ms,steps:[{name,detail,offset_ms,status,gate?}],model_version,policy_version,manifest_id,kms_key_alias}`; plus line 147: also `customer`, `topic`, `started_at`.
- Schema already exists: `apps/api/schemas.py` `Trace`, `TraceStep` (status `info|ok|ai|blocked|sent`). Stub: `apps/api/stubs.py:129` (remove that line).
- Pattern: `src/zyrox/audit_log/service.py` and `apps/api/audit_routes.py` (PR 6): whitelist reads, `tenant_session`, `AuthError` problem JSON.
- UI: `apps/dashboard/src/app/(app)/audit/page.tsx` `Trace` component already calls the endpoint and renders `Timeline`; mock in `mocks/handlers.ts:656`. Agents see one trace from a message/chat (page.tsx:261).

## Findings (data)
- `audit_events` has `trace_id` (indexed `(tenant_id, trace_id)`), `gate`, `result`, `at`, `action`, `detail` jsonb; RLS on, append-only.
- `jobs` has NO trace_id column (payload jsonb only); RLS on. `llm_calls` has NO trace_id column (numbers and names only); RLS on.
- So jobs and llm_calls cannot be joined to one trace without a migration. Config has `kms_key_alias` (settings) and `langfuse_host` (empty = not configured); the contract has no Langfuse link field.

## Design check
No new table, service or store: audit_events only. Adding `trace_id` to `llm_calls`/`jobs` would be a schema change, so NOT done here (ADR needed if Ajit wants model/latency per trace; listed in questions). New permission `traces:read` (admin, supervisor, agent) in `src/zyrox/auth/permissions.py`: this is a role-table change, no ADR, matches the contract [S,A,G]. No ADR needed for this PR.

## Interfaces
- `GET /api/v1/traces/{trace_id}`, operation_id `get_traces_trace_id`, `response_model=s.Trace`, needs `traces:read`. trace_id: path, max length 100. Sets `X-Trace-Id` header (new uuid hex, like PR 6).
- `src/zyrox/audit_log/trace.py` (new, keeps service.py small):
  - `@dataclass(frozen=True) TraceData: trace_id, customer, topic, started_at, total_ms, steps: list[StepData], model_version, policy_version, manifest_id`
  - `StepData: name, detail, offset_ms, status, gate`
  - `def get_trace(session: Session, trace_id: str) -> TraceData | None` (None when no rows).
- One query, fully written text, bound param only: `select at, action, gate, result, actor_kind, detail->>'channel', detail->>'mode', detail->>'topic', detail->>'customer_ref', detail->>'manifest_id', detail->>'policy_version', detail->>'model_version', detail->>'duration_ms' from audit_events where trace_id = :t order by at, id limit 200`. No tenant filter written by hand; RLS does it.
- Mapping (one table `_STEPS` action -> (name, status)); unknown actions -> name = the action code itself with `_`/`.` turned into spaces is NOT allowed; use fixed name "Other step" status `info`. Known: `ingest.*`/message received -> "Email received" info; `spam.*` -> "Spam check" ok/blocked; `message.classified` -> "Classified" ai; `compose.decided` -> "Reply decided" ai (detail "Auto-send" or "Needs approval" from mode); `send.blocked` -> "Send blocked" blocked; `review.approved` -> "Approved by a person" ok; `message.escalated` -> "Sent to a person" info; send/dispatch ok -> "Reply sent" sent. `gate` passes through from the column (e.g. `G6b`).
- `detail` text is built only from a fixed phrase plus whitelisted scalars: gate code, mode, result code, `duration_ms` int. Never copy other `detail` keys, never `subject_id` text, never actor names.
- Top fields: `customer` = `customer_ref` (id, "" if missing), `topic` whitelisted code string, `started_at` = first `at`, `offset_ms` = `(at - first_at)` in ms (>=0, ordered), `total_ms` = last offset. `manifest_id`/`policy_version`/`model_version` = first non-null across rows else "". `kms_key_alias` = `get_settings().kms_key_alias`.
- Errors: no rows -> 404 `not_found` (same body for unknown and other tenant's id); missing permission -> 403 `forbidden_role` (existing dependency behaviour).

## Acceptance tests
Backend (`tests/api/test_traces.py`, integration):
1. Known trace id returns steps ordered by time; first offset is 0; offsets never decrease; `total_ms` equals the last offset.
2. Customer, topic, started_at, manifest_id, policy_version, model_version come from the events; absent values are "".
3. Unknown trace id returns 404 `not_found`.
4. Another tenant's trace id returns 404, identical body to unknown.
5. Admin, supervisor and agent get 200; reviewer, ml_lead and signed-out get 403/401.
6. A step's `detail` never contains text planted in non-whitelisted `detail` keys (plant a marker string such as `SECRET-BODY.example` in `detail.body`, `detail.subject`, `detail.prompt`, `detail.output`; assert absent from the full response JSON).
7. An unknown action code yields "Other step" with no raw code or detail text.
8. `gate` appears on steps that have it (e.g. `G1`, `G6b`) and is null otherwise.
9. The request writes no row (audit_events count unchanged) and no application log line contains the planted marker or the trace's customer ref.
10. Over 200 events for one trace is capped at 200 (no unbounded read).
Isolation (`tests/isolation/test_trace_isolation.py`): two tenants hold the same trace_id string; each sees only own steps; tenant A cannot read tenant B's; app role (non-superuser) used.
Unit (`tests/unit/test_trace_steps.py`): mapping table covers every action in `_STEPS`; offsets maths; whitelist.
Permissions unit: `permissions_for` has `traces:read` for exactly admin, supervisor, agent.
Playwright (`apps/dashboard/e2e/trace-real.spec.ts`, real mode like `audit-real.spec.ts`): admin clicks an audit row and sees the steps, offsets and "stored encrypted with key" line; agent opens `/audit?trace=<id>` and sees the trace but not the log; unknown id shows the error state (not a blank); no mail text on the page. Dashboard code change is needed only if the 404 state is not already shown by `Loadable` (check; likely none). Run `make openapi` only if the schema changes (it does not).

## Steps
1. `permissions.py`: add `traces:read` to admin, supervisor, agent (~5 lines) + unit test.
2. `audit_log/trace.py`: query, mapping, `get_trace` (~110 lines).
3. `apps/api/trace_routes.py`: route, 404, header (~45 lines); register router in the app factory; delete the stub line in `stubs.py`.
4. Tests: backend, isolation, unit (QA, spec-first).
5. Playwright spec (+ small UI fix only if the error state is missing).
Estimated source ~170 lines, within 300; whole PR under 400 with tests.

## Risks and open questions (defaults for decisions-log)
1. Model version, latency and tokens per trace: `llm_calls`/`jobs` lack trace_id. Default: audit_events only; `model_version` comes from `detail.model_version` when the pipeline writes it, else "". Per-call detail needs a migration adding `trace_id` to `llm_calls` (ADR, later). Not a pricing/privacy question; taken by default.
2. Who may read: contract says [S,A,G]; the audit log is [S,A]. Default: follow the contract (new `traces:read`), agent sees only by direct id. Taken by default.
3. Langfuse link: the contract has no field and `langfuse_host` is empty. Default: no link in this PR; revisit when Langfuse is live.
4. Customer shown as the `customer_ref` id, not a name (spec rule: ids not names). Default taken. If the UI should show a display name, that needs a record lookup: STOP: Ajit must answer (privacy).
5. `manifest_id` is still blank in events until the hardening PR (decisions-log 20 Dec); returns "" until then. Default taken.
6. Which pipeline layers already write audit rows with a trace id is partial (only compose, send, classify, review, escalate seen); steps will be sparse for older events. Default: show what exists; no backfill.
