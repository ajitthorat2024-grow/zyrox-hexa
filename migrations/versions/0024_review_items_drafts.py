"""Review items and draft replies: what waits for a person, and the draft they see (ADR-0026).

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-14
"""

from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Ids and reasons only: no customer value, no mail text. Composite keys keep a row inside its
    # own tenant (a foreign key check is not subject to RLS, ADR-0023). Rows go with the mail.
    op.execute(
        """
        create table review_items (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          source_kind text not null default 'email' check (source_kind = 'email'),
          inbound_message_id uuid not null,
          reason_code text not null,
          reason_text text not null,
          status text not null default 'pending'
            check (status in ('pending', 'approved', 'rejected', 'expired')),
          assigned_to uuid references users(id),
          decided_by uuid references users(id),
          decided_at timestamptz,
          decision_reason text,
          trace_id text not null,
          version int not null default 1,
          created_at timestamptz not null default now(),
          updated_at timestamptz not null default now(),
          constraint review_items_tenant_id_uq unique (tenant_id, id),
          constraint review_items_message_uq unique (tenant_id, inbound_message_id),
          constraint review_items_message_fk foreign key (tenant_id, inbound_message_id)
            references inbound_messages (tenant_id, id) on delete cascade
        )
        """
    )
    op.execute("create index review_items_pending_idx on review_items (tenant_id, status)")
    # The draft holds the approved wording with {{slot}} tokens and field references, never the
    # filled text (ADR-0026). It is immutable: the app role can insert and read, nothing else.
    op.execute(
        """
        create table draft_replies (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          review_item_id uuid not null,
          inbound_message_id uuid not null,
          template_id text not null,
          template_version int not null,
          body_template text not null,
          facts jsonb not null default '[]',
          documents jsonb not null default '[]',
          checks jsonb not null default '[]',
          policy_version int not null,
          prompt_version int,
          model text,
          created_at timestamptz not null default now(),
          constraint draft_replies_message_uq unique (tenant_id, inbound_message_id),
          constraint draft_replies_message_fk foreign key (tenant_id, inbound_message_id)
            references inbound_messages (tenant_id, id) on delete cascade,
          constraint draft_replies_review_fk foreign key (tenant_id, review_item_id)
            references review_items (tenant_id, id) on delete cascade
        )
        """
    )
    op.execute("revoke delete, truncate on review_items from app")
    op.execute("revoke update, delete, truncate on draft_replies from app")
    op.execute("alter table review_items enable row level security")
    op.execute(
        "create policy tenant_isolation on review_items"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )
    op.execute("alter table draft_replies enable row level security")
    op.execute(
        "create policy tenant_isolation on draft_replies"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("drop table if exists draft_replies")
    op.execute("drop table if exists review_items")
