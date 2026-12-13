"""Customer lookup: the client's customer sources and the record each mail matched (ADR-0023).

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-13
"""

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Composite keys so a link can only name a mail and a source of its own tenant. A foreign key
    # check is not subject to row-level security, so the policy alone cannot stop this (ADR-0023).
    op.execute(
        "alter table inbound_messages add constraint inbound_messages_tenant_id_uq"
        " unique (tenant_id, id)"
    )
    # The password is never stored: secret_ref is a reference such as 'file:name' or 'env:NAME'.
    op.execute(
        """
        create table customer_sources (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          type text not null check (type in ('postgres')),
          display_name text not null,
          secret_ref text not null,
          mapping jsonb not null,
          status text not null default 'pending' check (status in ('pending', 'active', 'failed')),
          readonly_verified_at timestamptz,
          customer_count bigint,
          last_sync_at timestamptz,
          created_at timestamptz not null default now(),
          updated_at timestamptz not null default now(),
          constraint customer_sources_tenant_id_uq unique (tenant_id, id)
        )
        """
    )
    op.execute("create index customer_sources_tenant_idx on customer_sources (tenant_id)")
    op.execute(
        "create unique index customer_sources_one_active on customer_sources (tenant_id)"
        " where status = 'active'"
    )
    op.execute("alter table customer_sources enable row level security")
    op.execute(
        "create policy tenant_isolation on customer_sources"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )
    # Ids and the method only: no name, email, phone, amount or text. The row goes with the mail
    # (retention needs no change, ADR-0010) and with its source.
    op.execute(
        """
        create table customer_links (
          message_id uuid primary key,
          tenant_id uuid not null references tenants(id),
          customer_source_id uuid not null,
          customer_ref text,
          match_method text not null check (match_method in ('email', 'order_id', 'phone', 'none')),
          owner_verified boolean not null default false,
          created_at timestamptz not null default now(),
          constraint customer_links_ref_ok
            check (match_method = 'none' or customer_ref is not null),
          constraint customer_links_message_fk foreign key (tenant_id, message_id)
            references inbound_messages (tenant_id, id) on delete cascade,
          constraint customer_links_source_fk foreign key (tenant_id, customer_source_id)
            references customer_sources (tenant_id, id) on delete cascade
        )
        """
    )
    op.execute("create index customer_links_tenant_idx on customer_links (tenant_id)")
    op.execute(
        "create index customer_links_source_idx on customer_links (tenant_id, customer_source_id)"
    )
    op.execute("alter table customer_links enable row level security")
    op.execute(
        "create policy tenant_isolation on customer_links"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("drop table if exists customer_links")
    op.execute("drop table if exists customer_sources")
    op.execute(
        "alter table inbound_messages drop constraint if exists inbound_messages_tenant_id_uq"
    )
