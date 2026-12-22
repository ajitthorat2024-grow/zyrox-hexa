# PR 9 plan: `feat/real-policy-proposals` (ADR-0028)

## Goal
An admin can propose new rules; stricter changes apply at once, risky ones wait for a different admin to approve; Settings shows the pending change from the real API.

## Spec
- `docs/adr/0028-policy-proposals-and-settings-api.md` (all 9 points), ADR-0025 (policies table), `docs/03-api-contract.md` lines 129-131 and 152, `docs/04-data-model.md` (add the `policy_proposals` row).
- `docs/decisions-log.md` 2026-12-14 (25,000 INR, 0.85), 2026-12-20 (second admin), 2026-12-21 (no row = default v1; PR 9 calls `ensure_policy`; mapping rules).
- Existing: `src/zyrox/policy/{loader,store}.py`, `apps/api/policy_routes.py`, `apps/api/stubs.py` lines 150-151 (remove the two stubs), schemas `NewPolicyProposal`, `ProposalResult`, `PolicyProposal`, `Policy.pending` (already in `apps/api/schemas.py`), `settings_routes.py` (pattern: `require_permission("settings:manage")`, `require_csrf`, `tenant_session`), Settings `Rules` component and mock handlers (`apps/dashboard/src/mocks/handlers.ts` ~845-870).

## Design check
No further ADR needed: ADR-0028 is accepted and covers the table, risky rules, approve-only and audit events. Two migration details the ADR does not spell out (both inside its intent, logged as defaults below):
1. `policies` has `revoke update, delete, truncate ... from app` (migration 0023), but ADR step 4 sets the old row `active=false`. Migration 0026 must `grant update (active) on policies to app` (column-level; `doc` stays immutable).
2. "In-app notice" for a superseded proposer needs a notices store that does not exist. Default: audit event `policy.superseded` only (carries both user ids); no new table. Nothing else new (no service, store or dependency).

## Interfaces
Migration `migrations/versions/0026_policy_proposals.py` (down_revision "0025"; 0025 is user invites; verify no newer file before writing):
```
policy_proposals(id uuid pk default gen_random_uuid(), tenant_id uuid not null references tenants(id),
  base_version int not null, doc jsonb not null, risky bool not null,
  proposed_by uuid not null references users(id), status text not null default 'pending'
  check (status in ('pending','approved','superseded')), decided_by uuid references users(id) null,
  created_at timestamptz not null default now(), decided_at timestamptz null,
  foreign key (tenant_id, base_version) references policies (tenant_id, version),
  unique (tenant_id, id))
unique index policy_proposals_one_pending on (tenant_id) where status='pending'
RLS enable + tenant_isolation policy (same text as 0023); grant select, insert, update(status, decided_by, decided_at) to app; revoke delete, truncate.
grant update (active) on policies to app.
downgrade: drop table policy_proposals; revoke update (active) on policies from app.
```
`src/zyrox/policy/proposals.py` (new, ~200 lines):
```
class ProposalError(Exception): status:int; code:str; title:str
def is_risky(old: PolicyDoc, new: PolicyDoc) -> bool                # pure, Decimal compare
def doc_from_topics(old: PolicyDoc, topics: list[TopicRuleIn]) -> PolicyDoc   # raises ProposalError(422)
def propose(session, tenant_id, user_id, topics, trace_id) -> tuple[int, bool]  # (version, needs_second)
def approve(session, tenant_id, user_id, proposal_id, trace_id) -> int          # new active version
def pending_view(session) -> s.PolicyProposal | None   (proposed_by name from users, created_on UTC date)
```
- `propose` first calls `ensure_policy` (writes v1 if none). Validation: unknown/duplicate topic, unchanged doc, confidence outside 0..1, negative amount, currency not equal to the policy currency in a way other than the loader accepts: 422. Any `mode == "auto_send"` anywhere: 422 code `auto_send_unavailable`, title "Auto-send is not available yet". Check `auto_send` before computing risk.
- Not risky: insert version+1 (created_by=user), set old `active=false`, then insert new active (order: deactivate first, because of `policies_one_active`), also mark any pending proposal `superseded` (+ `policy.superseded` event). Audit `policy.proposed` (risky false) and `policy.approved`-free: one `policy.proposed` row with `applied:true`, new version. Return `{version:new, needs_second_approval:false}`.
- Risky: insert `policy_proposals` pending; an existing pending one becomes `superseded` first (+ `policy.superseded` event with old proposer id and new proposer id). Audit `policy.proposed` (risky true). Return `{version: base_version, needs_second_approval:true}`.
- `approve`: row lock `for update`; unknown/other tenant id 404 `not_found`; status not pending 409 `not_pending`; `user_id == proposed_by` 403 `second_admin_required`; active version != base_version: mark `superseded`, audit `policy.superseded` (commit that, then 409 `stale_proposal`; the route must not roll the supersede back, so raise after the session block or write via a returned flag); else deactivate old, insert version base+1 from stored `doc`, set `approved`, `decided_by`, `decided_at`, audit `policy.approved`.
- Audit rows: `actor_kind='user'`, `actor_user_id`, `subject_type='policy'`, `subject_id=<proposal id or version>`, `trace_id` = the request trace id (the same hex also sent in `X-Trace-Id`), detail only ids/ints/bool: `proposal_id, old_version, new_version, risky, proposed_by, approved_by`. No topic text beyond nothing; no amounts needed.

