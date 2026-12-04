# ADR-0004: Tables for email in (connectors, messages, queue, spam)
Status: accepted
Date: 2026-12-04

Context: M3 stores the mail that connectors bring in and the work that follows. The Developer Guide
(9.1 to 9.5, chapter 10) and `docs/04-data-model.md` describe these tables in prose and sketches.
This ADR fixes the columns and the few choices the sketches leave open. The rules in 04 apply to
every table: `tenant_id`, Row-Level Security with `tenant_isolation`, `created_at` and `updated_at`.

## Decision

- `channel_accounts` (id, tenant_id, type `gmail|smtp_imap|ses|rest`, address, display_name,
  secret_ref, status `pending|connected|error|paused`, last_error, created_at, updated_at). Unique on
  `(tenant_id, type, lower(address))`. `secret_ref` is a path in the secrets store, never a token.
- `sync_cursors` (channel_account_id primary key, tenant_id, cursor_value, watch_expires_at,
  updated_at). One bookmark per account: a Gmail `historyId` or an IMAP `UIDVALIDITY:UIDNEXT`.
- `inbound_messages` (id, tenant_id, channel_account_id, external_id, rfc822_message_id, from_addr,
  from_name, subject, received_at, raw_ref, sha256, size_bytes, text_ref, language, thread_key,
  has_attachments, auth_results jsonb, state `new|preprocessed|spam|quarantined|ready`, trace_id,
  created_at, updated_at). Unique on `(channel_account_id, external_id)`: this is what makes a replay
  harmless. **No body text in Postgres.** The raw file and the cleaned text are in S3 (`raw_ref`,
  `text_ref`); the API reads the text from S3 when one message is opened. This follows rule 4 in 04
  and keeps email text out of backups of the database and out of any query log.
- `jobs` (id bigint identity, tenant_id, kind, payload jsonb, dedupe_key, status
  `pending|running|done|dead`, priority, attempts, max_attempts default 5, run_after, locked_at,
  last_error, created_at, finished_at). `payload` holds ids only, never email text. A partial unique
  index on `(kind, dedupe_key)` for `pending` and `running` jobs makes enqueueing twice a no-op.
  `last_error` holds an error class and a short message, never message content.
- `spam_verdicts` as in 04, plus `verdict` (`spam|automated|suspect`). A row exists only for mail
  that was not CLEAN, one per message (unique on `inbound_message_id`), so releasing a message cannot
  be undone by running the filter again. Reasons are the six in 04.
- `sender_blocklist` as in 04. The allowlist (filter F4, "VIP, never spam") is **not** built in M3:
  the build plan only asks for block-sender. It gets its own table when a screen needs it.

### Cross-tenant work for the worker

The worker must find the next job without knowing the tenant, and RLS would hide every row. As with
sign-in in ADR-0003, two `SECURITY DEFINER` functions owned by the migration role are the only way
across tenants, and only the app role may run them:

- `jobs_claim(kind, limit)` claims pending jobs with `FOR UPDATE SKIP LOCKED` and returns them.
- `jobs_reap(timeout)` puts `running` jobs whose `locked_at` is older than the timeout back to
  `pending` (or `dead` once `max_attempts` is reached).

Everything after the claim, including the handler's reads and writes, runs inside
`tenant_session(job.tenant_id)`, so RLS applies to the handler as to any request.

## Consequences

- A migration (0004) creates the tables, indexes, RLS policies and both functions, and reverses
  cleanly (`make migrate-roundtrip`).
- Isolation tests cover every new table; a new test proves the app role cannot read another tenant's
  jobs even through `jobs_claim`'s result (the handler runs under the claimed job's own tenant).
- Retention (90 days, product decision 2026-12-04) deletes `inbound_messages` rows and the S3 objects
  they point to; `jobs` rows are deleted 30 days after they finish; `audit_events` keep their own
  longer retention.
- Spam is kept **30 days** (decided 2026-12-04), other raw mail 90. `spam_verdicts.released_at`
  tells the retention job which rule applies: released spam is ordinary mail from the release date.
- `customer_links`, `classifications`, `attachments` and the effect tables are not here. They belong
  to M4 and M5 and get their own ADR.

## Addendum 2026-12-04 (M3 PR 2, job queue)

- The de-duplication index is on `(tenant_id, kind, dedupe_key)`, not `(kind, dedupe_key)`
  (migration 0005). Without `tenant_id`, one tenant's job could silently block another's.
- Queue API (`zyrox.queue`): `enqueue` runs in the caller's tenant session, so the job and the data
  it belongs to commit together. `process` runs the handler and marks the job `done` in one
  transaction. A failing handler's work rolls back and the job is retried with back-off (30 s
  doubling, capped at one hour, plus or minus 20 %). `last_error` stores the exception class name
  only, because a message could contain email text.
- A run may only finish or fail a job it still owns: the update checks `status = 'running'` and the
  attempt number, so a slow worker whose job was reaped and given to another cannot overwrite it.
