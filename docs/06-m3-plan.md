# 06 M3 plan: email in

Status: approved 2026-12-04 (spam kept 30 days decided). Source: `docs/05-build-plan.md` (M3), Developer Guide 9.1 to
9.6, `reference/email-connector-architecture/`, `docs/04-data-model.md`, `docs/03-api-contract.md`.

## Goal

An email reaches the platform, is stored safely once, is cleaned, is checked for spam, and shows up
in Inbox (S3 list) or Spam (S5), on the real API instead of mock data.

**Done when** (from the build plan, with the checks made concrete):

1. An email sent to the test Gmail shows in Inbox within 60 seconds.
2. A spam test mail lands in Spam, and no AI step ever runs on it.
3. Release puts a spam item back in Inbox; block-sender writes `sender_blocklist` and the next mail
   from that sender is stopped.
4. Replaying the same message (same Gmail history, same REST call, same IMAP UID) creates exactly
   one `inbound_messages` row and one S3 object.
5. Killing the worker mid-ingest loses nothing: after restart every message is stored once.
6. `make up migrate` then the new tests pass in CI (`stack` job), with `REQUIRE_DB=1`.

## What is not in M3

Attachment extraction and virus scanning (M4, so attachments are stored but shown as `scan: pending`),
the classifier, customer lookup and replies (M4, M5), Rspamd and the ML spam score (F2 and F5 stay
off: F2 needs our own mail server, F5 needs about 1,000 labelled examples), SES and the webhook
connector (M8). The `topic` and `status` on Inbox rows are empty or `with_person` until M4.

## Order of work: small PRs, each on its own branch from `main`

Always open PRs with base `main` (see the workflow notes: the stacked-PR trap cost M1 a round).

| PR | Contents | Proof |
| --- | --- | --- |
| 1 | ADR-0004 (tables) and migration 0004: `channel_accounts`, `sync_cursors`, `inbound_messages`, `jobs`, `spam_verdicts`, `sender_blocklist`; RLS on each; isolation tests | `make migrate-roundtrip`; tenant A cannot read tenant B |
| 2 | Job queue in `zyrox.queue`: enqueue in the caller's transaction, claim with `FOR UPDATE SKIP LOCKED`, retry with back-off and jitter, `dead` after 5, reaper for stuck `running` jobs; worker loop runs it | Two workers never take one job; a crashed handler is retried; a handler run twice has the same result |
| 3 | Storage wrapper (`boto3` with `endpoint_url`, ADR-0002), ingestion (G1 checks, SHA-256, raw key, store then insert message and job in one transaction, `ON CONFLICT DO NOTHING`), and the REST connector `POST /api/v1/messages` | Replay test; oversize and broken MIME go to quarantine; this is the first path that works with no Google account |
| 4 | Preprocessing: MIME parse, HTML to text, quote and signature stripping, language, thread key, `Authentication-Results`; fixtures in `tests/fixtures/emails/` | One fixture per case in Developer Guide 9.4 (Outlook reply, Gmail reply, forward chain, HTML only, Hindi, image only) |
| 5 | Spam filter F1, F3, F4 writing `spam_verdicts`; verdict table (SPAM, AUTOMATED, SUSPECT, CLEAN); `GET /spam`, `/spam/stats`, `POST /spam/{id}/release` (409 for virus), `/block-sender`; release re-queues | Spam never enqueues a `classify` job; release re-queues exactly once |
| 6 | `GET /messages`, `/messages/topic-counts`, `/messages/{id}`; dashboard S3 list and S5 move from mocks to the real API; Playwright against the real API | Seeded mail appears in the real screens |
| 7 | IMAP connector (`UIDVALIDITY:UIDNEXT` bookmark) with a local IMAP test server in compose | Bookmark moves only after commit; UIDVALIDITY change triggers a safe resync |
| 8 | Gmail connector: OAuth, Pub/Sub push webhook, `history.list` sync, 404 recovery, watch renewal, quota limiter | Tested against a fake Google API; live test needs your Google client (below) |
| 9 | Retention job: delete raw mail and rows older than `tenant_settings.retention_days` (default 90), and spam older than 30 days; plus the S3 lifecycle rule in `infra/` | A 91-day-old message and a 31-day-old spam message are gone from S3 and Postgres; audit events stay |

PRs 1 to 6 give the whole inbox working end to end through the REST connector. PRs 7 and 8 add the
real mail sources on top of an already-tested pipeline, which keeps the risky Google work last.

## Rules carried over from the Developer Guide (checked in review)

- **Save, then acknowledge.** Raw mail to S3 first, then message and job in one short transaction,
  then (and only then) move the bookmark or answer the webhook.
- Never call S3 or any outside API inside a database transaction.
- The Gmail webhook verifies the token, records the event and returns 204. A worker does the sync.
- One sync per mailbox at a time (`FOR UPDATE SKIP LOCKED` on the account row).
- Every handler is idempotent. The raw key is derived from the SHA-256, so writing it twice is safe.
- No email text, tokens or secrets in logs, `audit_events.detail` or error messages. Tokens live in
  the secrets store; `channel_accounts.secret_ref` holds a path only.
- Every table has `tenant_id` and RLS. New tests join `tests/isolation`.
- Every decision and human action (release, block) writes an `audit_events` row.

## Things only you can unblock

1. **Google client for Gmail** (PR 8 live test). Follow `docs/07-google-cloud-setup.md`. Until then
   the Gmail connector is tested against a fake. Google sign-in stays off as already decided.
2. **A way for Google to reach your laptop.** Pub/Sub push needs a public HTTPS address; `localhost`
   does not work. For local development the Gmail connector also polls `history.list` every 30 s, so
   the 60-second target holds without a tunnel. Push is proven on staging in M9.
3. **Decided 2026-12-04: spam is kept 30 days**, other raw mail 90. The retention job (PR 9) deletes
   spam raw mail and rows after 30 days unless a person released it, in which case the 90-day rule
   applies from release.

## Risks

- `talon` (quote stripping) is old and may not install on Python 3.12. Check in PR 4. Fallback is our
  own rules for the common reply markers, with fixtures for each.
- SeaweedFS lifecycle expiry is stored but was not proven to delete (ADR-0002). PR 9 therefore
  deletes from our own job and treats the S3 rule as a second layer.
- The native PostgreSQL on this machine uses port 5432, so the compose database runs on 5433
  (`POSTGRES_PORT=5433`). Tests use `DATABASE_URL`; point both URLs at 5433 to test against compose.
- IMAP test server: GreenMail 2.1.8, pinned by digest in `docker-compose.yml` (ADR-0008). Proved
  before use: login, APPEND, UIDVALIDITY changes for a new folder, wrong passwords refused. Known
  quirks: it under-reports `RFC822.SIZE`, and DELETE of a folder another client opened drops the
  session; the tests work around both.

## Starting point for the next session

"Read CLAUDE.md, then docs/06-m3-plan.md. Do PR 1."
