"""An API key per REST channel account, and the lookup that finds its tenant (ADR-0005).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-04
"""

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("alter table channel_accounts add column api_key_hash text")
    op.execute(
        "create unique index channel_accounts_api_key_key on channel_accounts (api_key_hash)"
        " where api_key_hash is not null"
    )
    # The caller of the ingest API is known only by its key, so this lookup has no tenant yet. It
    # runs as the migration role and returns the minimum: which account, tenant, type and status.
    op.execute(
        """
        create function ingest_auth(p_key_hash text)
        returns table (id uuid, tenant_id uuid, type text, status text)
        language sql stable security definer set search_path = public, pg_temp
        as $$
          select a.id, a.tenant_id, a.type, a.status
          from channel_accounts a where a.api_key_hash = p_key_hash
        $$
        """
    )
    op.execute("revoke all on function ingest_auth(text) from public")
    op.execute("grant execute on function ingest_auth(text) to app")


def downgrade() -> None:
    op.execute("drop function if exists ingest_auth(text)")
    op.execute("drop index if exists channel_accounts_api_key_key")
    op.execute("alter table channel_accounts drop column if exists api_key_hash")
