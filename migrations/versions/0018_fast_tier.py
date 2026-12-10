"""Fast ML tier: one embedding per email and the per-tenant trained model (ADR-0018).

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-11
"""

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("create extension if not exists vector")
    # Numbers only, never text. The row cascades with the message, so the retention purge removes
    # it with the mail (ADR-0010).
    op.execute(
        """
        create table email_embeddings (
          message_id uuid primary key references inbound_messages(id) on delete cascade,
          tenant_id uuid not null references tenants(id),
          model text not null,
          embedding vector(1024) not null,
          created_at timestamptz not null default now()
        )
        """
    )
    op.execute("create index email_embeddings_tenant_idx on email_embeddings (tenant_id)")
    op.execute("alter table email_embeddings enable row level security")
    op.execute(
        "create policy tenant_isolation on email_embeddings"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )
    # The model is plain JSON (topics, weights, intercepts): no pickle. Old versions are kept.
    op.execute(
        """
        create table fast_models (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          mailbox_type text not null check (mailbox_type in ('company', 'personal')),
          version int not null,
          trained_on int not null,
          accuracy double precision not null,
          threshold double precision not null,
          active boolean not null,
          topics jsonb not null,
          model jsonb not null,
          created_at timestamptz not null default now(),
          unique (tenant_id, mailbox_type, version)
        )
        """
    )
    op.execute("alter table fast_models enable row level security")
    op.execute(
        "create policy tenant_isolation on fast_models"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("drop table if exists fast_models")
    op.execute("drop table if exists email_embeddings")
