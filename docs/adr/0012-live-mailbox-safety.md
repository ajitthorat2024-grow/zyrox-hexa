# ADR-0012: Safety while a real mailbox is the test mailbox

Status: accepted. Date: 2026-12-10.

Context: from M4 on, the owner's real Gmail is the test mailbox. Real mail must not be altered,
answered, copied into git or written to logs.

## Decision

- **Draft-only by default.** `channel_accounts.send_mode` (`draft_only` | `live`, migration 0010)
  defaults to `draft_only` for every mailbox, existing and new, including the Gmail one. Nothing in
  the product can set `live` yet: that needs an audited admin action in M5, and then a second
  admin, per the build plan.
- **One send gate.** `zyrox.effects.dispatch` is the only way out. It reads the mailbox's mode and
  calls the sender only if `live`; otherwise it records a `send.blocked` audit event (ids only) and
  raises `SendBlocked`. An unknown mailbox, or one belonging to another tenant, counts as
  draft-only. Tests prove the sender function is never called, and a static test fails the build if
  code outside `effects/` uses an SMTP or Gmail send call, so a future path cannot skip the gate.
- **The Gmail connector only reads.** Scope is `gmail.readonly` (was `gmail.modify`), so Google
  itself refuses labelling, marking read, moving, trashing, drafting and sending. A test runs a full
  sync (first check, history, 404 recovery, watch) against the fake Google and asserts every call is
  a GET except the token exchange and `watch`. IMAP already opens folders read-only (ADR-0008).
  **A mailbox connected earlier with `gmail.modify` keeps working (the code never uses the extra
  right) but should be reconnected to drop it.**
- **Redact PII toggle.** A switch in the top bar masks emails, cards (last 4 kept), phone and
  account numbers (last 2 kept) in the Inbox and Spam screens. Browser-only, off by default; the
  API still returns the real values. Order numbers, dates and prices are left alone.
- **Real mail stays out of git, fixtures and logs.** `.gitignore` blocks `*.eml`, `*.mbox` and the
  like except the fake fixtures. Tests fail if a mail file is tracked elsewhere, or if any fixture
  contains an address outside reserved example domains. A sync test captures all log output and
  asserts no subject, sender or body appears. Mail lives only in the database and S3 (local compose
  volumes), never in files in the repo. Rule added to `CLAUDE.md`.

## Not covered

- Mail shown on screen is real until Redact PII is on; screenshots and shared screens are the
  user's responsibility.
- The local S3 and Postgres volumes hold real mail while testing. Retention (ADR-0010) deletes it
  after 90 days; `docker compose down -v` removes it at once.
