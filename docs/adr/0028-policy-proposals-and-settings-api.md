# ADR-0028: Policy proposals, second-admin approval and the Settings rules screen

Status: Accepted — recommended option, pre-approved by Ajit 2026-12-20; revisit on review. Date: 2026-12-20. Builds on ADR-0025 (policy tables), ADR-0026 and `docs/03-api-contract.md` (`/policies/*`). Needed by M5.5 and by `GET /policies/current` in real mode.

## Context
ADR-0025 created the `policies` table (versioned rows, seeded from `policies/default.yaml`) and said the proposal flow is "a later task". The Settings screen (S10) needs `GET /policies/current`, `POST /policies/proposals` and `POST /policies/proposals/{id}/approve`. The spec (S10) says turning auto-send on or lowering a threshold must be approved by a second admin. Rule 9: prompts and policies are data, versioned. Today `auto_send` is rejected by the loader because nothing can send until M5.3.

## Decision
1. **Reads.** `GET /policies/current` returns the active `policies` row (`version`, `topics`) plus the one pending proposal if any. Any signed-in role may read it (it holds no customer data).
2. **Table `policy_proposals`** (new, RLS by tenant, composite FK to `policies (tenant_id, version)`): `id uuid pk`, `tenant_id`, `base_version int`, `doc jsonb` (the full proposed topic list), `risky bool`, `proposed_by uuid`, `status text` (`pending | approved | superseded`; V1 has no reject), `decided_by uuid null`, `created_at`, `decided_at null`. Partial unique index: one `pending` row per tenant.
3. **Risky** means any of: a topic turned to `auto_send`; `min_confidence` lowered; `max_amount` raised (`max_amount` is a `Decimal` with a currency, as a string in JSON; the comparison is done in `Decimal`, never float, and a currency change counts as risky); a sensitive topic (Complaints and the other always-person topics) moved off `person`. The server computes this by comparing with the active version; the client's word is ignored.
4. **Not risky** (a stricter change) is applied at once: a new `policies` row `version+1` is inserted, the old row set `active=false`, in one transaction, with `created_by` set. The response is `{version, needs_second_approval:false}`.
5. **Risky** stays `pending`; the response is `{version: base_version, needs_second_approval:true}`. `POST /policies/proposals/{id}/approve` needs an admin who is not `proposed_by`; the same person gets 403 `second_admin_required`. Approval inserts the new version and activates it in one transaction. A stale proposal (active version changed since `base_version`) is marked `superseded` and the approve returns 409.
6. **Approve only in V1.** There is no reject or withdraw and no `rejected` status or `policy.rejected` event; they need a later ADR. A newer proposal for the same tenant supersedes the pending one: the old row becomes `superseded`, a `policy.superseded` audit event is written and the original proposer is notified (in-app notice with ids only).
7. **`auto_send` stays refused** by the loader and by `POST /policies/proposals` (422 "Auto-send is not available yet") until M5.3 (dispatcher) is merged. The second-admin path is built and tested now with the other risky changes.
8. **Audit.** Every proposal, approval and supersede writes `audit_events` (`policy.proposed`, `policy.approved`, `policy.superseded`) with ids, the two user ids, old and new version, and the `risky` flag. No customer data is involved.
9. **Files as data.** `policies/default.yaml` stays the seed for version 1 and changes by PR. Tenant changes after that are rows (as in ADR-0025), each carrying its parent version.

## Options considered
- **Store the proposal inside `policies` as an inactive row.** One less table, but the unique "one active" index and "append-only" rule then need exceptions and there is no place for `proposed_by` / `decided_by`. Lost.
- **Let one admin apply risky changes with a typed confirmation.** Breaks the spec and CLAUDE.md UI rules. Lost.
- **Separate proposals table (chosen).** Small and keeps `policies` append-only.

## Consequences
- One new table and one migration. No new service, store or dependency. Isolation test in `tests/isolation/` for `policy_proposals`; unit tests for the risky-change comparison and for "same admin cannot approve".
- Size: about 350 lines in two PRs (read + propose, then approve + screen wiring, which is M5.5).
- Watch: a tenant with only one admin cannot make risky changes. That is the intended safe behaviour; Settings shows "Needs a second admin".
- Retention note (ADR-0010): spam is purged after 30 days, while `retention_days` allows 7 to 90. A tenant that sets 7 shortens raw mail below the spam window. This is intended: the shorter value wins, and the Settings confirmation says so.
- PII: none. Topic names, numbers and user ids only.
