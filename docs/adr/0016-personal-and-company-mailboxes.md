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
  0.7). Three identical answers (action level, topic and intent all equal) are "auto". Anything
  else goes to a person, with the flag `low_agreement`, and keeps the majority answer as a
  suggestion. The model is no longer asked for a confidence at all. The stored `confidence` is now
  `agreement / 3` (1.0, 0.667 or 0.333), and `classifications.agreement` holds the count. Cost: three
  model calls per email that rules do not settle (the second and third reuse the cached prompt).
- **Personal assistant output (action_needed in personal mailboxes only).** A two-line summary, a
  one-line "why it matters", a due date if the mail states one, and a suggested reply saved as a
  **draft**. Nothing is sent: `send_mode` stays `draft_only` (ADR-0012), the draft is a database row,
  and the send gate is untouched.
- **Retention.** Summary, reason, due date and draft are derived from mail, so they follow the same
  90-day rule as the mail (ADR-0010): they live in rows that cascade with the message, so the daily
  purge removes them, and none of this text goes to logs or audit events.

## What changes in the frozen design

- New columns `channel_accounts.mailbox_type` and `topics.mailbox_type` (topic names are unique per
  tenant and type), and `classifications.action_level` / `agreement` (migration 0014). A later PR adds
  the `assistant_notes` table for the summary and draft.
- `scripts/use_topic_set.py` (ADR-0015) is replaced by `scripts/set_mailbox_type.py`: the type is a
  property of the mailbox, and the topic set follows it.
- The company path and its API shapes do not change. Personal-mailbox intents extend the intent
  list the API may return.

## Not decided here

- Personal mailboxes have no customer database, so there is no identity resolution for them.
- Learning from corrections for the personal set (the example bank of ADR-0014) is later work.

## Baseline for the eval (A)

`python -m scripts.classify_eval` found **no labelled messages** in the Acme Retail tenant at the
time of writing, so there is no accuracy to record yet. The only correction in the database belongs
to the end-to-end test tenant. Once labels exist, the numbers go in the PR that uses them.

## Addendum: the personal assistant (C)

- A separate `assist` job runs after `classify`, only when the mailbox is `personal` and the
  `action_level` is `action_needed`. It stores a 2-line summary, a one-line "why it matters", a due
  date if the email states one, and a suggested reply in `assistant_notes` (migration 0015).
- The reply is a **draft only**. The job never calls `zyrox.effects.dispatch`, the mailbox stays
  `draft_only`, and the API marks the draft `draft_only: true`. Nothing is sent.
- Retention: `assistant_notes` cascades with `inbound_messages`, so the daily purge removes it with
  the mail after 90 days. The same masking (G3) and injection check apply before the model sees the
  mail; a suspicious mail gets no notes. If the model is down or invalid, there are simply no notes
  and the email still shows in "Needs you" from its action level.
- Logs and the audit event hold ids, a model name and yes/no flags only (`has_due_date`, `sent`).
- Inbox: `GET /messages?needs_you=true`, notes in the message detail, and `GET /messages/digest`
  (last 24 hours: needs you, for information, promotional, not sorted yet).

## Addendum: speed (B of the second round)

Three runs per email took about 21.5 s. Now the first run is at temperature 0 and is trusted alone,
unless it is borderline: action needed, topic "Personal/needs reply" or Other, or a JSON retry was
needed. Only then two more samples at temperature 0.7 are taken and all three must agree (else
`low_agreement`, to a person). `classifications.runs` (1 or 3) records which path an answer took.
Measured on 32 real emails: about 8.0 s per email, 5 of 32 (16 %) needed extra runs.
