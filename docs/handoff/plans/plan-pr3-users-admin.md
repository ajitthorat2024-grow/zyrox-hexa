# PR 3 plan: feat/real-users-admin (invite, change role, remove)

## Goal
An admin can invite a person (gets a one-time link, no email), change a role, and remove a person, with every change audited and the last admin protected.

## Spec
- `docs/03-api-contract.md` line 132 (POST invite, PATCH, DELETE: admin only); `docs/01-product-spec.md` line 74 (team and roles).
- `remaining-work-plan.md` row 3; decisions-log: "no email invite in V1, link shown to admin".
- Patterns: `src/zyrox/settings/service.py` (audit in same txn, no PII in detail), `apps/api/settings_routes.py` (Manager dep + `require_csrf`), `apps/api/team_routes.py`.
- Existing facts: `users` has `status in (invited, active, disabled)`, `password_hash`, global unique `lower(email)`; `load_identity` already requires `status='active'`, so a disabled person loses access at once; list hides `disabled`. `audit_events` is append-only, RLS on. No accept-invite endpoint exists yet.

## Design check
- No new table, service or store. A migration IS needed: two nullable columns on `users` (`invite_token_hash text`, `invite_expires_at timestamptz`). RLS already covers `users`. Short ADR-0033 recommended (stored credential, hashed, 7 days, single use); Ajit pre-approved the recommended options, so write it and note it in decisions-log, no stop.
- New permission `team:manage` (admin only) in `src/zyrox/auth/permissions.py`. `team:read` stays for GET.
- Redeeming the link (set password, then normal login + MFA enrol) needs a public endpoint and a page that do not exist. **Recommend splitting**: this PR (3a) = admin endpoints, token minted and stored; 3b = `POST /auth/invite/accept` (via a security-definer lookup like `auth_find_user`, since no tenant is known) + `/accept-invite` page. Until 3b, the link is minted but not usable; say so in the PR text. If Ajit wants it usable now, 3b must land before demo.

## Interfaces
Migration `0025_user_invites.py`: `alter table users add column invite_token_hash text, add column invite_expires_at timestamptz; create unique index users_invite_token_key on users (invite_token_hash) where invite_token_hash is not null`. Downgrade drops them. Do not touch `auth_find_user`.

`src/zyrox/team/admin.py` (export from `zyrox.team`):
- `invite(session, tenant_id, actor_id, name, email, role, trace_id) -> Invited(user: UserRow, token: str, expires_at: datetime)`
- `change_role(session, tenant_id, actor_id, user_id, role, trace_id) -> UserRow`
- `remove(session, tenant_id, actor_id, user_id, trace_id) -> None`
- Errors reuse `AuthError(status, code, message)`: `not_found` 404, `email_taken` 409, `last_admin` 409, `cannot_change_self` 409, `invalid_role` 422.
- Token: `secrets.token_urlsafe(32)`; store `tokens.hash_token(token)` only; expiry now()+7 days (UTC).
- Last-admin guard: `select id from users where role='admin' and status='active' for update` in the same txn; if target is an active admin and no other active admin remains after demote/remove, raise `last_admin`. Self demote/remove is blocked outright (`cannot_change_self`), matching the UI which already hides it.
- Remove = soft: `status='disabled'`, clear invite columns, `update user_sessions set revoked_at=now() where user_id=:u and revoked_at is null`.
- Re-inviting a `disabled` email in the same tenant re-uses the row (status `invited`, new role/name/token). An active/invited email, or an email in another tenant, returns the same generic 409 `email_taken` (no tenant leak).
- Audit, one row per change, same session: `users.invite`, `users.role_change`, `users.remove`; `actor_kind='user'`, `actor_user_id`, `subject_type='user'`, `subject_id=<uuid>`, `trace_id=uuid4().hex`, detail only `{"role": r}` / `{"old_role","new_role"}` / `{}`. Never name, email, token. No-op PATCH (same role) writes nothing, returns 200.

API (`apps/api/team_routes.py`, delete the 3 stubs and the comment in `stubs.py`; all `dependencies=[Depends(require_csrf)]`, `Manager = require_permission("team:manage")`):
- `POST /api/v1/users/invite` body `InviteRequest{name,email,role}` -> 201 `InviteResult{user: User, invite_link: str, expires_at: datetime}`; link = `{public_base_url}/accept-invite?token=<token>`. Validate name 1-100 chars, email shape, role from existing `Role` literal. operation_id `post_users_invite`.
- `PATCH /api/v1/users/{id}` body `UserPatch{role}` -> 200 `User`. `patch_users_id`.
- `DELETE /api/v1/users/{id}` -> 204. `delete_users_id`.
- `GET /users` response unchanged (invited people appear, role shown). Response for the link has `Cache-Control: no-store`.
- Add `InviteResult` to `schemas.py`; run `make openapi`.

