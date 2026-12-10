"""Assistant notes: summary, why it matters, due date and a DRAFT reply for mail that needs you.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-10
"""

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # These columns hold text derived from an email, so the row cascades with the message and the
    # daily retention purge removes it with the mail (ADR-0010, ADR-0016). The draft is never sent.
    op.execute(
        """
        create table assistant_notes (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          inbound_message_id uuid not null unique
            references inbound_messages(id) on delete cascade,
          summary text not null,
          why_it_matters text not null,
          due_date date,
          draft_reply text not null,
          model text,
          prompt_version int,
          created_at timestamptz not null default now()
        )
        """
    )
    op.execute("alter table assistant_notes enable row level security")
    op.execute(
        "create policy tenant_isolation on assistant_notes"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("drop table if exists assistant_notes")
