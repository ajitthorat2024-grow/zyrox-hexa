# ADR-0033: User invites (link, no email)

Status: Accepted — recommended option, pre-approved by Ajit 2026-12-21; revisit on review. Date: 2026-12-21. Builds on `docs/03-api-contract.md` (`POST /users/invite`), decisions-log ("no email invite in V1, link shown to admin"), CLAUDE.md rules 5 and 8.

## Context
An admin must be able to add a person, change a role and remove a person. There is no email invite in V1, so the admin gets a one-time link to hand over. The link needs a stored credential, which is a design change (two columns on `users`).

## Decision
1. **Columns.** `users.invite_token_hash text` and `users.invite_expires_at timestamptz`, both nullable, plus a unique index on the hash where it is not null (migration 0025). No new table; RLS on `users` already applies.
2. **Token.** `secrets.token_urlsafe(32)`. Only its sha256 is stored (`tokens.hash_token`). The raw token is shown once in the invite response and appears in no table, log or audit row. Response is `Cache-Control: no-store`.
3. **Lifetime and use.** 7 days, single use (cleared when accepted).
4. **Not usable yet.** Redeeming the link (`POST /auth/invite/accept` and the `/accept-invite` page) is PR 3b. Until then the link is minted but cannot be used.
5. **Remove is soft.** Status `disabled`, invite columns cleared, sessions revoked. Inviting the same email again in the same tenant re-uses the row.
6. **Duplicates.** An email already used anywhere (same tenant, another tenant, any case) gives the same generic 409 `email_taken`, so nothing leaks across tenants.
7. **Guards.** The last active admin cannot be demoted or removed (409 `last_admin`, rows locked `for update`). An admin cannot change or remove themselves (409 `cannot_change_self`).
8. **Permission.** New `team:manage`, admin only. `team:read` is unchanged.
9. **Audit.** `users.invite`, `users.role_change`, `users.remove`, one row per real change in the same transaction; roles only, never name, email or token.

## Options considered
- **Send an email invite.** Needs a send path and an outbox kind. Lost: not in V1.
- **Store the raw token.** Simpler. Lost: a database leak would hand out working links.
- **Hard delete on remove.** Lost: audit rows and foreign keys point at the user.

## Consequences
- One migration, one permission, three routes, a modal on the Users page.
- Open question for Ajit: an admin role can be granted directly by invite (audited). Say so if a second admin's approval is wanted.
