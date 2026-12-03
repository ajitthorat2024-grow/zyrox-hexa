# ADR-0003: Tables for tenancy, sign-in and the audit trail
Status: proposed
Date: 2026-12-03

Context: M1 needs the first tables. `docs/04-data-model.md` fixes the rules (tenant_id on every row,
Row-Level Security, UUID keys) and lists `tenant_settings` and `user_sessions`. It does not define
`tenants`, `users` or `audit_events`, and it does not say how a person signs in before the system
knows which tenant they belong to.

Decision:

- `tenants` (id, name, plan). It has no tenant_id. Its RLS policy lets a session see only its own row.
- `users` (id, tenant_id, email, name, role, status, password_hash, google_sub, mfa_secret_enc,
  mfa_enabled, mfa_last_step, failed_logins, locked_until, last_login_at). One email belongs to one
  tenant: a unique index on `lower(email)` across all tenants. A person who works for two clients
  needs two addresses. This keeps sign-in simple and is easy to relax later.
- `user_sessions` (as in 04, plus `mfa_passed`). `refresh_hash` stores the SHA-256 of the random
  session token; the token itself exists only in the cookie. A session created by the password step
  has `mfa_passed = false`, lives 10 minutes, and cannot call anything except `/auth/mfa/verify`.
- `tenant_settings` as in 04.
- `audit_events` (id bigint identity, tenant_id, at, actor_kind, actor_user_id, action, gate, result,
  subject_type, subject_id, trace_id, detail jsonb). Append-only: the app role gets SELECT and
  INSERT only, so an application bug cannot edit or delete history. `detail` never holds email text,
  passwords or tokens.
- Sign-in has to find a user by email before a tenant is set, and RLS would hide every row. A
  `SECURITY DEFINER` function `auth_find_user(email)`, owned by the migration role, returns that one
  row. It is the only way the app role reads across tenants. It returns the user's columns and
  nothing else, and only the app role may run it.
- A failed sign-in for an email that does not exist has no tenant, so it cannot be written to
  `audit_events`. It is counted in Valkey for rate limiting instead (added with the API).
- CSRF tokens are not stored: the token is an HMAC of the session id under the app secret key.
- TOTP secrets are encrypted (Fernet) with a key derived from `APP_SECRET_KEY`. Locally this is an
  environment variable; in AWS it moves to KMS. The settings refuse the default key outside `local`.

Options considered:
- Email plus tenant slug at sign-in: no global unique email, but a worse sign-in screen and not in
  the design.
- Turning RLS off for `users`: simpler, but it removes the protection on the table that matters most.
- A superuser connection for sign-in: rejected, it bypasses RLS everywhere (CLAUDE.md).

Consequences: one email, one tenant. The definer function is a deliberate hole in isolation and has
its own test. Dropping `audit_events` rows is impossible for the app, so retention (365 days)
will need a job that runs as the owner role.

Addendum (2026-12-03, migration 0002): `user_sessions.remember` records "keep me signed in", so the
choice made at the password step is still known when the authenticator code is accepted. The
session cookie is `<tenant id>.<random token>`: the tenant id only says where to look, so session
lookup needs no second cross-tenant function. After a code is accepted the session is replaced by
a new one (a fixed pre-login cookie is useless), and a used code cannot be used again.
Password reset: M1 records the request in `audit_events` and answers 202. Sending the email waits
for the email sender (M5), so there is no reset token table yet.

Addendum (2026-12-04, migration 0003): `auth_find_user` also returns `google_sub`, so a Google
sign-in can check that the address belongs to the Google account it was first linked to. Google
only proves identity: the person must already have a user here, and the authenticator rules apply
as for a password. Admins cannot get a session without an enrolled authenticator app; enrollment
runs on the unfinished session (`/auth/mfa/enroll/start` then `/confirm`), and a secret that was
never confirmed is not usable at the code step. `tenant_settings.retention_days` now defaults to 90.
