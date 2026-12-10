---
name: add-migration
description: Add or change a database table safely (Alembic migration, tenant_id, RLS policy, isolation test, apply-undo-apply check, restart API, worker and dashboard). Use whenever a task needs a new table, column or index.
argument-hint: "[short description, e.g. 'customer_sources table']"
---

# Add a migration: $ARGUMENTS

A new table is a design change. Check that `docs/04-data-model.md` already describes it or an accepted ADR in `docs/adr/` does. If neither, stop and use the `write-adr` skill first.

## Steps
1. Look at the newest file in `migrations/versions/` and copy its style (revision ids, `down_revision`, comments).
2. Create the new revision: `uv run alembic revision -m "<what it adds>"`. Fill in `upgrade()` **and** `downgrade()`.
3. Every business table has:
   - `tenant_id uuid not null` referencing `tenants`,
   - `alter table ... enable row level security` and `force row level security`,
   - the `tenant_isolation` policy on `current_setting('app.tenant_id')`, the same as the existing tables,
   - grants to the app role only for what the code needs,
   - indexes that start with `tenant_id`.
   Money is `numeric` plus a currency column; times are `timestamptz` in UTC.
4. Add the SQLAlchemy model or query code next to its layer in `src/zyrox/<layer>/`.
5. Add an isolation test in `tests/isolation/`: tenant A cannot select, update or delete tenant B's rows.
6. Apply it: `make migrate`. Then prove it undoes cleanly: `make migrate-roundtrip` (runs on a throwaway database). Read both exit codes.
7. **Restart the running services**, or they keep using the old table shape (this caused the stale-API labels bug in PR #37):
   - API (`make api`), worker (`make worker`) and dashboard (`make dash`): stop and start each one that is running. If you did not start them in this session, tell the lead to ask Ajit to restart them.
8. If the API changed, run `make openapi` and commit `openapi.json` and `apps/dashboard/src/api/schema.ts`.
9. Update `docs/04-data-model.md` if the table is new.

Never edit a migration that is already on `main`; add a new one instead.
