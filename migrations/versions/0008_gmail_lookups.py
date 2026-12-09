"""Gmail: find a mailbox by its address (push webhook) and the mailboxes whose watch is due.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-09
"""

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # A Pub/Sub push names a mailbox by address, with no tenant. Ids only come back.
    op.execute(
        """
        create function account_for_address(p_type text, p_address text)
        returns table (id uuid, tenant_id uuid)
        language sql stable security definer set search_path = public, pg_temp
        as $$
          select a.id, a.tenant_id from channel_accounts a
          where a.type = p_type and lower(a.address) = lower(p_address)
            and a.status in ('pending', 'connected')
        $$
        """
    )
    op.execute(
        """
        create function watch_accounts_due(p_type text, p_within interval)
        returns table (id uuid, tenant_id uuid)
        language sql stable security definer set search_path = public, pg_temp
        as $$
          select a.id, a.tenant_id from channel_accounts a
          left join sync_cursors c on c.channel_account_id = a.id
          where a.type = p_type and a.status in ('pending', 'connected')
            and (c.watch_expires_at is null or c.watch_expires_at < now() + p_within)
        $$
        """
    )
    op.execute("revoke all on function account_for_address(text, text) from public")
    op.execute("grant execute on function account_for_address(text, text) to app")
    op.execute("revoke all on function watch_accounts_due(text, interval) from public")
    op.execute("grant execute on function watch_accounts_due(text, interval) to app")


def downgrade() -> None:
    op.execute("drop function if exists watch_accounts_due(text, interval)")
    op.execute("drop function if exists account_for_address(text, text)")