Dashboard:
- `Invite` modal (settings/page.tsx ~318): after success show the link once in a read-only field with a "Copy link" button, text "Share this link with them. It works once and expires in 7 days. We did not send an email." and a Done button (no auto-close). Button label "Create invite link" (not "Send invite"); remove toast "Invite sent to {email}" (puts email in a toast, and is untrue).
- Map new problem codes to friendly messages: `last_admin` "There must always be one admin.", `email_taken` "That address cannot be invited.".
- `mocks/handlers.ts` ~846: invite returns `InviteResult` with a fake `https://app.example.test/accept-invite?token=mock`; patch/delete mimic `last_admin`.

## Acceptance tests
Backend (`tests/unit/test_team_users_contract.py` extend; `tests/integration/test_team_admin.py`):
1. Admin invite returns 201 with `invite_link` and `expires_at` about 7 days ahead; user is listed with the role and status `invited`.
2. Supervisor, agent, reviewer, ml_lead get 403 on all three; anonymous 401; missing CSRF 403.
3. Only `token_hash` stored: DB holds sha256 of the token, the raw token appears in no table and no log record (caplog).
4. Invite with an existing email (same tenant, other tenant, different case) gives the same 409 `email_taken`.
5. Invite with a role outside the enum gives 422.
6. Re-invite of a disabled person re-activates the row as `invited` with a fresh token; the old token hash no longer matches.
7. PATCH changes role; PATCH with same role writes no audit row; unknown or other-tenant id gives 404.
8. Demoting or removing the only active admin gives 409 `last_admin`; with two admins it succeeds; two concurrent demotions of two admins never leave zero admins (row lock).
9. Admin cannot PATCH or DELETE self (409 `cannot_change_self`).
10. DELETE sets `disabled`, hides the person from `GET /users`, revokes their sessions, and their cookie then fails `load_identity` (401).
11. Each successful change writes exactly one `audit_events` row with actor, trace_id, action, subject_id, in the same txn (rolled-back change leaves no row); detail has no name or email string.
12. Logs for all three calls contain no email address or name (caplog).
Isolation (`tests/isolation/test_users_admin_isolation.py`): admin of tenant A cannot PATCH or DELETE a tenant B user (404, B row unchanged); invite in A with the email of a B user gives 409 without revealing B; audit rows carry the right `tenant_id`; the new columns are not readable across tenants under RLS.
Migration: upgrade/downgrade round-trip test; unique index rejects duplicate token hashes.
Playwright (`apps/dashboard/e2e/settings-real.spec.ts`, real mode): admin invites, sees the link once with Copy, closes, link not shown again; changes a role through the confirm dialog; removes a person; trying to demote the only admin shows the friendly message; non-admin sees no Invite/Remove controls. Mock-mode spec updated for the new button text.

## Steps
1. Migration 0025 + ADR-0033 + `team:manage` permission (~50 lines).
2. `team/admin.py` service with audit and guards (~110 lines).
3. Routes + `InviteResult` schema; remove stubs; `make openapi` (~60 lines, schema.ts regenerated, not counted).
4. Dashboard modal, error messages, MSW mock (~60 lines).
5. decisions-log entry; tests alongside each step. Total source about 280 lines plus tests.

## Risks and open questions (recommended default)
1. Link has no landing page until 3b. Default: split as 3a/3b, state in PR text.
2. Token lifetime. Default: 7 days.
3. Remove = soft disable (keeps audit FKs, frees nothing for email reuse except the re-invite path). Default: soft.
4. Invite for an existing email in another tenant: default generic 409 (no leak); consequence: one person cannot sit in two tenants (global email unique key already forces this).
5. Re-sending a link: default = invite the same email again after Remove, or add `POST /users/{id}/reinvite` later; out of scope.
6. Admin role can be granted by invite directly. Default: allowed (admin-only action, audited). Product spec asks for second-admin approval only for thresholds and auto-send; if Ajit wants it for admin grants, that is a business rule: **STOP: Ajit must answer** only if he wants it changed; no default change made.
7. Audit `trace_id` is a fresh uuid per change (same as settings), not the request trace; the request trace id is not exposed to services yet.
