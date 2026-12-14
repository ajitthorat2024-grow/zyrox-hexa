"""Policy versions: the rules gate G7 decided with, one row per version (ADR-0025).

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-14
"""

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Append-only: a change is a new version, never an update of `doc`.
    op.execute(
        """
        create table policies (
          id uuid primary key default gen_random_uuid(),
          tenant_id uuid not null references tenants(id),
          version int not null,
          doc jsonb not null,
          active boolean not null default false,
          created_by uuid references users(id),
          created_at timestamptz not null default now(),
          constraint policies_tenant_version_uq unique (tenant_id, version)
        )
        """
    )
    op.execute("create unique index policies_one_active on policies (tenant_id) where active")
    op.execute("revoke update, delete, truncate on policies from app")
    op.execute("alter table policies enable row level security")
    op.execute(
        "create policy tenant_isolation on policies"
        " using (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        " with check (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )


def downgrade() -> None:
    op.execute("drop table if exists policies")
