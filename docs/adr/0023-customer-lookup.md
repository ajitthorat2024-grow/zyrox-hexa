# ADR-0023: Customer lookup

Status: accepted per `docs/decisions-log.md` (the three 2026-12-11 M4.5 rows: privacy, the links table, the demo source). Items 6, 7 and 8 are proposed until Ajit replies. Date: 2026-12-13. Builds on ADR-0010 (retention), ADR-0018 (RLS table that cascades with the mail) and ADR-0019 (demo customer database).

## Context
M4.5 needs to know which customer wrote a mail and to show their record (name, order, refund) without keeping that personal data. The client's own database is the source of truth and we must never write to it (CLAUDE.md rules 2 and 4).

## Decision
1. **`customer_sources`** (as in `docs/04-data-model.md`): one row per tenant connection (type, display name, mapping of tables and columns, status `pending`/`active`/`failed`, `readonly_verified_at`, `customer_count`). The password is never stored. `secret_ref` is a reference such as `file:demo-customers-reader` or `env:NAME`, resolved by `zyrox.common.secrets`. One active source per tenant for now (unique index).
2. **`customer_links`** (new, RLS by tenant): `message_id` (primary key, deleted with the mail), `tenant_id`, `customer_source_id`, `customer_ref` (the record id in the client's system, null for no match), `match_method` (`email`, `order_id`, `phone`, `none`), `owner_verified`, `created_at`. Ids and the method only: no name, email, phone, amount or text. The retention job needs no change (ADR-0010). Deleting a source deletes its links.
3. **A link cannot cross tenants.** A foreign key check ignores row-level security, so a policy on `tenant_id` alone would let tenant B name tenant A's message or source. Migration 0021 therefore uses composite foreign keys `(tenant_id, message_id)` to `inbound_messages (tenant_id, id)` and `(tenant_id, customer_source_id)` to `customer_sources (tenant_id, id)` (this adds a unique constraint on `inbound_messages (tenant_id, id)`, which is redundant with the primary key but needed as the target). The policy still checks `tenant_id` on read and write.
4. **Read-only.** Customer fields (name, order, refund) are fetched live per request through a read-only connector and never written to Postgres, S3, logs, traces or fixtures. Every connection is opened with `default_transaction_read_only=on`, a 3-second statement timeout and a 5-second connect timeout; lookups return at most 5 rows. `prove_read_only` must pass before a source can become `active`: it rejects a superuser, `createdb`, `createrole`, `replication`, bypass-RLS or bulk-write roles, any INSERT, UPDATE, DELETE or TRUNCATE right (table or column) on a mapped table, and CREATE on the schema. It only reads the role's rights; it never tries to write.
5. **5-minute cache.** In-process, per process, bounded in size, keyed by tenant, source, kind and a SHA-256 of the lookup value (no raw email in a key). It is never in Postgres or logs. Valkey (the 2026-12-11 row says Valkey) is not used in M4.5 because no client library is a dependency yet; moving it to Valkey is a later change if the API and worker must share it. This is a deviation in storage, not in the privacy rule, and is logged in the decisions log.
6. (proposed) **Mapping identifiers** (schema, table, column) must match `^[A-Za-z_][A-Za-z0-9_]{0,62}$`, must exist in `information_schema` as the connecting role sees them, and are quoted with `psycopg.sql.Identifier`. Values are always bind parameters. A bad mapping is rejected before any query.
7. (proposed) **Postgres only** in M4.5. CSV, MySQL, SQL Server and REST are later. A CSV would put a copy of the client's customer data in our storage, which breaks "ids only at rest"; it waits for Ajit's decision.
8. (proposed) **Ownership (G6a).** A match by sender email on exactly one record is `owner_verified`. A match by order id or phone is never verified and shows "Possible match, not verified" with no record fields. Two records for one email is no match (never guess).

## Consequences
- No personal data at rest beyond record ids. A deleted mail deletes its link.
- One extra live query per opened message, cached for 5 minutes.
- If the client's system is down, the message shows "Customer system unavailable"; there is never stale data.
- Migration 0021 adds both tables; no new service or dependency.
