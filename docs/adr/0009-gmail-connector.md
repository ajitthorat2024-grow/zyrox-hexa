# ADR-0009: Gmail connector (M3 PR 8)

Status: accepted. Date: 2026-12-09.

## Decision

- **Connect (admin only, `connectors:manage`).** `GET /api/v1/connectors/google/start` sends the
  admin to Google with scopes `openid email gmail.modify`, `access_type=offline`,
  `prompt=consent` (both are needed or Google sends no refresh token the second time) and PKCE.
  `GET /api/v1/connectors/google/callback` checks state, the ID token (signature, audience, nonce,
  verified email), that `gmail.modify` was granted and that a refresh token arrived, then creates
  the `gmail` mailbox (or refreshes a reconnected one: one row per address) and queues the first
  sync and watch. It writes `connector.gmail.connect` to `audit_events`. Sign-in tokens are never
  reused. The Connectors screen button is M8; until then the start URL is opened by hand.
- **Tokens by reference.** The refresh token is kept by `zyrox.common.secrets` and the database
  holds only `channel_accounts.secret_ref` (`file:gmail-...`). The `file:` store is a local stand-in
  (git-ignored `.secrets/store`), refused outside `ENVIRONMENT=local`; a cloud secrets manager gets
  its own prefix at deployment. Access tokens are fetched fresh per check and never stored.
- **Bookmark = `historyId`** in `sync_cursors`. First check, or after the bookmark expires (404
  from `history.list`): read `newer_than:2d in:inbox`, and set the bookmark to the `historyId` read
  *before* listing, so mail arriving meanwhile is read next time, not missed. Otherwise follow
  `history.list` (`messageAdded`, INBOX) page by page. A page token needs the same start id, so
  paging keeps it fixed while the saved bookmark advances after each stored page.
- **Save, then move the bookmark.** Messages go through ingestion (ADR-0005) keyed by Gmail's
  message id; the bookmark moves only after the page is stored. Known messages are not fetched
  again (a fetch costs 60 units), and a deleted message is skipped.
- **Push is a hint, polling is the truth.** `POST /hooks/gmail/pubsub` verifies Google's ID token
  (signature, issuer, audience = our endpoint, email = our push service account, verified), finds
  the mailbox by address through `account_for_address()` (SECURITY DEFINER, ids only), queues one
  `gmail_sync` job (a waiting job absorbs repeats) and answers 204. It never calls Gmail. A bad
  token is 401; an unknown mailbox or unreadable note is still 204, or Pub/Sub would resend it for
  days. Every connected mailbox is also polled once a minute, so a lost push costs latency only.
  Off (404) until `GMAIL_PUBSUB_AUDIENCE` is set. Added to the isolation harness's public list.
- **Watch renewal.** A scheduler queues `gmail_watch` for mailboxes with no watch or under 48 hours
  left (`watch_accounts_due()`); it calls `users.watch` (INBOX only) and records `watch_expires_at`.
  Without `GMAIL_PUBSUB_TOPIC` nothing is queued: polling only.
- **Quota.** A bucket of 6,000 units a minute per mailbox, refilled continuously, using Google's
  costs (profile 1, history 2, list 5, get 60, watch 100). It never sleeps: when empty the check
  stops (`more=True`) and the next one carries on. The bucket is per process, which is right with
  one worker; with several workers it moves to Valkey (noted for M7/M8 scaling). HTTP 429 and 5xx
  are temporary and retried by the queue with back-off.
- **One sync per mailbox.** The queue's dedupe key (mailbox id) allows one waiting or running
  `gmail_sync` job per mailbox. The plan's `FOR UPDATE SKIP LOCKED` on the account row is not used:
  it would hold a transaction open during Gmail calls, which the plan also forbids. Ingestion is
  idempotent, so even a rare double run (a reaped job) cannot store a copy.
- **Failures.** A refused refresh token (`invalid_grant`), or a missing secret, sets the mailbox to
  `error` with `last_error = ReauthNeeded` and fails the job for good; the mailbox is not polled
  until reconnected. Network, 429 and 5xx failures keep the status and retry. `last_error` holds a
  class name only.
- **Oversize mail** (over 25 MB) is skipped but not silent: a warning log and an
  `ingest.skipped_too_large` audit event (actor `system`, ids and sizes only). IMAP does the same.
- **No Google library.** Five endpoints over `httpx`; tests give it a fake transport
  (`tests/fakes/google.py`), so no test touches Google.

## Not in this PR

The Connectors screen and real connectors list API (M8); labelling and archiving through the Gmail
API (effects, M5, which will need the outbox); domain-wide delegation; and a live run against your
Google client, which needs you: see `docs/07-google-cloud-setup.md`, Part 5.
