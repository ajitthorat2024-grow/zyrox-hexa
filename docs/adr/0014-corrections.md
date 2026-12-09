# ADR-0014: Topic and intent corrections, and the example bank

Status: accepted (M4 PR 3)

## Context

A person looking at an email in the Inbox can see the AI's topic and intent and may disagree. The
product spec (S3) says a correction needs a reason, is audited, and becomes training data. Corrections
must not break the 90-day rule for raw mail (ADR-0010), and the dashboard already has the dialog.

## Decision

- `POST /api/v1/messages/{id}/corrections` with `{field: "topic" | "intent", new_value, reason}`, as in
  the API contract. It needs the `messages:correct` permission (admin, agent, reviewer) and a CSRF
  token. It answers 204.
- The new value must be one of the tenant's active topics, or one of the fixed intents. The reason is
  required, 1 to 500 characters. Correcting to the value already stored is refused (409), as is
  correcting mail the AI has not read yet (409). Nothing changes on any refusal.
- One transaction: the `classifications` row takes the new value, a `corrections` row records the
  user, field, old value, new value and reason, and a `message.corrected` audit event is written. The
  audit event holds the field and the two values, **not the reason**: it is free text typed by staff
  and may quote a customer.
- The classification keeps its `method`, `confidence` and `needs_person`. The Inbox detail shows
  "Corrected by a person" (`classification.corrected`), so nobody mistakes a person's call for the
  model's.
- **The example bank is the `corrections` table.** It stores labels and ids, never mail text, and
  its rows cascade away with the message when retention deletes it. `examples(session, limit)` returns
  the newest corrected label per message and field. A later PR that wants the mail text (few-shot
  prompts, training the fast ML tier in PR 4) fetches it from the message while it still exists, so
  the 90-day rule holds. The cost: an example disappears with its mail.
- Examples are tenant-scoped by RLS like everything else; nothing is shared across tenants.

## Not done here

- The model does not see the examples yet. Adding them to the prompt makes every call longer, which
  matters on a 4B local model, so that waits until PR 4 shows whether a trained fast tier is enough.
- No "undo". A second correction simply writes another row; the newest one wins.
- The dashboard only offers topic corrections. The API accepts intents so the dialog can grow.

## Consequences

Every correction is traceable to a person and a time, and the AI's original label is kept in
`old_value`. Reviewers can fix the Inbox today; the data to improve the classifier accumulates without
holding mail past retention.