Routes (extend `apps/api/policy_routes.py`; admin = `settings:manage`; CSRF):
- `POST /api/v1/policies/proposals` body `{topics:[{topic,mode,min_confidence,max_amount:{amount:"25000",currency:"INR"}|null}]}` -> 200 `{version, needs_second_approval}`.
- `POST /api/v1/policies/proposals/{id}/approve` -> 200 `{version, needs_second_approval:false}` (reuse `ProposalResult`; the contract left the body empty). 403 `second_admin_required`, 404, 409 `stale_proposal` / `not_pending`.
- `GET /policies/current` now fills `pending` (id, proposed_by name, proposed_by_id, created_on, topics mapped like the active list). Read stays side-effect free.
- No reject/withdraw endpoint (ADR point 6).
- Regenerate OpenAPI (`make openapi`) and `schema.ts`; remove the two stubs.

## Acceptance tests
Unit (`tests/unit/test_policy_proposals.py`)
1. `is_risky`: lower `min_confidence` true; equal or higher false; raise `max_amount` true; lower false; amount 25000 vs 25000.00 equal (Decimal, not float); currency change true; `draft->auto_send` true; sensitive topic person->draft true; draft->person false; new topic as `person` false.
2. `doc_from_topics` rejects unknown topic, duplicate topic, confidence >1, negative amount, and `auto_send` (code `auto_send_unavailable`); a client-sent `risky` field is ignored (extra field not accepted by the model).
Integration (`tests/integration/test_policy_proposals_api.py`, real DB)
3. Admin A lowers nothing, tightens Refunds to 0.9: applied at once, response `{version:2,false}`, GET shows v2, v1 inactive, one active row only.
4. Admin A lowers confidence 0.85->0.8: `{version:1,true}`, GET `pending` set with A as proposer, active still v1.
5. A approves own proposal: 403 `second_admin_required`; nothing changed.
6. Admin B approves: 200, v2 active with the proposed doc, proposal `approved` with `decided_by` B.
7. Raise Refunds `max_amount` to 30000: risky; moving Complaints to draft: risky and, once approved, Complaints is removed from `sensitive_topics` (so the engine acts on the change).
8. `auto_send` in a proposal: 422 `auto_send_unavailable`, no rows written.
9. Stale: A proposes (risky), a not-risky change by B applies (v2), then C approves A's proposal: 409 `stale_proposal`, proposal is `superseded`, `policy.superseded` row written (the supersede persists despite the 409). Note: step B's apply also supersedes the pending one, so also assert approve on a `superseded` row gives 409.
10. A second risky proposal supersedes the first (one pending max; first becomes `superseded`; `policy.superseded` has both user ids).
11. Tenant with no `policies` row: propose writes v1 then proposal against v1; GET before propose still writes nothing.
12. Roles: supervisor, agent, reviewer, ml_lead get 403 on both POSTs; any role gets 200 on GET; missing CSRF 403; unauthenticated 401.
13. Each propose / apply / approve / supersede writes exactly one audit row of the right action in the same transaction (force an error after the insert: neither proposal nor audit remains); rows carry `actor_user_id` and `trace_id` equal to the `X-Trace-Id` header; detail has only the whitelisted keys.
14. No mail text or topic names in logs (caplog scan for a marker topic name "SecretTopicMarker" added via the topic list is rejected as unknown, so instead assert log records of the request carry only ids).
15. Idempotency: approving an already approved proposal gives 409 `not_pending` and creates no third version; replaying a not-risky identical proposal gives 422 "no change".
16. Concurrency: two admins approve simultaneously, exactly one wins (the other 409), one new version.
Migration (`tests/integration/test_migration_0026.py`, same style as 0023/0025 tests)
17. upgrade creates the table, the one-pending partial index, RLS enabled, `app` cannot delete or update `doc`; `app` can update `policies.active` only; downgrade then upgrade round-trips cleanly.
Isolation (`tests/isolation/test_policy_proposals_isolation.py`)
18. Tenant B cannot see, approve (404, identical to unknown id) or supersede tenant A's proposal; B's `GET /policies/current` has `pending:null`; direct `app` select as B returns 0 rows; insert with A's tenant id as B fails the RLS check; composite FK refuses a base_version of another tenant.
Playwright (`apps/dashboard/e2e/policy-proposals.spec.ts`, mock + `answer()` helper, invented names only)
19. Admin tightens a rule: sends the full topic list, toast "Rules updated.".
20. Lowering confidence asks first; after confirm a request is sent and the page shows the amber "waiting for a second admin" bar.
21. The proposer sees "Approve change" disabled with "You proposed it, so another admin has to approve."; a second admin signs in and approving shows "New rules are live."
22. 403 `second_admin_required`, 409 `stale_proposal` and 422 `auto_send_unavailable` each show their plain message, never "saved"; a stale 409 refreshes the page data.
23. Non-admin sees rules read-only; a one-admin tenant sees "Needs a second admin" text on a risky attempt (see ambiguity 6).
Existing specs (`flows.spec.ts`, `settings-real.spec.ts`) stay unchanged and green.

