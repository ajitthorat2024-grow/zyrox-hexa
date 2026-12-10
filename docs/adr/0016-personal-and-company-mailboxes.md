# ADR-0016: Personal and company mailboxes

Status: accepted by the owner (design change after the 30 Nov freeze). Date: 2026-12-10.

## Context

The system design (frozen v1.0 + v1.1) models one kind of mailbox: a company's support inbox.
Real use on the owner's own Gmail showed two things:

1. A personal inbox is not a support inbox. Its mail is job alerts, bank messages, newsletters,
   security codes and the odd person writing back. Support topics (Refunds, Orders, ...) and support
   intents (REFUND_STATUS, ...) do not describe it, and asking the model to guess which kind of
   inbox it is looking at wastes tokens and is wrong more often than a setting would be.
2. The model's self-reported confidence does not separate right from wrong. On 28 real emails every
   score was between 0.90 and 0.99 (ADR-0015), so nothing was ever sent to a person.

## Decision

- **A mailbox has a type.** `channel_accounts.mailbox_type` is `company` (default, every existing
  mailbox) or `personal`. It is set by a person, never by the model.
- **The type picks the topic set, the intent set and the lookups.**

  | | company | personal |
  | --- | --- | --- |
  | Topics | the tenant's own (customer-support defaults) | the `personal` set: Job alert, Bank/transaction, Order/delivery, Newsletter/promo, Account/security, Personal/needs reply, Other |
  | Intents | REFUND_STATUS ... OTHER (unchanged) | NEEDS_REPLY, VERIFY_ACCOUNT, PAYMENT_DUE, NO_ACTION, OTHER |
  | Customer-database lookup (M4 PR 5) | yes | no |
  | Order id extraction | yes | no |

  The `demo` topic set of ADR-0015 becomes the `personal` set. Topics stay per tenant: a tenant
  with both kinds of mailbox has both sets, and a message is classified against the set of the
  mailbox it arrived in.
- **Step 1 is the action level.** Before topic, every email gets `action_level`: `action_needed`
  (the owner must do or answer something), `info_only`, or `promotional`. It is stored on the
  classification and is what the Inbox "Needs you" filter and the daily digest read.
- **Routing uses agreement, not confidence.** The classifier asks the model three times (temperature
  0.7). Three identical answers are "auto". Anything else goes to a person, with the flag
  `low_agreement`. Self-reported confidence is still stored but is no longer used to route.
- **Personal assistant output (action_needed in personal mailboxes only).** A two-line summary, a
  one-line "why it matters", a due date if the mail states one, and a suggested reply saved as a
  **draft**. Nothing is sent: `send_mode` stays `draft_only` (ADR-0012), the draft is a database row,
  and the send gate is untouched.
- **Retention.** Summary, reason, due date and draft are derived from mail, so they follow the same
  90-day rule as the mail (ADR-0010): they live in rows that cascade with the message, so the daily
  purge removes them, and none of this text goes to logs or audit events.

## What changes in the frozen design

- New column `channel_accounts.mailbox_type`; new columns on `classifications` (`action_level`,
  `agreement`) and a new `assistant_notes` table (the summary and draft). Each is its own migration.
- The company path and its API shapes do not change. Personal-mailbox intents extend the intent
  list the API may return.

## Not decided here

- Personal mailboxes have no customer database, so there is no identity resolution for them.
- Learning from corrections for the personal set (the example bank of ADR-0014) is later work.

## Baseline for the eval (A)

`python -m scripts.classify_eval` found **no labelled messages** in the Acme Retail tenant at the
time of writing, so there is no accuracy to record yet. The only correction in the database belongs
to the end-to-end test tenant. Once labels exist, the numbers go in the PR that uses them.
