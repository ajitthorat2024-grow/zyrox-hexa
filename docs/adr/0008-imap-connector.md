# ADR-0008: IMAP connector (M3 PR 7)

Status: accepted. Date: 2026-12-09.

## Decision

- **Read-only polling.** A scheduler in the worker queues one `imap_sync` job per mailbox every
  minute (a job already waiting is not doubled). The job opens the folder with `EXAMINE` and reads
  bodies with `BODY.PEEK[]`, so nothing is marked as read, moved or deleted. No IDLE yet.
- **Bookmark `UIDVALIDITY:NEXT_UID`** in `sync_cursors`. It moves one message at a time, only after
  that message is stored through ingestion (ADR-0005). A crash or error leaves it behind the unsaved
  mail; `external_id` is `UIDVALIDITY:UID`, so fetching again cannot create a second copy.
- **UIDVALIDITY changed (or first check):** the bookmark is void. The check restarts from mail
  received in the last `initial_days` (default 7, at most 90) and skips any message whose raw bytes
  this mailbox already holds, so a renumbered folder produces no duplicates.
- **Limits.** 50 messages per fetch and up to 20 fetches per job; a message over 25 MB is not
  downloaded (the server reports its size first) and the bookmark passes it.
- **Settings and secrets.** Migration 0007 adds `channel_accounts.config` (host, port, user name,
  folder, tls: not secret). The password is never stored: `secret_ref` is a path, resolved by
  `zyrox.common.secrets` (`env:NAME` for local development; a cloud store later).
- **TLS.** `ssl` (default, port 993) or `starttls`. Unencrypted `none` is refused unless
  `ENVIRONMENT=local`, and exists only for the local test server.
- **Failures.** A wrong password, a missing folder or settings, or an unresolvable secret set the
  mailbox to `error` (class name only in `last_error`) and fail the job for good; the mailbox is not
  checked again until a person fixes it (M8), so a bad password does not lock the account. A network
  problem keeps the status and retries with the queue's back-off.
- **Scheduling across tenants** uses `sync_accounts_due(type)`, a SECURITY DEFINER function (like
  `jobs_claim`) that returns ids of `pending` or `connected` mailboxes and nothing else.
- **Test server:** GreenMail 2.1.8, pinned by digest, as `imap` in docker-compose (plain IMAP on
  127.0.0.1:3143, fake mailbox `imap-test`). Proved before use; two quirks are worked around in the
  tests (it under-reports `RFC822.SIZE`; DELETE of a folder another client opened drops the session).

## Not in this PR

A screen or API to add a mailbox (M8; `connectors.imap.create_account` is the function it will
call), SMTP sending (M5, through the outbox), IDLE, and OAuth for IMAP providers.