## Steps (each under ~150 lines)
1. Migration 0026 + `docs/04-data-model.md` row + migration and isolation tests (17, 18 first, they fail until the migration exists).
2. `policy/proposals.py`: `is_risky`, `doc_from_topics`, unit tests (1, 2).
3. `propose` and `approve` with audit, supersede, locking; integration tests (3-16).
4. Routes, `pending_view`, remove stubs, `make openapi`.
5. Dashboard: handle new error codes in `Rules` (messages from the problem `title`, refresh on 409), mock handler updates to mirror server rules (409/422), Playwright spec (19-23).
Estimate: source about 380 lines (migration 45, proposals 200, routes 70, dashboard 60); tests extra. Under the 400 limit, but if the service grows past ~220 split as 9a (steps 1-4, backend) and 9b (step 5, dashboard).

## Risks and open questions (defaults for the decisions log; none is pricing, privacy or client promise)
1. Moving a sensitive topic off person: the engine ignores `topics` while the name is in `sensitive_topics`. Default: on approval, remove it from `sensitive_topics` and set its rule. Always risky. Stricter alternative if Ajit prefers: reject with 422 until a later ADR.
2. Superseded notice: audit event only, no in-app notice (would need a new table). Default accepted.
3. Not-risky apply when a pending proposal exists: default the pending one is superseded (the base version moves, so it would be stale anyway), with `policy.superseded`.
4. `needs_second_approval:true` response `version` is `base_version` (as ADR). Approve response returns the new version.
5. Sensitive topics not in `topics` come back from the client as `person`/1.0 rows; the server ignores those if unchanged, so editing other rules never rewrites `sensitive_topics`.
6. Single-admin tenant: the risky proposal is created and sits pending (ADR watch item); the UI says "Needs a second admin". Default: no extra server check.
7. Approval 409 stale: mark `superseded` and commit, then return 409 (two-step so the state change persists).
8. Who may propose: `settings:manage` (admin only), as the contract says `[A]`. Supervisor cannot.
9. Column-level `grant update (active)` on `policies` (see Design check 1): safest, keeps `doc` immutable; logged as a default.
