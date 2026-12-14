# 04 Data model

The main tables are already defined in the Developer Guide, chapter 10 ("All main tables at a glance") and in the connector ERD (`reference/email-connector-architecture/diagrams/png/09-erd.png`). This file maps each screen to those tables and lists the few extra tables the screens need.

## Rules (same for every table)

- `tenant_id uuid not null` on every row except `tenants`; Row-Level Security on; policy `tenant_id = current_setting('app.tenant_id')::uuid`.
- UUID primary keys for business rows; `bigint generated always as identity` for logs/queues.
- `created_at`, `updated_at timestamptz not null default now()`.
- No email bodies or secrets in Postgres columns that get logged; raw mail in S3 (`raw_ref`), secrets in Secrets Manager (`secret_ref`).
- Optimistic lock column `version int` on rows two people can edit at once (review items, conversations, policies).

## Screen → tables

| Screen | Reads | Writes |
| --- | --- | --- |
| S1 Sign in | `users`, `tenants` | `user_sessions`*, `audit_events` |
| S2 Overview | `stats_hourly`* (rollup), `classifications`, `effect_outbox`, `release_manifests`, AI Ops metrics | — |
| S3 Inbox | `inbound_messages`, `classifications`, `attachments`, `customer_links`*, `effect_outbox`, `draft_replies`* | `corrections`, `review_items`* |
| S4 Needs approval | `review_items`*, `draft_replies`*, `classifications`, customer context (live lookup) | `review_items`, `draft_replies`, `effect_outbox`, `corrections`, `audit_events` |
| S5 Spam | `spam_verdicts`*, `inbound_messages` | `sender_blocklist`*, `jobs` (re-process) |
| S6 Chats | `conversations`, `chat_messages` | same + `audit_events` |
| S7 Audit | `audit_events`, Langfuse traces (by `trace_id`) | — |
| S8 Knowledge | `kb_documents`, `kb_chunks` | `kb_documents`, `jobs` |
| S9 Connectors | `channel_accounts`, `sync_cursors`, `customer_sources`* | same |
| S10 Settings | `policies`, `tenant_settings`*, `users` | same |

`*` = not in the frozen list. Each needs a one-page ADR (`docs/adr/0001-dashboard-tables.md` can cover them all) before the migration is written.

## Proposed new tables

```sql
-- One item waiting for a human decision (S4). One per message/conversation turn needing approval.
create table review_items (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references tenants(id),
  source_kind text not null check (source_kind in ('email','chat')),
  inbound_message_id uuid references inbound_messages(id),
  conversation_id uuid references conversations(id),
  reason_code text not null,            -- low_confidence, amount_over_limit, legal_words, new_sender, kill_switch, grounding_failed …
  reason_text text not null,
  status text not null default 'pending' check (status in ('pending','approved','rejected','assigned','expired')),
  assigned_to uuid references users(id),
  decided_by uuid references users(id),
  decided_at timestamptz,
  decision_reason text,
  trace_id text not null,
  version int not null default 1,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index on review_items (tenant_id, status, created_at);

-- The AI's draft and the facts it relied on (S3, S4). Body stored encrypted in S3 if large; short drafts inline.
create table draft_replies (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  review_item_id uuid references review_items(id),
  inbound_message_id uuid references inbound_messages(id),
  body text not null,                   -- column encrypted with pgcrypto/KMS envelope
  facts jsonb not null,                 -- [{label, value, source_table, source_id}]
  documents jsonb not null,             -- [{kb_document_id, version, section}]
  checks jsonb not null,                -- [{gate, name, passed}]
  manifest_id uuid not null references release_manifests(id),
  edited_body text,
  created_at timestamptz not null default now()
);

create table spam_verdicts (
  id bigint generated always as identity primary key,
  tenant_id uuid not null,
  inbound_message_id uuid not null references inbound_messages(id),
  reason text not null check (reason in ('spam','phishing','virus','auto_reply','bounce','newsletter')),
  score numeric(6,2),
  filters jsonb not null,               -- which of the five filters fired
  released_by uuid references users(id),
  released_at timestamptz,
  created_at timestamptz not null default now()
);

create table sender_blocklist (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  pattern text not null,                -- address or @domain
  created_by uuid not null references users(id),
  created_at timestamptz not null default now(),
  unique (tenant_id, pattern)
);

-- Client customer database connections (S9). Read-only by rule.
create table customer_sources (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  type text not null check (type in ('postgres','mysql','sqlserver','rest','csv')),
  display_name text not null,
  secret_ref text,                      -- path in Secrets Manager, never the password
  mapping jsonb not null,               -- {email: "customers.email", order_id: "orders.id", …}
  status text not null default 'pending',
  readonly_verified_at timestamptz,
  customer_count bigint,
  last_sync_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table tenant_settings (
  tenant_id uuid primary key references tenants(id),
  auto_reply_paused boolean not null default false,   -- kill switch
  max_auto_replies_per_hour int not null default 600,
  retention_days int not null default 365,
  updated_by uuid references users(id),
  updated_at timestamptz not null default now()
);

create table user_sessions (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null,
  user_id uuid not null references users(id),
  refresh_hash text not null,
  device text,
  expires_at timestamptz not null,
  revoked_at timestamptz,
  created_at timestamptz not null default now()
);

-- Hourly rollup for the Overview (S2), filled by a scheduled job.
create table stats_hourly (
  tenant_id uuid not null,
  hour_start timestamptz not null,
  channel text not null,
  received int not null default 0,
  ai_answered int not null default 0,
  to_person int not null default 0,
  blocked int not null default 0,
  primary key (tenant_id, hour_start, channel)
);
```

