"""Settings for IMAP mailboxes, and the list of mailboxes due for a check (ADR-0008).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-09
"""

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Host, port, user name, folder: settings that are not secret. The password is never stored
    # here; `secret_ref` holds the path to it (CLAUDE.md rule 6).
    op.execute("alter table channel_accounts add column config jsonb not null default '{}'::jsonb")
    # The scheduler asks which mailboxes to check before any tenant is known. It gets ids only,
    # for mailboxes of one type that are not paused or broken.
    op.execute(
        """
        create function sync_accounts_due(p_type text)
        returns table (id uuid, tenant_id uuid)
        language sql stable security definer set search_path = public, pg_temp
        as $$
          select a.id, a.tenant_id from channel_accounts a
          where a.type = p_type and a.status in ('pending', 'connected')
        $$
        """
    )
    op.execute("revoke all on function sync_accounts_due(text) from public")
    op.execute("grant execute on function sync_accounts_due(text) to app")


def downgrade() -> None:
    op.execute("drop function if exists sync_accounts_due(text)")
    op.execute("alter table channel_accounts drop column if exists config")
