"""Corrections: a person's fix to the AI's topic or intent (the example bank).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-10
"""

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # No mail text lives here: the row points at the message and cascades with it, so a correction
    # never keeps mail past the retention window (ADR-0014).
    op.execute(
        """
        create table corrections (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          inbound_message_id uuid not null references inbound_messages(id) on delete cascade,
          user_id uuid not null references users(id),
          field text not null check (field in ('topic', 'intent')),
          old_value text not null,
          new_value text not null check (new_value <> old_value),
          reason text not null check (length(btrim(reason)) > 0),
          created_at timestamptz not null default now()
        )
        """
    )
    op.execute(
        "create index corrections_message_idx on corrections (tenant_id, inbound_message_id)"
    )
    op.execute("alter table corrections enable row level security")
    op.execute(
        "create policy tenant_isolation on corrections"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("drop table if exists corrections")
