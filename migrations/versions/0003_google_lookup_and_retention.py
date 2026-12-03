"""Let sign-in see a linked Google account, and set raw mail retention to 90 days.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-04
"""

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | None = None
depends_on: str | None = None

# Same function as 0001 with `google_sub` added, so a Google sign-in can check the account it
# was linked to. It still returns one user's sign-in fields and nothing else.
FUNCTION_WITH_GOOGLE = """
create function auth_find_user(p_email text)
returns table (
  id uuid, tenant_id uuid, role text, status text, password_hash text,
  mfa_secret_enc bytea, mfa_enabled boolean, mfa_last_step bigint,
  failed_logins int, locked_until timestamptz, google_sub text
)
language sql stable security definer set search_path = public, pg_temp
as $$
  select u.id, u.tenant_id, u.role, u.status, u.password_hash,
         u.mfa_secret_enc, u.mfa_enabled, u.mfa_last_step,
         u.failed_logins, u.locked_until, u.google_sub
  from users u where lower(u.email) = lower(p_email)
$$
"""

FUNCTION_ORIGINAL = """
create function auth_find_user(p_email text)
returns table (
  id uuid, tenant_id uuid, role text, status text, password_hash text,
  mfa_secret_enc bytea, mfa_enabled boolean, mfa_last_step bigint,
  failed_logins int, locked_until timestamptz
)
language sql stable security definer set search_path = public, pg_temp
as $$
  select u.id, u.tenant_id, u.role, u.status, u.password_hash,
         u.mfa_secret_enc, u.mfa_enabled, u.mfa_last_step,
         u.failed_logins, u.locked_until
  from users u where lower(u.email) = lower(p_email)
$$
"""


def upgrade() -> None:
    op.execute("drop function auth_find_user(text)")
    op.execute(FUNCTION_WITH_GOOGLE)
    op.execute("revoke all on function auth_find_user(text) from public")
    op.execute("grant execute on function auth_find_user(text) to app")
    # Product decision (2026-12-04): raw mail is kept 90 days, not 365.
    op.execute("alter table tenant_settings alter column retention_days set default 90")
    op.execute("update tenant_settings set retention_days = 90 where retention_days = 365")


def downgrade() -> None:
    op.execute("alter table tenant_settings alter column retention_days set default 365")
    op.execute("update tenant_settings set retention_days = 365 where retention_days = 90")
    op.execute("drop function auth_find_user(text)")
    op.execute(FUNCTION_ORIGINAL)
    op.execute("revoke all on function auth_find_user(text) from public")
    op.execute("grant execute on function auth_find_user(text) to app")
