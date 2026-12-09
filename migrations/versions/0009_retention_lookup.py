"""Retention: the one cross-tenant read the purge scheduler needs.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-09
"""

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Which tenants exist and how long each keeps mail. Ids and numbers only.
    op.execute(
        """
        create function retention_tenants()
        returns table (tenant_id uuid, retention_days int)
        language sql stable security definer set search_path = public, pg_temp
        as $$
          select t.id, coalesce(s.retention_days, 90)
          from tenants t left join tenant_settings s on s.tenant_id = t.id
        $$
        """
    )
    op.execute("revoke all on function retention_tenants() from public")
    op.execute("grant execute on function retention_tenants() to app")


def downgrade() -> None:
    op.execute("drop function if exists retention_tenants()")
