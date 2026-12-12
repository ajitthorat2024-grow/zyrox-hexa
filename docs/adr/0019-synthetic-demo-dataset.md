# ADR-0019: Synthetic demo dataset and the insert scope for the seed script

Status: accepted by Ajit 2026-12-12. Date: 2026-12-11.

## Context
M4.4 and M4.5 need realistic company mail and a customer database to measure against. The owner's
real inbox is personal, and no real customer data may be used.

## Decision
1. A deterministic generator (seeded RNG, no LLM, no network) invents 800 emails, their labels and a
   customer database. Everything is invented; sender addresses use reserved example domains
   (`*.example`, `*.test`).
2. The mail is placed in a dedicated demo Gmail with `users.messages.import` by
   `scripts/seed_synthetic.py` only. That script alone asks for the `gmail.insert` scope (plus
   `openid email` to check which account signed in). Nothing in `src/` or `apps/` gains a write
   scope: the connector stays `gmail.readonly`, the mailbox stays `draft_only`, and nothing is sent.
   Import does not send mail.
3. The script's refresh token lives under `.secrets/` (git-ignored); only paths are printed or
   documented. It refuses to run outside `ENVIRONMENT=local`.
4. Labels are stored in `corrections` with a new column `source` (`human` default, `synthetic`,
   `synthetic_eval`). `user_id` becomes nullable for non-human sources. Training uses `human` and
   `synthetic`; `synthetic_eval` rows are held out of training and used only by the eval.
   `classify_eval` reports `human` and `synthetic` accuracy separately.
5. The fake customer database is a separate Postgres database `demo_customers` on the compose
   Postgres, with a read-only role (`demo_reader`: no superuser, select only, read-only sessions).
   The platform tables never reference it.

## Gmail ingest note
Import uses `internalDateSource=receivedTime` so the connector's 2-day first-check window finds all
800 mails (the `Date` header is spread over the past 30 days for realism, but `internalDate` is the
import time). `INITIAL_DAYS` does not change.

## Consequences
- The CLAUDE.md line "the Gmail scope stays gmail.readonly" stays true for the app and runtime. The
  one-off seed script in `scripts/` uses `gmail.insert` for the demo mailbox only. `src/` and
  `apps/` stay on `gmail.readonly`; a test checks that `gmail.insert` appears only under `scripts/`.
- A migration (0019) is needed for `corrections.source`; it is covered by this ADR. It also changes `ops_stats()` so the corrections metric counts only `source = 'human'` rows.
- The demo mailbox address is never written to any tracked file.