`customer_links` (which customer a message belongs to, and how it was matched) can be a column set on `classifications` (`customer_ref`, `match_method`) instead of a table; decide in the ADR.

## Fast ML tier tables (ADR-0018, migration 0018)

Both have row-level security on `tenant_id`. Numbers only, never mail text.

- `email_embeddings(message_id pk -> inbound_messages on delete cascade, tenant_id, model, embedding vector(1024), created_at)`: one bge-m3 embedding per message. Deleted with the mail (90-day retention).
- `fast_models(id, tenant_id, mailbox_type, version, trained_on, accuracy, threshold, active, topics, model jsonb, created_at)`, unique on (tenant, mailbox type, version). `model` is JSON coefficients (topics, weights, intercepts) plus `blocked` (action_needed topics, never answered), `profile` (per topic: intent, action_level) and `embedding_model`; no pickle. `active` means the cold-start rules passed (50 labels, 2+ per topic, cross-validated accuracy of at least 0.95). The classify step serves the newest active version per tenant and mailbox type.

## Label source on `corrections` (ADR-0019, migration 0019)

`corrections.source text not null default 'human'`, one of `human`, `synthetic`, `synthetic_eval`. `user_id` is now nullable, but `check (source <> 'human' or user_id is not null)` keeps every human row tied to a person. Synthetic rows (the invented Demo Retail dataset) have no user. The fast tier trains on `human` and `synthetic` rows and never on `synthetic_eval`; `classify_eval` reports each source on its own line. Row-level security is unchanged.

## Policy versions (ADR-0025, migration 0023)

`policies(id, tenant_id, version int, doc jsonb, active bool, created_by uuid null -> users, created_at)`, row-level security on `tenant_id`. Unique on (tenant, version) and a partial unique index allowing one `active` row per tenant. `doc` is the parsed policy file (currency, sensitive topics, per-topic mode, minimum confidence and maximum amount as a string-encoded `Decimal`). `created_by` null means seeded from `policies/default.yaml` on first use. The app role can only select and insert: a change is a new version, never an update. Each decision writes an `audit_events` row `compose.decided` with the policy version, mode, reason code and `trace_id`, and no customer values.

## Review items and draft replies (ADR-0026, migration 0024)

These two tables are built as below; the proposed SQL earlier in this file is superseded for them.

`review_items(id, tenant_id, source_kind 'email' only, inbound_message_id, reason_code, reason_text, status, assigned_to, decided_by, decided_at, decision_reason, trace_id, version, created_at, updated_at)`. `status` is `pending`, `approved`, `rejected` or `expired` (the earlier list had `assigned`; assignment is the `assigned_to` column, not a status). One row per message (unique on tenant and message). Composite foreign key (tenant_id, inbound_message_id) to `inbound_messages` with cascade, so the row goes with the mail. The app role can select, insert and update, never delete.

`draft_replies(id, tenant_id, review_item_id, inbound_message_id, template_id, template_version, body_template, facts jsonb, documents jsonb, checks jsonb, policy_version, prompt_version, model, created_at)`. `body_template` is the approved wording with `{{slot}}` tokens; `facts` are field references (label, slot, source table, source ref, field), never customer values (ADR-0023, ADR-0026). One draft per message; composite foreign keys to the message and to `review_items`, both with cascade. The app role can select and insert only: a draft is immutable.

Both have row-level security with the `tenant_isolation` policy.

## Seed data

`scripts/seed_demo.py` should create tenant "Acme Retail", users Neha Sharma (admin), Rahul Verma (agent), Priya Kulkarni (reviewer), Amit Desai (supervisor), and the sample emails, chats, spam rows and documents shown in `design/screens/` so the screens look like the designs on first run.
