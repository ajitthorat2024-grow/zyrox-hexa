# ADR-0005: REST ingest key and where raw mail is stored
Status: accepted
Date: 2026-12-04

Context: M3 PR 3 brings the first mail in: `POST /api/v1/messages` (Developer Guide 9.1, sequence
diagram 08, "path B"). That endpoint has no signed-in person, so it needs a way to know which tenant
and mailbox a call belongs to. ADR-0004 has no place for a key. The same PR also fixes where raw mail
lives in S3.

## Decision

**API key per REST channel account.**

- `channel_accounts.api_key_hash text` (migration 0006), unique where not null. Only a keyed hash
  (HMAC-SHA256 with `APP_SECRET_KEY`) of the key is stored. Keys are 256 bits of randomness (`zyx_`
  plus 43 URL-safe characters), so a fast hash is enough: there is nothing to guess and no password to
  stretch, and the secret means a stolen copy of the database cannot be used to check guesses.
  Changing `APP_SECRET_KEY` invalidates every key.
- The key is shown once, when the account is created, and is never logged. Losing it means creating
  a new key (rotate = replace the hash).
- The caller sends `Authorization: Bearer <key>`. Finding the tenant from the key is the one lookup
  that has no tenant yet, so it is a `SECURITY DEFINER` function, `ingest_auth(key_hash)`, owned by
  the migration role like `auth_find_user` and `jobs_claim`. It returns only the account id, tenant,
  type and status. After that, everything runs in `tenant_session(account.tenant_id)`.
- A wrong or missing key is 401. A key for a paused or errored account is 403. The answer never says
  which part was wrong.

**Request shapes.** `Content-Type: application/json` with `external_id`, `from`, `subject`,
`body_text` (the server builds a plain RFC 822 message from them, so everything after ingestion sees
one format), or `Content-Type: message/rfc822` with the raw message. The idempotency key is
`external_id` (JSON) or the `Idempotency-Key` header (raw; if absent, the SHA-256 of the bytes).
Replaying a call returns the same `message_id` with `status: "duplicate"` and changes nothing. The
reply is 202 `{message_id, status}`. The size limit is 25 MB (Developer Guide 9.6); a larger body is
rejected with 413 while it is being read and is never stored.

**Raw mail in S3.** `raw/{tenant_id}/{yyyy}/{mm}/{sha256}.eml`. The name comes from the content, so
writing the same message twice is a harmless overwrite. One bucket (`S3_BUCKET`, default
`zyrox-local`), with the tenant id in every key. The prefix `raw/` is what the lifecycle and
retention rules in PR 9 act on. No email text ever goes into Postgres, a log line or an audit row.

**Ingestion order (Developer Guide 9.2, "save, then acknowledge").** Check, then write the raw file to
S3, then in one short transaction insert the message and queue its `preprocess` job, then answer.
A crash after the S3 write leaves one orphan file and no row; the retry writes the same object and
succeeds. Replays are stopped by `unique (channel_account_id, external_id)`; if a replay arrives with
different content it is still treated as the same message and ignored (the first copy wins).

**G1 checks.** Too large: rejected, nothing stored. Unreadable, or no usable `From`: stored, marked
`quarantined`, no job queued, and one `audit_events` row (`ingest.quarantined`, gate G1). Mild MIME
defects are not a reason to quarantine (real mail has them); only mail we cannot read at all is.

## Consequences

- The isolation harness's PUBLIC list gains `POST /api/v1/messages`: it needs no session by design
  and is protected by the key instead.
- There is no command that prints a key. Creating a REST mailbox and showing its key once belongs to
  the Connectors screen (M8), where the key is returned in the response. Until then tests and a
  Python shell use `zyrox.connectors.rest.create_account`. (A script that prints a fresh credential
  is flagged by CodeQL as clear-text logging, and hiding it in a file would only move the alert.)
- Not in this PR: per-key rate limits (M9), a streaming parser for huge bodies, and signed
  webhook providers (SES, SendGrid, Mailgun: M8).
