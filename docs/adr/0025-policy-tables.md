# ADR-0025: Policy engine tables and versioning

Status: accepted. Ajit accepted it on 2026-12-14. Date: 2026-12-14. Builds on ADR-0003 (tenancy tables), ADR-0023 (customer lookup) and `docs/decisions-log.md` (plan order, 2026-12-13). Plan: `.claude/reports/m5-limited-plan.md`.

## Context
Gate G7 decides, for each classified mail, whether the platform may draft a reply or must send it to a person. The numbers behind that (minimum confidence, refund limit) are business rules that change, and each decision must say which version of the rules it used (CLAUDE.md rules 8 and 9). `docs/04-data-model.md` has no table for policy versions. Scope now: refund status and delivery status, drafts only, nothing is sent.

## Decision
1. **Table `policies`**, row-level security by tenant like the other business tables: `id uuid pk`, `tenant_id`, `version int`, `doc jsonb` (the parsed policy file), `active bool`, `created_by uuid null` (null means seeded from the file), `created_at`. Unique `(tenant_id, version)`; partial unique index on `(tenant_id) where active`. Rows are only inserted: a change is a new version, never an update of `doc`.
2. **Seeding.** First use for a tenant copies `policies/default.yaml` as version 1 (same pattern as `ensure_topics`). In this scope a value changes only by SQL or a seed script. The proposal and second-admin approval flow (`/policies/proposals*`) is a later task and is not built here.
3. **Decision shape.** `PolicyDecision(mode, reason_code, reason_text, policy_version)`. Modes are `draft` and `person` only. The loader rejects `auto_send` in this scope (fail closed).
4. **Fail closed.** A topic with no rule, a missing `min_confidence`, or a missing `max_amount` for a refund topic decides `person`.
5. **Audit.** Every decision writes an `audit_events` row `compose.decided` carrying the policy version, the `trace_id` and ids only.
6. **Demo values (POC only).** Refunds: `max_amount` 25,000 INR, `min_confidence` 0.85. Orders: `min_confidence` 0.85. Ajit set these on 2026-12-14 for the POC demo; they must be revisited before the first real client.

## Options considered
- **Keep the policy only as a file in the repo.** Simple, but a decision could not point at the exact version it used after the file changes, and a later per-tenant change would need a new store anyway. Lost.
- **A column on `tenants`.** No history and updates in place, which breaks "which rules decided this". Lost.
- **Versioned rows (chosen).** Small, append-only, and matches how topics are seeded.

## Consequences
- One new table and one migration (0023, number checked by the coder). No new service, data store or dependency.
- Easier: every decision can be traced to a policy version. Harder: a value change needs a new row until the proposal flow exists.
- Watch: the POC values in point 6 are not client values. An isolation test in `tests/isolation/` covers `policies`.
