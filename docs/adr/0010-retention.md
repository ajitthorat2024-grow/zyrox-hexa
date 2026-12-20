# ADR-0010: Retention purge (M3 PR 9)

Status: accepted. Date: 2026-12-09.

Extended by ADR-0029, ADR-0031 and the 2026-12-20 decisions-log rows (clamp above 90 days, retired KB documents, conversations).

## Decision

- **Rules.** Raw mail, its `text/` document and its `inbound_messages` row are deleted after
  `tenant_settings.retention_days` (default 90, counted from `received_at`). Spam is deleted after
  30 days (or the tenant's shorter setting). Spam a person released follows the normal rule
  counted from `released_at` (ADR-0004). Deleting a message cascades to its `spam_verdicts` row.
  **Audit events are never deleted.**
- **Our job does the deleting.** SeaweedFS lifecycle expiry is stored but unproven (ADR-0002), and
  S3 lifecycle cannot know per-tenant settings or the spam rule. `infra/s3-lifecycle.json` is only a
  backstop: `raw/` and `text/` expire at 100 days, just past the 90-day rule, plus aborting stale
  multipart uploads. Apply it with
  `aws s3api put-bucket-lifecycle-configuration --bucket <bucket> --lifecycle-configuration file://infra/s3-lifecycle.json`
  (Terraform in M9). If a tenant may ever set more than 100 days, raise the backstop first.
- **Schedule.** The worker calls `schedule_purges` every minute; after 02:00 UTC it queues one
  `retention_purge` job per tenant per day (dedupe key = the date; a job already run today is not
  queued again). Tenants are listed by the SECURITY DEFINER function `retention_tenants()`
  (migration 0009), which returns ids and numbers only.
- **Order inside a batch (200 rows, up to 50 batches per run).** Pick rows (short transaction),
  delete S3 objects (no transaction open), then delete the rows. If S3 fails for a message its row
  stays and the next run finds it; the job then raises and is retried with back-off.
- **Shared raw objects.** Raw keys are content-addressed, so two rows can share one object. The
  raw object is deleted only when no surviving row references it.
- **One audit event per run per tenant** (`retention.purge`, actor `system`, subject = the tenant),
  also when nothing was old enough. Detail: retention and spam days, counts of messages, spam, raw
  and text objects deleted, failures, and whether more is waiting. Result `ok` or `partial`.
- **No mail text anywhere.** Logs and audit detail carry ids and counts only; a test checks that
  neither the sender nor the subject of a purged message appears in either.

## Known limits

- A race exists if the same mail is re-ingested in the instant between its raw `put` and its row
  insert while the purge deletes that same raw object. Only mail older than the retention window
  can be affected, and a re-ingest of it is a re-fetch of already-expired mail. It would show as a
  `NoSuchKey` preprocess failure. Judged acceptable.
- Jobs already queued for a purged message fail (`NoSuchKey` or "message no longer exists") and go
  `dead`. They carry no mail text.
- Counts are per run, so a tenant above 10,000 expired messages catches up over several days.
